"""Report per tool the outcome of its PDF pages and the quality of judged pages,
over the bench set papers that every judged tool covers.

A PDF page is clean (judged, no issues), flagged (judged, with issues) or not
extracted. The shares count the pages in these three states; judge errors and
pending pages are listed apart.

The manual review covers the flagged pages in the review sample
(validation_reports.review_sample). A page is decided when every issue is
marked: confirmed (an issue marked legit) or a false alarm (every issue marked
false_positive). validation_reports.corrected_measures corrects the clean share
and the issues per 100 judged pages with the decided sample pages. Intervals
are 95% bootstrap intervals over papers.

Usage: uv run summarize_validations.py
"""

import collections
from pathlib import Path

from validation_reports import (
    bootstrap_intervals,
    corrected_measures,
    load_shared_reports,
    paper_tally,
    review_sample,
)

ROOT = Path(__file__).resolve().parent
INTERVAL_KEYS = ("clean", "corrected_clean", "clean_judged", "corrected_clean_judged",
                 "issues", "corrected_issues")


def interval(bounds: tuple[float, float]) -> str:
    return f"[{bounds[0]:.1f}, {bounds[1]:.1f}]"


def main():
    reports, skipped = load_shared_reports(ROOT / "papers")
    for reason in skipped:
        print(f"Skipped: {reason}")
    sample = review_sample(reports)
    for tool, by_paper in reports.items():
        tallies = [paper_tally(paper, tool, report, sample)
                   for paper, report in by_paper.items()]
        total: collections.Counter = collections.Counter()
        for tally in tallies:
            total.update(tally)
        measures = corrected_measures(total)
        if not measures["pages"]:
            print(f"{tool}: {len(tallies)} papers, no page with an outcome")
            continue
        intervals = bootstrap_intervals(tallies, INTERVAL_KEYS)
        print(f"{tool}: {len(tallies)} papers, {measures['pages']} PDF pages: "
              f"clean {measures['clean']:.1f}% {interval(intervals['clean'])}, "
              f"flagged {measures['flagged']:.1f}%, "
              f"not extracted {measures['not_extracted']:.1f}%")
        judged = measures["judged"]
        quality = (f"{measures['clean_judged']:.1f}% {interval(intervals['clean_judged'])}"
                   if judged else "n/a")
        rate = (f"{measures['issues']:.1f} {interval(intervals['issues'])}"
                if judged else "n/a")
        print(f"  judged pages: {judged}, {quality} clean, {rate} issues per 100; "
              f"{total['judge_error']} judge errors, {total['not_judged']} pending")
        decided = total["confirmed"] + total["false_alarm"]
        if not decided:
            print(f"  review: {total['sampled']} sampled flagged pages, none decided")
            continue
        false_alarms = {key.removeprefix("false_alarms:"): n for key, n in sorted(total.items())
                        if key.startswith("false_alarms:")}
        confirmed_issues = total["decided_issues"] - sum(false_alarms.values())
        print(f"  review: {total['sampled']} sampled flagged pages, {decided} decided "
              f"({total['confirmed']} confirmed, {total['false_alarm']} false alarms); "
              f"issue precision {measures['issue_precision']:.1f}% "
              f"({confirmed_issues} of {total['decided_issues']} issues); false alarms "
              + (", ".join(f"{kind} {n}" for kind, n in false_alarms.items()) or "none"))
        by_kind = ", ".join(f"{kind} {value:.1f}"
                            for kind, value in measures["corrected_by_kind"].items())
        print(f"  corrected: clean {measures['corrected_clean']:.1f}% "
              f"{interval(intervals['corrected_clean'])} of PDF pages, "
              f"{measures['corrected_clean_judged']:.1f}% "
              f"{interval(intervals['corrected_clean_judged'])} of judged pages, "
              f"{measures['corrected_issues']:.1f} issues per 100 "
              f"{interval(intervals['corrected_issues'])} ({by_kind})")
    papers = len(next(iter(reports.values()), {}))
    print(f"{papers} shared papers; {len(skipped)} reports without Markdown skipped")


if __name__ == "__main__":
    main()
