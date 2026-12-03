"""Stage-wise pipeline runs over the sampled paper pool.

The stages run in cost order. groundtex drives the sibling checkout's
batch pipeline, which writes its deliverables straight into
papers/<id>/ (including source/, the paper's unpacked TeX tree) and
caches every paper's e-print tarball under .cache/eprints/, so it runs
first. docgenome, nougat, nvpdftex, and rainbow run one docker container
per paper and only cover papers where groundtex succeeded.

An ok run leaves <pipeline>.pdf in papers/<id>/, with
groundtex.extraction.json (groundtex) or a per-page Markdown folder
<pipeline>.markdown/ (docgenome, nougat, nvpdftex, rainbow). Every
outcome — ok, fail, or timeout — becomes an entry in
out/results/<pipeline>.json; fail entries
record the end of the run's output (for groundtex, the pipeline report's
failure diagnosis), and a failed groundtex run keeps nothing in
papers/, so that tree stays the benchmark set. Afterwards each
non-groundtex runner cleans its directory under .cache/runs: an ok run
keeps the converter inputs, a failed run nothing. --redo semantics and
the docker setup live in README.md.

Usage:
    uv run run_pipelines.py --stage groundtex [--limit 20]
    uv run run_pipelines.py --stage docgenome --jobs 4
    uv run run_pipelines.py --stage nougat --jobs 4
    uv run run_pipelines.py --stage nvpdftex --jobs 4
    uv run run_pipelines.py --stage rainbow --jobs 4
    uv run run_pipelines.py --stage groundtex --ids 2301.00719 --redo
    uv run run_pipelines.py --stage groundtex --bench-set
    uv run run_pipelines.py --stage report
"""

import argparse
import concurrent.futures
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tarfile
import time

import playa
from PIL import Image

from validation_reports import page_availability, read_markdown

BENCH_ROOT = pathlib.Path(__file__).resolve().parent
GROUNDTEX_ROOT = pathlib.Path(os.environ.get("GROUNDTEX_ROOT")
                              or BENCH_ROOT.parent / "groundtex")
POOL_PATH = BENCH_ROOT / "out" / "pool.json"
BENCH_SET = BENCH_ROOT / "bench_set.json"
PAPERS = BENCH_ROOT / "papers"
RESULTS = BENCH_ROOT / "out" / "results"
EPRINTS = BENCH_ROOT / ".cache" / "eprints"
RUNS = BENCH_ROOT / ".cache" / "runs"

DOCGENOME_TIMEOUT = 3600
ENGRAFO_TIMEOUT = 1800
NOUGAT_TIMEOUT = 3600
NVPDFTEX_TIMEOUT = 3600
RAINBOW_TIMEOUT = 4800
GROUNDTEX_COMPILE_TIMEOUT = 600

# Containers that write into the mounted paper directory run as the host
# user; on Linux, root-owned output would block the host's cleanup.
AS_HOST_USER = ["--user", f"{os.getuid()}:{os.getgid()}", "-e", "HOME=/tmp"]

PIPELINES = ("groundtex", "docgenome", "nougat", "nvpdftex", "rainbow")


_results_cache: dict[str, dict] = {}


def results(pipeline: str) -> dict:
    """Cached content of out/results/<pipeline>.json: arxiv id -> the
    recorded run's result dict."""
    if pipeline not in _results_cache:
        path = RESULTS / f"{pipeline}.json"
        _results_cache[pipeline] = (
            json.loads(path.read_text()) if path.exists() else {})
    return _results_cache[pipeline]


def save_results(pipeline: str) -> None:
    RESULTS.mkdir(parents=True, exist_ok=True)
    path = RESULTS / f"{pipeline}.json"
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(results(pipeline), indent=2, sort_keys=True) + "\n")
    tmp.replace(path)


def result_status(arxiv_id: str, pipeline: str) -> str | None:
    """The recorded run's status, or None if the pair has not run."""
    entry = results(pipeline).get(arxiv_id)
    return entry["status"] if entry else None


def write_result(arxiv_id: str, pipeline: str, result: dict) -> None:
    """Record one run's outcome in out/results/<pipeline>.json. An ok
    entry is written after the outputs are in papers/<id>/."""
    results(pipeline)[arxiv_id] = result
    save_results(pipeline)


def source_tarball(arxiv_id: str) -> pathlib.Path:
    tarball = EPRINTS / f"{arxiv_id}.tar.gz"
    if not tarball.exists():
        raise RuntimeError(f"{tarball} missing — run the groundtex stage first")
    return tarball


def extract_source(arxiv_id: str, dest: pathlib.Path) -> None:
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True)
    with tarfile.open(source_tarball(arxiv_id)) as tar:
        tar.extractall(dest, filter="data")


def log_tails(proc: subprocess.CompletedProcess) -> dict:
    """Last 2000 characters of stdout/stderr, for a failure entry."""
    tails = {}
    if proc.stdout:
        tails["stdout_tail"] = proc.stdout[-2000:]
    if proc.stderr:
        tails["stderr_tail"] = proc.stderr[-2000:]
    return tails


def prune(root: pathlib.Path, keep) -> None:
    """Delete everything in root except entries whose name keep() accepts."""
    for entry in root.iterdir():
        if keep(entry.name):
            continue
        if entry.is_dir():
            shutil.rmtree(entry)
        else:
            entry.unlink()


GROUNDTEX_OWNED_FILES = ("groundtex.extraction.json", "groundtex.pdf",
                         "groundtex.report.json")
GROUNDTEX_OWNED_DIRS = ("source", "control", "groundtex.markdown")


def clear_groundtex(arxiv_id: str) -> None:
    """Remove the pipeline-owned entries from a paper's directory, and the
    directory itself once nothing else is left."""
    paper_dir = PAPERS / arxiv_id
    for name in GROUNDTEX_OWNED_FILES:
        (paper_dir / name).unlink(missing_ok=True)
    for name in GROUNDTEX_OWNED_DIRS:
        shutil.rmtree(paper_dir / name, ignore_errors=True)
    if paper_dir.exists() and not any(paper_dir.iterdir()):
        paper_dir.rmdir()


def absorb_groundtex(arxiv_ids: list[str], head: str) -> None:
    """Turn the pipeline's per-paper reports into result entries. A succeeded
    run keeps its deliverables in papers/<id>/; any other outcome folds
    the report's failure diagnosis into a fail entry and clears the pipeline's
    entries from the paper directory, so papers/ stays the benchmark set.
    A paper without a report (its worker never got that far) stays pending."""
    for arxiv_id in arxiv_ids:
        report_path = PAPERS / arxiv_id / "groundtex.report.json"
        if not report_path.exists():
            continue
        report = json.loads(report_path.read_text())
        if report["status"] == "succeeded":
            write_result(arxiv_id, "groundtex",
                         {"status": "ok", "groundtex_commit": head})
            continue
        failure = {"status": report["status"], **report.get("failure", {})}
        clear_groundtex(arxiv_id)
        write_result(arxiv_id, "groundtex",
                     {"status": "fail", "groundtex_commit": head,
                      "failure": failure})


def stage_groundtex(arxiv_ids: list[str], jobs: int) -> None:
    dirty = subprocess.run(
        ["git", "-C", str(GROUNDTEX_ROOT), "status", "--porcelain"],
        capture_output=True, text=True, check=True).stdout
    if dirty:
        sys.exit(f"{GROUNDTEX_ROOT} has uncommitted changes — commit them "
                 "before running the groundtex stage")
    head = subprocess.run(
        ["git", "-C", str(GROUNDTEX_ROOT), "rev-parse", "HEAD"],
        capture_output=True, text=True, check=True).stdout.strip()
    pending = [i for i in arxiv_ids if result_status(i, "groundtex") is None]
    print(f"groundtex: {len(pending)} paper(s) to run, "
          f"{len(arxiv_ids) - len(pending)} already done")
    if pending:
        subprocess.run(
            ["uv", "run", "groundtex", "run", *pending, "--jobs", str(jobs),
             "--out-root", str(PAPERS), "--eprint-cache", str(EPRINTS),
             "--compile-timeout", str(GROUNDTEX_COMPILE_TIMEOUT)],
            cwd=GROUNDTEX_ROOT, check=False)
        absorb_groundtex(pending, head)


def run_docgenome(arxiv_id: str) -> dict:
    src = RUNS / "docgenome" / arxiv_id
    extract_source(arxiv_id, src)
    started = time.monotonic()
    proc = subprocess.run(
        ["docker", "run", "--rm", "--init", *AS_HOST_USER, "-v", f"{src}:/paper",
         "-e", f"DOCGENOME_TIMEOUT={DOCGENOME_TIMEOUT}", "bench-docgenome"],
        capture_output=True, text=True, errors="replace")
    seconds = round(time.monotonic() - started, 1)
    if proc.returncode == 124:
        shutil.rmtree(src)
        return {"status": "timeout", "seconds": seconds}
    if proc.returncode != 0:
        shutil.rmtree(src)
        return {"status": "fail", "seconds": seconds, **log_tails(proc)}
    # Each page's annotations in array order, source_code unchanged, joined
    # by blank lines. A paragraph that a column or page break cuts repeats
    # its full source on every piece; a later piece points to the earlier
    # one by parent_block. A piece on the same page as its parent is
    # skipped. page_index is 0-based over the paper_colored renders; a page
    # without annotations has no file.
    result_dir = src / "output" / "result"
    annotations = json.loads(
        (result_dir / "order_annotation.json").read_text())["annotations"]
    blocks = {annotation["block_id"]: annotation for annotation in annotations}
    page_images = sorted((src / "output" / "paper_colored").glob("thread-*.jpg"))
    pages: dict[int, list[str]] = {}
    for annotation in annotations:
        if not 0 <= annotation["page_index"] < len(page_images):
            raise ValueError(f"page_index out of range: {annotation['page_index']}")
        parent = blocks.get(annotation["parent_block"])
        if (parent is not None
                and parent["source_code"] == annotation["source_code"]
                and parent["page_index"] == annotation["page_index"]):
            continue
        pages.setdefault(annotation["page_index"] + 1, []).append(
            annotation["source_code"])
    dest = PAPERS / arxiv_id
    md_dir = dest / "docgenome.markdown"
    shutil.rmtree(md_dir, ignore_errors=True)
    md_dir.mkdir(parents=True)
    for page_no, sources in pages.items():
        (md_dir / f"{page_no:03d}.mmd").write_text("\n\n".join(sources) + "\n")
    # The PDF is assembled from the renders; DocGenome renders at 200 dpi.
    images = []
    for path in page_images:
        with Image.open(path) as image:
            images.append(image.convert("RGB"))
    images[0].save(dest / "docgenome.pdf", save_all=True,
                   append_images=images[1:], resolution=200)
    prune(src, lambda name: name == "output")
    prune(src / "output", lambda name: name in ("result", "paper_colored"))
    return {"status": "ok", "seconds": seconds}


def find_main_tex(src: pathlib.Path) -> str:
    """Main tex file per 00README.json (usage == toplevel), else the first
    .tex with a \\documentclass, else empty."""
    readme = src / "00README.json"
    if readme.exists():
        for source in json.loads(readme.read_text()).get("sources", []):
            if source.get("usage") == "toplevel":
                return source["filename"]
    for tex_path in sorted(src.glob("*.tex")):
        if "\\documentclass" in tex_path.read_text(errors="replace"):
            return tex_path.name
    return ""


def run_nougat(arxiv_id: str) -> dict:
    src = RUNS / "nougat" / arxiv_id
    extract_source(arxiv_id, src)
    main_tex = find_main_tex(src)
    if not main_tex:
        shutil.rmtree(src)
        return {"status": "fail", "error": "no main tex file"}
    started = time.monotonic()
    # The authors drove LaTeXML through engrafo (nougat issue #10). --init
    # passes stop's SIGTERM on; timeout reports 124.
    proc = subprocess.run(
        ["docker", "run", "--rm", "--init", *AS_HOST_USER,
         "-v", f"{src}:/workdir", "-w", "/workdir",
         "bench-engrafo", "bash", "-c",
         f"timeout {ENGRAFO_TIMEOUT} engrafo '{main_tex}' /workdir/engrafo-out"],
        capture_output=True, text=True, errors="replace")
    seconds = round(time.monotonic() - started, 1)
    if proc.returncode == 124:
        shutil.rmtree(src)
        return {"status": "timeout", "seconds": seconds}
    if proc.returncode != 0 or not (src / "engrafo-out" / "index.html").exists():
        shutil.rmtree(src)
        return {"status": "fail", "seconds": seconds, **log_tails(proc)}
    proc = subprocess.run(
        ["docker", "run", "--rm", "--init", *AS_HOST_USER, "-v", f"{src}:/paper",
         "-e", f"MAIN_TEX={main_tex}",
         "-e", f"NOUGAT_TIMEOUT={NOUGAT_TIMEOUT}", "bench-nougat"],
        capture_output=True, text=True, errors="replace")
    seconds = round(time.monotonic() - started, 1)
    if proc.returncode == 124:
        shutil.rmtree(src)
        return {"status": "timeout", "seconds": seconds}
    if proc.returncode != 0:
        shutil.rmtree(src)
        return {"status": "fail", "seconds": seconds, **log_tails(proc)}
    # Pages the splitter dropped have no .mmd; a file past num_pages is the
    # splitter's remainder after the last PDF page and is not copied.
    pages_dir = src / "nougat" / "pages" / "main"
    num_pages = json.loads((pages_dir / "meta.json").read_text())["num_pages"]
    dest = PAPERS / arxiv_id
    md_dir = dest / "nougat.markdown"
    shutil.rmtree(md_dir, ignore_errors=True)
    md_dir.mkdir(parents=True)
    for page_no in range(1, num_pages + 1):
        path = pages_dir / f"{page_no:02d}.mmd"
        if path.exists():
            shutil.copyfile(path, md_dir / f"{page_no:03d}.mmd")
    shutil.copyfile(src / "nougat" / "pdfs" / "main.pdf", dest / "nougat.pdf")
    prune(src, lambda name: name in ("nougat", "engrafo-out"))
    return {"status": "ok", "seconds": seconds}


def nvpdftex_page_markdown(annotations: list[dict]) -> str:
    """One page's annotations in array order, content unchanged except for
    NVpdftex's <tbc> markers, joined by blank lines.

    A Text ending in <tbc> continues in the next Text that starts with
    <tbc>, when only floats, footnotes, and page furniture lie between
    them: the continuation is appended to the fragment, with one space or
    none after a trailing hyphen, and leaves its own position. A piece with
    both markers keeps the paragraph open. All other markers are dropped.
    """
    interrupters = {"Picture", "Caption", "Table", "Footnote", "Page-header", "Page-footer"}
    paragraphs: list[str] = []
    open_fragment: int | None = None    # index of the paragraph awaiting a continuation
    for annotation in annotations:
        content = annotation["content"]
        is_text = annotation["category_id"] == "Text"
        text = content.replace("<tbc>", "")
        if is_text and content.startswith("<tbc>") and open_fragment is not None:
            fragment = paragraphs[open_fragment].rstrip()
            separator = "" if fragment.endswith("-") else " "
            paragraphs[open_fragment] = fragment + separator + text.lstrip()
            if not content.endswith("<tbc>"):
                open_fragment = None
            continue
        if annotation["category_id"] not in interrupters:
            open_fragment = None
        if "<tbc>" in content and not text.strip():
            continue
        paragraphs.append(text.strip() if "<tbc>" in content else content)
        if is_text and content.endswith("<tbc>"):
            open_fragment = len(paragraphs) - 1
    return "\n\n".join(paragraphs) + "\n"


def run_nvpdftex(arxiv_id: str) -> dict:
    src = RUNS / "nvpdftex" / arxiv_id
    extract_source(arxiv_id, src)
    main_tex = find_main_tex(src)
    if not main_tex:
        shutil.rmtree(src)
        return {"status": "fail", "error": "no main tex file"}
    started = time.monotonic()
    proc = subprocess.run(
        ["docker", "run", "--rm", "--init", *AS_HOST_USER, "-v", f"{src}:/paper",
         "-e", f"MAIN_TEX={main_tex}",
         "-e", f"NVPDFTEX_TIMEOUT={NVPDFTEX_TIMEOUT}", "bench-nvpdftex"],
        capture_output=True, text=True, errors="replace")
    seconds = round(time.monotonic() - started, 1)
    if proc.returncode == 124:
        shutil.rmtree(src)
        return {"status": "timeout", "seconds": seconds}
    if proc.returncode != 0:
        shutil.rmtree(src)
        return {"status": "fail", "seconds": seconds, **log_tails(proc)}
    # The launcher prepends a preamble marker to the main tex file; the PDF
    # is its compiled <stem>.pdf. gs numbers the page renders 1..N over the
    # whole PDF. A page without a flat_layout.json has no file.
    marked_tex = next(path for path in sorted(src.glob("*.tex"))
                      if path.read_bytes().startswith(b"% NVpdftex LaTeX Preamble"))
    source_pdf = marked_tex.with_suffix(".pdf").name
    num_pages = len(list(src.glob("nvpdftex_page_*.png")))
    dest = PAPERS / arxiv_id
    md_dir = dest / "nvpdftex.markdown"
    shutil.rmtree(md_dir, ignore_errors=True)
    md_dir.mkdir(parents=True)
    for page_no in range(1, num_pages + 1):
        layout_path = src / f"nvpdftex_page_{page_no}.flat_layout.json"
        if layout_path.exists():
            annotations = json.loads(layout_path.read_text())["ann"]
            (md_dir / f"{page_no:03d}.mmd").write_text(nvpdftex_page_markdown(annotations))
    shutil.copyfile(src / source_pdf, dest / "nvpdftex.pdf")
    prune(src, lambda name: name.endswith(".tex")
          or name.startswith("nvpdftex_page_") or name == source_pdf)
    return {"status": "ok", "seconds": seconds}


def run_rainbow(arxiv_id: str) -> dict:
    src = RUNS / "rainbow" / arxiv_id
    shutil.rmtree(src, ignore_errors=True)
    src.mkdir(parents=True)
    shutil.copyfile(source_tarball(arxiv_id), src / f"{arxiv_id}.gz")
    started = time.monotonic()
    proc = subprocess.run(
        ["docker", "run", "--rm", "--init", "--shm-size", "2g", "-v", f"{src}:/paper",
         "-e", f"HOST_UID={os.getuid()}", "-e", f"HOST_GID={os.getgid()}",
         "-e", f"ARXIV_ID={arxiv_id}", "-e", f"RAINBOW_TIMEOUT={RAINBOW_TIMEOUT}",
         "bench-rainbow"],
        capture_output=True, text=True, errors="replace")
    seconds = round(time.monotonic() - started, 1)
    if proc.returncode == 124:
        shutil.rmtree(src)
        return {"status": "timeout", "seconds": seconds}
    if proc.returncode != 0:
        shutil.rmtree(src)
        return {"status": "fail", "seconds": seconds, **log_tails(proc)}
    # data_maker names a page <id>_<page_index>.mmd, page_index 0-based over
    # the PDF. It stops at the first page with only references or with less
    # than 50 characters; that page and all later pages have no file.
    out = src / "out"
    page_files = list((out / "olmocr" / "mmd").glob("*.mmd"))
    if not page_files:
        shutil.rmtree(src)
        return {"status": "fail", "seconds": seconds, "error": "no Markdown pages"}
    dest = PAPERS / arxiv_id
    md_dir = dest / "rainbow.markdown"
    shutil.rmtree(md_dir, ignore_errors=True)
    md_dir.mkdir(parents=True)
    for path in page_files:
        page_index = int(path.stem.rsplit("_", 1)[1])
        shutil.copyfile(path, md_dir / f"{page_index + 1:03d}.mmd")
    shutil.copyfile(out / f"{arxiv_id}.pdf", dest / "rainbow.pdf")
    prune(src, lambda name: name == "out")
    prune(out / "olmocr", lambda name: name == "mmd")
    return {"status": "ok", "seconds": seconds}


def run_pool_stage(pipeline: str, arxiv_ids: list[str], jobs: int) -> None:
    """Run one paper-parallel stage (docgenome, nougat, nvpdftex, or
    rainbow) over its pending ids."""
    runner = {"docgenome": run_docgenome, "nougat": run_nougat,
              "nvpdftex": run_nvpdftex, "rainbow": run_rainbow}[pipeline]
    pending = [i for i in arxiv_ids if result_status(i, pipeline) is None]
    print(f"{pipeline}: {len(pending)} paper(s) to run, "
          f"{len(arxiv_ids) - len(pending)} already done")
    with concurrent.futures.ThreadPoolExecutor(max_workers=jobs) as pool:
        futures = {pool.submit(runner, arxiv_id): arxiv_id
                   for arxiv_id in pending}
        for future in concurrent.futures.as_completed(futures):
            arxiv_id = futures[future]
            try:
                result = future.result()
            except Exception as error:
                result = {"status": "fail", "error": repr(error)}
            write_result(arxiv_id, pipeline, result)
            print(f"  {arxiv_id}: {result['status']}"
                  f" ({result.get('seconds', '?')}s)")


def stage_report(arxiv_ids: list[str]) -> None:
    for pipeline in PIPELINES:
        counts: dict[str, int] = {}
        for arxiv_id in arxiv_ids:
            status = result_status(arxiv_id, pipeline) or "pending"
            counts[status] = counts.get(status, 0) + 1
        print(f"{pipeline}: " + "  ".join(
            f"{key} {count}" for key, count in sorted(counts.items())))
    intersection = [
        arxiv_id for arxiv_id in arxiv_ids
        if all(result_status(arxiv_id, p) == "ok" for p in PIPELINES)]
    print(f"intersection (all ok): {len(intersection)}")
    for pipeline in PIPELINES:
        total = extracted = 0
        for arxiv_id in intersection:
            md_dir = PAPERS / arxiv_id / f"{pipeline}.markdown"
            if md_dir.is_dir():
                with playa.open(md_dir.with_suffix(".pdf")) as pdf:
                    page_count = len(pdf.pages)
                availability = page_availability(read_markdown(md_dir), page_count)
                total += len(availability)
                extracted += sum(availability.values())
        if total:
            print(f"{pipeline} coverage: {extracted}/{total} pages extracted "
                  f"({100 * extracted / total:.1f}%), {total - extracted} not extracted")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--stage", required=True,
                        choices=["groundtex", "docgenome", "nougat", "nvpdftex",
                                 "rainbow", "report"])
    parser.add_argument("--jobs", type=int, default=4,
                        help="parallel papers, or pipeline workers (groundtex)")
    parser.add_argument("--limit", type=int, default=0,
                        help="only the first N pool papers (0 = all)")
    parser.add_argument("--ids", nargs="*", default=[],
                        help="run these arxiv ids instead of the pool")
    parser.add_argument("--bench-set", action="store_true",
                        help="run the papers of bench_set.json instead of the pool")
    parser.add_argument("--redo", action="store_true",
                        help="forget the --ids papers' results for this "
                             "stage before running")
    args = parser.parse_args()
    if args.redo and (not args.ids or args.stage == "report"):
        sys.exit("--redo needs --ids and a pipeline stage")

    if args.ids:
        arxiv_ids = args.ids
    elif args.bench_set:
        bench_set = json.loads(BENCH_SET.read_text())
        arxiv_ids = [arxiv_id for ids in bench_set["papers"].values() for arxiv_id in ids]
    else:
        pool = json.loads(POOL_PATH.read_text())
        arxiv_ids = [paper["id"] for paper in pool["papers"]]
    if args.limit:
        arxiv_ids = arxiv_ids[:args.limit]

    if args.redo:
        for arxiv_id in args.ids:
            if args.stage == "groundtex":
                clear_groundtex(arxiv_id)
            else:
                paper_dir = PAPERS / arxiv_id
                (paper_dir / f"{args.stage}.pdf").unlink(missing_ok=True)
                shutil.rmtree(paper_dir / f"{args.stage}.markdown",
                              ignore_errors=True)
                if paper_dir.exists() and not any(paper_dir.iterdir()):
                    paper_dir.rmdir()
            if arxiv_id in results(args.stage):
                del results(args.stage)[arxiv_id]
                save_results(args.stage)
    if args.stage == "groundtex":
        stage_groundtex(arxiv_ids, args.jobs)
    elif args.stage in ("docgenome", "nougat", "nvpdftex", "rainbow"):
        eligible = [
            arxiv_id for arxiv_id in arxiv_ids
            if result_status(arxiv_id, "groundtex") == "ok"]
        print(f"{args.stage}: {len(eligible)} of {len(arxiv_ids)} paper(s) "
              f"eligible (groundtex ok)")
        run_pool_stage(args.stage, eligible, args.jobs)
    else:
        stage_report(arxiv_ids)


if __name__ == "__main__":
    main()
