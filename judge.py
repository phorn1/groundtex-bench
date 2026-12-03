"""LLM-as-judge validation of per-page Markdown against its PDF.

For every Markdown folder given, render each page of the pipeline's PDF to
an image and ask an Anthropic vision model whether the page's Markdown
represents the page faithfully and completely. Folders must live at
papers/<id>/<pipeline>.markdown/ and hold one <page_no:03d>.mmd per
page; the PDF is <pipeline>.pdf next to the folder. The report goes to
<pipeline>.validation.json next to it. Reports track every PDF page; only
pages with a non-empty page file are sent to the judge. --pages re-judges
an extracted subset into an existing report.

Pages are judged in parallel API calls. --batch submits all pages of all
folders as one Message Batch instead (half price, results usually
within the hour) and polls until it ends. The request index is saved to
out/<batch id>.index.json at submission; --collect <batch id> re-attaches
through that file, so a killed poller loses nothing.

--via-cli judges through headless `claude -p` runs billed to the Claude
Code subscription; no API key is involved. Its --model takes a model id
or a claude CLI alias.

The API key comes from ANTHROPIC_API_KEY or from the .env next to this
script.

Usage:
    uv run judge.py <pipeline.markdown> [<pipeline.markdown> ...]
    uv run judge.py <pipeline.markdown> --via-cli
    uv run judge.py papers/2601.00225/*.markdown --batch
    uv run judge.py --collect msgbatch_01AbCdEf
"""

import argparse
import base64
import concurrent.futures
import dataclasses
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import time

import anthropic

from validation_reports import (
    page_availability,
    read_markdown,
    report_pages,
    statistics,
    with_statistics,
)

BENCH_ROOT = pathlib.Path(__file__).resolve().parent
PAPERS = BENCH_ROOT / "papers"
DEFAULT_MODEL = "claude-sonnet-5-5"

SYSTEM_PROMPT = """\
You are a meticulous reviewer for a document-extraction system. You receive an
image of one document page and its claimed extraction as text with Markdown,
LaTeX, and HTML markup. Judge whether the extraction represents the visible
page content faithfully, completely, and in reading order; a float or footnote
that interrupts a paragraph may move to either end of it.

Accept:
- Notation: any Markdown, LaTeX, or HTML, each for its purpose: math notation
  for math, text markup for text.
- Optional content: running headers, footers, page numbers, emphasis, and the
  content of graphics may be included or omitted; a placeholder may stand in
  for a graphic.

Issue kinds:
- missing_content: on the page but not in the extraction.
- spurious_content: in the extraction but not on the page.
- wrong_text: garbled, truncated, wrongly merged, or wrongly split text,
  including whitespace artifacts and leftover line-break hyphens, or text
  markup (emphasis, sub/superscript) that the page does not show.
- wrong_structure: a heading, list, table, or formula marked up as something
  else.
- reading_order: the content sequence contradicts the page.
- other: anything else worth reporting.

Respond with one JSON object and nothing else:
{"analysis": "your comparison of the page and the extraction",
 "issues": [{"description": "the concrete discrepancy", "kind": "<issue kind>"}]}
Compare in analysis first, then list each discrepancy in issues; an empty
issues list means the page is faithfully represented."""

USER_TEMPLATE = """\
Page {page} of the PDF is shown in the image. Its claimed extraction follows:

<extraction>
{markdown}
</extraction>

Return your judgment as the JSON object described in the instructions."""

CLI_USER_TEMPLATE = """\
Read the page image at {image_path} once, in full; it shows page {page} of the PDF. \
Its claimed extraction follows:

<extraction>
{markdown}
</extraction>

Reply with the judgment JSON object described in the instructions and nothing else — \
no code fences, no commentary."""

ISSUE_KINDS = ["missing_content", "spurious_content", "wrong_text",
               "wrong_structure", "reading_order", "other"]

RESPONSE_SCHEMA = {
    "type": "object",
    "properties": {
        "analysis": {"type": "string"},
        "issues": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "description": {"type": "string"},
                    "kind": {"type": "string", "enum": ISSUE_KINDS},
                },
                "required": ["description", "kind"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["analysis", "issues"],
    "additionalProperties": False,
}


@dataclasses.dataclass
class Issue:
    kind: str
    description: str


@dataclasses.dataclass
class PageJudgment:
    page_no: int
    error: str
    issues: list[Issue]
    analysis: str = ""

    def label(self):
        """Console label for the page: "flagged" when issues were found, "clean"
        when none were, "error" when the judge failed."""
        if self.error:
            return "error"
        return "flagged" if self.issues else "clean"


class Judge:
    """Builds per-page judgment requests and turns responses into PageJudgments."""

    max_output_tokens = 8000

    def __init__(self, model, client):
        self.model = model
        self.client = client

    def page_params(self, page_no, image_path, markdown):
        """Full messages.create kwargs for one page; also usable as batch params."""
        image_b64 = base64.b64encode(image_path.read_bytes()).decode("ascii")
        user_text = USER_TEMPLATE.format(page=page_no, markdown=markdown)
        return {
            "model": self.model,
            "max_tokens": self.max_output_tokens,
            "system": SYSTEM_PROMPT,
            "output_config": {"format": {"type": "json_schema", "schema": RESPONSE_SCHEMA}},
            "messages": [{"role": "user", "content": [
                {"type": "image",
                 "source": {"type": "base64", "media_type": "image/png", "data": image_b64}},
                {"type": "text", "text": user_text},
            ]}],
        }

    def judge_page(self, page_no, image_path, markdown):
        message = self.client.messages.create(
            **self.page_params(page_no, image_path, markdown)
        )
        return self.judgment_from_message(page_no, message)

    def judgment_from_message(self, page_no, message):
        if message.stop_reason == "refusal":
            return PageJudgment(page_no, "model refused the request", [])
        if message.stop_reason == "max_tokens":
            return PageJudgment(page_no, "response truncated at max_tokens", [])
        text = next((b.text for b in message.content if b.type == "text"), "")
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            return PageJudgment(page_no, f"unparseable response: {text[:200]}", [])
        issues = [Issue(item["kind"], item["description"]) for item in data["issues"]]
        return PageJudgment(page_no, "", issues, data["analysis"])


class CliJudge:
    """Judges pages through headless `claude -p` runs billed to the Claude
    Code subscription; no API key needed. Each page is one single-shot
    session that mirrors the API request: same system prompt, Read as the
    only tool, no settings files, no auto-memory. Reports carry the model
    string "<cli model>-cli"."""

    max_attempts = 2
    timeout_seconds = 600

    def __init__(self, cli_model):
        self.cli_model = cli_model
        self.model = f"{cli_model}-cli"
        # The claude CLI bills an exported ANTHROPIC_API_KEY instead of the
        # subscription; strip it from the subprocess environment.
        self.env = {key: value for key, value in os.environ.items()
                    if key != "ANTHROPIC_API_KEY"}

    def judge_page(self, page_no, image_path, markdown):
        prompt = CLI_USER_TEMPLATE.format(
            image_path=image_path, page=page_no, markdown=markdown)
        detail = ""
        for _ in range(self.max_attempts):
            proc = subprocess.run(
                ["claude", "-p", "--model", self.cli_model,
                 "--output-format", "json", "--system-prompt", SYSTEM_PROMPT,
                 "--tools", "Read", "--allowedTools", "Read",
                 "--setting-sources", "",
                 "--add-dir", str(image_path.parent), "--strict-mcp-config"],
                input=prompt, capture_output=True, text=True,
                # The claude CLI injects the auto-memory of the cwd's project
                # into context; the render dir has none.
                cwd=image_path.parent,
                env=self.env, timeout=self.timeout_seconds)
            if proc.returncode != 0:
                detail = proc.stderr.strip() or proc.stdout.strip()
                continue
            envelope = json.loads(proc.stdout)
            reply = envelope.get("result", "")
            if envelope.get("is_error"):
                detail = reply
                continue
            judgment = self.judgment_from_reply(page_no, reply)
            if judgment is not None:
                return judgment
            detail = reply
        return PageJudgment(page_no,
                            f"no judgment from claude CLI: {detail[:200]}", [])

    def judgment_from_reply(self, page_no, reply):
        """PageJudgment from the reply text; None when it is not a judgment object."""
        reply = reply.strip()
        if reply.startswith("```"):
            reply = reply.partition("\n")[2].rpartition("```")[0]
        try:
            data = json.loads(reply)
            issues = [Issue(item["kind"], item["description"])
                      for item in data["issues"]]
            analysis = data["analysis"]
        except (json.JSONDecodeError, KeyError, TypeError):
            return None
        if any(issue.kind not in ISSUE_KINDS for issue in issues):
            return None
        return PageJudgment(page_no, "", issues, analysis)


def parse_page_filter(spec, available):
    """Turn a '1-3,5' spec into the subset of available page_nos."""
    if not spec:
        return set(available)
    wanted: set[int] = set()
    for part in spec.split(","):
        part = part.strip()
        if "-" in part:
            low, high = part.split("-")
            wanted.update(range(int(low), int(high) + 1))
        else:
            wanted.add(int(part))
    return wanted & set(available)


def report_path(md_dir):
    """Report path for a folder at papers/<id>/<pipeline>.markdown.

    Raises for paths outside that shape."""
    resolved = md_dir.resolve()
    rel = resolved.relative_to(PAPERS)
    if len(rel.parts) != 2 or not rel.name.endswith(".markdown"):
        raise ValueError(f"{md_dir} is not an "
                         f"papers/<id>/<pipeline>.markdown path")
    pipeline = rel.name.removesuffix(".markdown")
    return resolved.parent / f"{pipeline}.validation.json"


def load_markdown(md_dir):
    """Read the page files and resolve the pipeline's PDF."""
    pdf_path = md_dir.parent / md_dir.name.replace(".markdown", ".pdf")
    if not pdf_path.exists():
        raise RuntimeError(f"{md_dir}: PDF {pdf_path} does not exist")
    return pdf_path, read_markdown(md_dir)


def resolve_targets(availability, args):
    """Select extracted pages; missing PDF pages remain unavailable."""
    wanted = parse_page_filter(args.pages, availability)
    return [n for n, extracted in availability.items() if extracted and n in wanted]


def render_pages(pdf_path, render_dir, dpi):
    subprocess.run(
        ["pdftoppm", "-png", "-r", str(dpi), str(pdf_path), f"{render_dir}/page"],
        check=True, capture_output=True,
    )
    return sorted(pathlib.Path(render_dir).glob("page-*.png"))


def write_report(md_dir, pdf_path, ordered, model, availability):
    """Merge the page judgments into the report of the Markdown folder."""
    out_path = report_path(md_dir)
    prior = json.loads(out_path.read_text()) if out_path.exists() else None
    updates = []
    for judgment in ordered:
        page = {"page_no": judgment.page_no,
                "issues": [dataclasses.asdict(issue) for issue in judgment.issues]}
        if judgment.error:
            page["error"] = judgment.error
        else:
            page["analysis"] = judgment.analysis
        updates.append(page)
    pages = report_pages(availability, prior, updates)
    validation = with_statistics({
        "markdown": str(md_dir.resolve().relative_to(BENCH_ROOT)),
        "source_pdf": pdf_path.name,
        "model": model,
        "issue_counts": dict.fromkeys(ISSUE_KINDS, 0),
    }, pages)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(validation, ensure_ascii=False, indent=2))
    summary = statistics(pages)
    labels = dict(summary["judgment_counts"])
    labels["error"] = labels.pop("judge_error")
    labels["not_extracted"] = summary["coverage"]["not_extracted"]
    issue_total = sum(summary["issue_counts"].values())
    print("  -> " + "  ".join(f"{k} {v}" for k, v in labels.items())
          + f"  | {issue_total} issue(s) -> {out_path}")
    return labels, issue_total


def judge_markdown(md_dir, judge, args):
    pdf_path, markdown = load_markdown(md_dir)
    judgments = {}
    with tempfile.TemporaryDirectory() as render_dir:
        pngs = render_pages(pdf_path, render_dir, args.dpi)
        availability = page_availability(markdown, len(pngs))
        targets = resolve_targets(availability, args)
        print(f"\n{md_dir}: {len(targets)} page(s) via {judge.model}")
        with concurrent.futures.ThreadPoolExecutor(max_workers=args.workers) as pool:
            futures = {pool.submit(judge.judge_page, page_no, pngs[page_no - 1],
                                   markdown[page_no]): page_no
                       for page_no in targets}
            for future in concurrent.futures.as_completed(futures):
                page_no = futures[future]
                try:
                    judgments[page_no] = future.result()
                except Exception as error:
                    judgments[page_no] = PageJudgment(page_no, f"judge failed: {error}", [])
                judgment = judgments[page_no]
                print(f"  page {page_no:>3}: {judgment.label():<7} "
                      f"({len(judgment.issues)} issue(s)) {judgment.error}")

    ordered = [judgments[page_no] for page_no in targets]
    return write_report(md_dir, pdf_path, ordered, judge.model, availability)


def judge_batch(md_dirs, judge, args):
    """Submit all pages of all Markdown folders as one Message Batch, record
    the request index on disk, and collect the results."""
    requests: list[dict] = []
    index = {}    # custom_id -> (md_dir, page_no)
    folders = {}  # md_dir -> (pdf_path, targets, availability)
    for md_dir in md_dirs:
        pdf_path, markdown = load_markdown(md_dir)
        with tempfile.TemporaryDirectory() as render_dir:
            pngs = render_pages(pdf_path, render_dir, args.dpi)
            availability = page_availability(markdown, len(pngs))
            targets = resolve_targets(availability, args)
            folders[md_dir] = (pdf_path, targets, availability)
            for page_no in targets:
                custom_id = f"req-{len(requests)}"
                index[custom_id] = (md_dir, page_no)
                requests.append({
                    "custom_id": custom_id,
                    "params": judge.page_params(
                        page_no, pngs[page_no - 1], markdown[page_no]),
                })

    if not requests:
        return [write_report(path, pdf, [], judge.model, availability)
                for path, (pdf, _, availability) in folders.items()]

    batch = judge.client.messages.batches.create(requests=requests)
    index_path = BENCH_ROOT / "out" / f"{batch.id}.index.json"
    index_path.write_text(json.dumps({
        "model": judge.model,
        "folders": [
            {"markdown": str(path.resolve().relative_to(BENCH_ROOT)),
             "pdf": str(folders[path][0].resolve().relative_to(BENCH_ROOT)),
             "targets": folders[path][1],
             "availability": folders[path][2]}
            for path in md_dirs],
        "index": {custom_id: [str(path.resolve().relative_to(BENCH_ROOT)),
                              page_no]
                  for custom_id, (path, page_no) in index.items()},
    }, indent=2))
    print(f"batch {batch.id}: {len(requests)} page(s) across {len(md_dirs)} "
          f"folder(s) via {judge.model}; index -> {index_path}", flush=True)
    return collect_batch(batch.id, judge)


def collect_batch(batch_id, judge):
    """Poll a submitted batch until it ends, then write the reports. Reads
    the out/<batch id>.index.json saved at submission; --collect enters
    here."""
    saved = json.loads((BENCH_ROOT / "out" / f"{batch_id}.index.json").read_text())
    index = {custom_id: (BENCH_ROOT / path, page_no)
             for custom_id, (path, page_no) in saved["index"].items()}

    batch = judge.client.messages.batches.retrieve(batch_id)
    while batch.processing_status != "ended":
        counts = batch.request_counts
        print(f"  processing {counts.processing}  succeeded {counts.succeeded}"
              f"  errored {counts.errored}  expired {counts.expired}", flush=True)
        time.sleep(15)
        batch = judge.client.messages.batches.retrieve(batch_id)

    judgments: dict[pathlib.Path, dict[int, PageJudgment]] = {}
    for result in judge.client.messages.batches.results(batch_id):
        md_dir, page_no = index[result.custom_id]
        if result.result.type == "succeeded":
            judgment = judge.judgment_from_message(page_no, result.result.message)
        else:
            judgment = PageJudgment(page_no, f"batch request {result.result.type}", [])
        judgments.setdefault(md_dir, {})[page_no] = judgment

    results = []
    for entry in saved["folders"]:
        md_dir = BENCH_ROOT / entry["markdown"]
        pages = judgments.setdefault(md_dir, {})
        print(f"\n{md_dir}:")
        for page_no in entry["targets"]:
            judgment = pages.get(page_no) or PageJudgment(
                page_no, "missing from batch results", [])
            pages[page_no] = judgment
            print(f"  page {page_no:>3}: {judgment.label():<7} "
                  f"({len(judgment.issues)} issue(s)) {judgment.error}")
        ordered = [pages[page_no] for page_no in entry["targets"]]
        results.append(write_report(
            md_dir, BENCH_ROOT / entry["pdf"], ordered,
            saved["model"],
            {int(n): available for n, available in entry["availability"].items()}))
    return results


def load_dotenv():
    """Load KEY=VALUE lines from the .env next to this script into
    os.environ. Variables already set keep their value."""
    env_path = BENCH_ROOT / ".env"
    if env_path.exists():
        for line in env_path.read_text().splitlines():
            line = line.strip().removeprefix("export ").strip()
            if not line or line.startswith("#"):
                continue
            key, sep, val = line.partition("=")
            if sep:
                os.environ.setdefault(key.strip(), val.strip().strip('"').strip("'"))


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("folders", nargs="*", type=pathlib.Path,
                        help="<pipeline>.markdown folders (see README.md, Markdown output)")
    parser.add_argument("--batch", action="store_true",
                        help="submit one Message Batch (50%% price) instead of judging synchronously")
    parser.add_argument("--collect", metavar="BATCH_ID",
                        help="re-attach to a submitted batch and write its reports")
    parser.add_argument("--via-cli", action="store_true",
                        help="judge via headless `claude -p` on the Claude Code "
                             "subscription (no API key)")
    parser.add_argument("--model", default=DEFAULT_MODEL,
                        help=f"judge model: model id, or a claude CLI alias with "
                             f"--via-cli (default: {DEFAULT_MODEL})")
    parser.add_argument("--dpi", type=int, default=150, help="page render resolution")
    parser.add_argument("--pages", default="",
                        help="pages to re-judge into the existing report, "
                             "1-based, e.g. '1-3,5'")
    parser.add_argument("--workers", type=int, default=8,
                        help="concurrent page judgments (sync mode only)")
    args = parser.parse_args()
    if bool(args.collect) == bool(args.folders):
        parser.error("give either Markdown folders or --collect BATCH_ID")
    if args.via_cli and (args.batch or args.collect):
        parser.error("--via-cli judges synchronously; --batch/--collect are API-only")

    judge: CliJudge | Judge
    if args.via_cli:
        judge = CliJudge(args.model)
    else:
        load_dotenv()
        api_key = os.environ.get("ANTHROPIC_API_KEY")
        if not api_key:
            sys.exit("ANTHROPIC_API_KEY is not set (add it to .env)")
        judge = Judge(args.model, anthropic.Anthropic(api_key=api_key, max_retries=4))

    for md_dir in args.folders:
        if not md_dir.is_dir():
            sys.exit(f"no such Markdown folder: {md_dir}")
        out_path = report_path(md_dir)  # rejects paths outside papers
        if args.pages and not out_path.exists():
            sys.exit(f"{md_dir}: --pages patches an existing "
                     "report; judge all pages first")
    if args.collect:
        results = collect_batch(args.collect, judge)
    elif args.batch:
        results = judge_batch(args.folders, judge, args)
    else:
        results = [judge_markdown(md_dir, judge, args) for md_dir in args.folders]

    totals = {"clean": 0, "flagged": 0, "error": 0, "not_extracted": 0, "not_judged": 0}
    issue_grand_total = 0
    for labels, issue_total in results:
        for label, count in labels.items():
            totals[label] += count
        issue_grand_total += issue_total
    if len(results) > 1:
        print(f"\nTotal across {len(results)} folders: clean {totals['clean']}  "
              f"flagged {totals['flagged']}  error {totals['error']}"
              f"  not extracted {totals['not_extracted']}  not judged {totals['not_judged']}"
              f"  | {issue_grand_total} issue(s)")


if __name__ == "__main__":
    main()
