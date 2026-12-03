"""Page availability and validation summaries shared by judging and reporting."""

import collections
import copy
import hashlib
import json
import math
import random
from pathlib import Path

SCHEMA_VERSION = 3

# Flagged pages of each pipeline that enter the manual review sample; None
# takes all of them.
REVIEW_PAGES = {"groundtex": None, "nvpdftex": 40, "nougat": 40,
                "docgenome": 40, "rainbow": 40}
BOOTSTRAP_SAMPLES = 2000


def read_markdown(md_dir: Path) -> dict[int, str]:
    """Page texts of a <pipeline>.markdown/ folder, keyed by 1-based page_no."""
    return {int(path.stem): path.read_text() for path in sorted(md_dir.glob("*.mmd"))}


def page_availability(markdown: dict[int, str], page_count: int | None = None) -> dict[int, bool]:
    """A page file with non-whitespace text constitutes a supplied extraction."""
    count = page_count if page_count is not None else max(markdown, default=0)
    states = dict.fromkeys(range(1, count + 1), False)
    for number, text in markdown.items():
        if number not in states:
            raise ValueError(f"out-of-range page_no: {number}")
        states[number] = bool(text.strip())
    return states


def report_pages(availability: dict[int, bool], prior: dict | None = None,
                 updates: list[dict] | None = None) -> list[dict]:
    """Merge judgments while keeping unavailable and unjudged pages explicit."""
    old = {p["page_no"]: p for p in prior.get("pages", [])} if prior else {}
    new = {p["page_no"]: p for p in updates or []}
    if new.keys() - availability.keys():
        raise ValueError("judgment refers to an out-of-range page")
    pages = []
    for number, available in availability.items():
        if not available:
            page = {"page_no": number, "status": "not_extracted", "issues": []}
        elif number in new:
            page = copy.deepcopy(new[number])
            page["status"] = "judge_error" if page.get("error") else "judged"
        elif number in old:
            page = copy.deepcopy(old[number])
        else:
            page = {"page_no": number, "status": "not_judged", "issues": []}
        pages.append(page)
    return pages


def statistics(pages: list[dict]) -> dict:
    """Quality counts exclude unavailable pages."""
    counts = dict.fromkeys(("clean", "flagged", "judge_error", "not_judged"), 0)
    missing = 0
    issues: collections.Counter[str] = collections.Counter()
    for page in pages:
        status = page["status"]
        if status == "not_extracted":
            missing += 1
        elif status in ("judge_error", "not_judged"):
            counts[status] += 1
        elif status == "judged":
            counts["flagged" if page["issues"] else "clean"] += 1
            issues.update(i["kind"] for i in page["issues"])
        else:
            raise ValueError(f"unknown validation status: {status}")
    return {"coverage": {"total": len(pages), "extracted": len(pages) - missing,
                         "not_extracted": missing},
            "judgment_counts": counts, "issue_counts": dict(issues)}


def with_statistics(report: dict, pages: list[dict]) -> dict:
    result = copy.deepcopy(report)
    result.update({"schema_version": SCHEMA_VERSION, "pages": pages})
    summary = statistics(pages)
    result["coverage"] = summary["coverage"]
    result["judgment_counts"] = summary["judgment_counts"]
    result["issue_counts"] = {**dict.fromkeys(report.get("issue_counts", {}), 0),
                              **summary["issue_counts"]}
    return result


def load_report(path: Path) -> dict:
    """Read a report against its matching Markdown folder."""
    report = json.loads(path.read_text())
    md_dir = path.with_name(path.name.replace(".validation.json", ".markdown"))
    if not md_dir.is_dir():
        raise FileNotFoundError(f"{path}: no Markdown folder {md_dir}")
    markdown = read_markdown(md_dir)
    # Reports include PDF pages that have no page file.
    count = report.get("coverage", {}).get("total")
    availability = page_availability(markdown, count)
    return with_statistics(report, report_pages(availability, report))


def review_sample(reports: dict[str, dict[str, dict]]) -> set[tuple[str, str, int]]:
    """The (paper, pipeline, page_no) of the review sample: per pipeline, the
    REVIEW_PAGES flagged pages with the smallest seeded hash."""
    sample = set()
    for pipeline, by_paper in reports.items():
        flagged = [(hashlib.sha256(f"review-42/{paper}/{pipeline}/{page['page_no']}"
                                   .encode()).digest(), paper, page["page_no"])
                   for paper, report in by_paper.items() for page in report["pages"]
                   if page["status"] == "judged" and page["issues"]]
        for _, paper, page_no in sorted(flagged)[:REVIEW_PAGES[pipeline]]:
            sample.add((paper, pipeline, page_no))
    return sample


def review_verdict(page: dict) -> str | None:
    """None until every issue is marked; then confirmed (an issue is legit) or
    false_alarm (every issue is false_positive)."""
    marks = [issue.get("mark") for issue in page["issues"]]
    if not marks or None in marks:
        return None
    return "confirmed" if "legit" in marks else "false_alarm"


def load_shared_reports(papers_dir: Path) -> tuple[dict[str, dict[str, dict]], list[str]]:
    """Valid reports of the bench set papers (bench_set.json next to
    papers_dir) that every judged pipeline covers, keyed by pipeline and
    paper, and the reasons for the skipped reports."""
    bench_set = json.loads((papers_dir.parent / "bench_set.json").read_text())
    bench_papers = {paper for ids in bench_set["papers"].values() for paper in ids}
    reports: dict[str, dict[str, dict]] = collections.defaultdict(dict)
    skipped = []
    for path in sorted(papers_dir.glob("*/*.validation.json")):
        if path.parent.name not in bench_papers:
            continue
        try:
            report = load_report(path)
        except FileNotFoundError as error:
            skipped.append(str(error))
            continue
        reports[path.name.removesuffix(".validation.json")][path.parent.name] = report
    shared = set.intersection(*map(set, reports.values())) if reports else set()
    return ({pipeline: {paper: by_paper[paper] for paper in sorted(shared)}
             for pipeline, by_paper in sorted(reports.items())}, skipped)


def paper_tally(paper: str, pipeline: str, report: dict,
                sample: set[tuple[str, str, int]]) -> collections.Counter:
    """Page outcomes, issues by kind and review sample (review_sample) of one
    report. The issues on decided sample pages and their false alarms by kind
    are counted apart for corrected_measures."""
    tally = collections.Counter(report["judgment_counts"])
    tally["not_extracted"] = report["coverage"]["not_extracted"]
    for page in report["pages"]:
        if page["status"] != "judged" or not page["issues"]:
            continue
        tally.update(f"issues:{issue['kind']}" for issue in page["issues"])
        if (paper, pipeline, page["page_no"]) not in sample:
            continue
        tally["sampled"] += 1
        verdict = review_verdict(page)
        if verdict:
            tally[verdict] += 1
            tally["decided_issues"] += len(page["issues"])
            tally.update(f"false_alarms:{issue['kind']}" for issue in page["issues"]
                         if issue["mark"] == "false_positive")
    return tally


def corrected_measures(tally: collections.Counter) -> dict:
    """Shares of all PDF pages and of judged pages (%) and issues per 100 judged
    pages, raw and corrected for the judge's false alarms. The paper compares
    the pipelines on their judged pages: GroundTeX rejects only whole papers,
    which the bench set leaves out, while other pipelines also drop single
    pages. The correction moves the flagged
    pages times the false-alarm share of the decided sample pages from flagged
    to clean. Each issue kind loses its false alarms on the decided sample
    pages, scaled by all issues over the issues on these pages, so the total
    shrinks to the issue precision. Without a decided sample page, the
    corrected measures equal the raw ones."""
    judged = tally["clean"] + tally["flagged"]
    pages = judged + tally["not_extracted"]
    decided = tally["confirmed"] + tally["false_alarm"]
    cleared = tally["flagged"] * tally["false_alarm"] / decided if decided else 0.0
    kinds = sorted(key.removeprefix("issues:") for key in tally if key.startswith("issues:"))
    issues = sum(tally[f"issues:{kind}"] for kind in kinds)
    false_alarms = sum(tally[f"false_alarms:{kind}"] for kind in kinds)
    scale = issues / tally["decided_issues"] if tally["decided_issues"] else 0.0

    def share(n):
        return 100 * n / pages if pages else math.nan

    def rate(n):
        return 100 * n / judged if judged else math.nan

    return {
        "pages": pages, "judged": judged,
        "clean": share(tally["clean"]), "flagged": share(tally["flagged"]),
        "not_extracted": share(tally["not_extracted"]),
        "corrected_clean": share(tally["clean"] + cleared),
        "corrected_flagged": share(tally["flagged"] - cleared),
        "clean_judged": rate(tally["clean"]), "flagged_judged": rate(tally["flagged"]),
        "corrected_clean_judged": rate(tally["clean"] + cleared),
        "corrected_flagged_judged": rate(tally["flagged"] - cleared),
        "issues": rate(issues), "corrected_issues": rate(issues - scale * false_alarms),
        "by_kind": {kind: rate(tally[f"issues:{kind}"]) for kind in kinds},
        "corrected_by_kind": {kind: rate(tally[f"issues:{kind}"]
                                         - scale * tally[f"false_alarms:{kind}"])
                              for kind in kinds},
        "issue_precision": (100 * (1 - false_alarms / tally["decided_issues"])
                            if tally["decided_issues"] else math.nan),
    }


def bootstrap_intervals(tallies: list[collections.Counter],
                        keys: tuple[str, ...]) -> dict[str, tuple[float, float]]:
    """95% intervals of corrected_measures over papers drawn with replacement."""
    rng = random.Random(0)
    draws = []
    for _ in range(BOOTSTRAP_SAMPLES):
        total: collections.Counter = collections.Counter()
        for tally in rng.choices(tallies, k=len(tallies)):
            total.update(tally)
        draws.append(corrected_measures(total))
    low, high = int(0.025 * BOOTSTRAP_SAMPLES), int(0.975 * BOOTSTRAP_SAMPLES) - 1
    intervals = {}
    for key in keys:
        values = sorted(draw[key] for draw in draws)
        intervals[key] = (values[low], values[high])
    return intervals
