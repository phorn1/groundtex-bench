"""Stratified arXiv paper sampling for the pipeline benchmark.

Harvest arXiv metadata via OAI-PMH for a submission window, keep papers whose
license permits redistribution, stratify by primary category, and draw a seeded
candidate pool per stratum. Write the pool and the selection funnel counts to
out/pool.json.

OAI datestamps track the latest revision, not the submission, so the harvest
extends --buffer-months past the window; papers revised after that horizon are
missed. Monthly harvest pages are cached under .cache/oai/.

Usage:
    uv run sample_papers.py --from 2023-01 --until 2024-12 --per-stratum 60
    uv run sample_papers.py --from 2023-01 --until 2024-12 --per-stratum 3000 --extend

--extend grows the existing pool file instead of replacing it: papers
already in the pool stay untouched (their pipeline results remain valid)
and each stratum is topped up to --per-stratum with a fresh draw from the
remaining candidates. Two seeded draws without replacement are together
still a uniform sample per stratum.
"""

import argparse
import calendar
import datetime
import json
import pathlib
import random
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

OAI_URL = "https://oaipmh.arxiv.org/oai"
OAI_NS = "{http://www.openarchives.org/OAI/2.0/}"
ARXIV_NS = "{http://arxiv.org/OAI/arXiv/}"
REQUEST_DELAY_SECONDS = 3

CACHE_DIR = pathlib.Path(__file__).resolve().parent / ".cache" / "oai"
DEFAULT_OUT = pathlib.Path(__file__).resolve().parent / "out" / "pool.json"

ALLOWED_LICENSES = {
    "http://creativecommons.org/licenses/by/3.0/",
    "http://creativecommons.org/licenses/by/4.0/",
    "http://creativecommons.org/licenses/by-sa/4.0/",
    "http://creativecommons.org/licenses/publicdomain/",
    "http://creativecommons.org/publicdomain/zero/1.0/",
}

PHYSICS_ARCHIVES = {
    "astro-ph", "cond-mat", "gr-qc", "hep-ex", "hep-lat", "hep-ph", "hep-th",
    "math-ph", "nlin", "nucl-ex", "nucl-th", "physics", "quant-ph",
}


def stratum_of(primary_category: str) -> str | None:
    archive = primary_category.split(".")[0]
    if archive == "cs":
        return "cs"
    if archive == "math":
        return "math"
    if archive in PHYSICS_ARCHIVES:
        return "physics"
    if archive in ("stat", "eess"):
        return "stat-eess"
    if archive in ("econ", "q-bio", "q-fin"):
        return "econ-bio-fin"
    return None


def oai_request(params: dict[str, str]) -> ET.Element:
    url = OAI_URL + "?" + urllib.parse.urlencode(params)
    for attempt in range(5):
        time.sleep(REQUEST_DELAY_SECONDS)
        try:
            with urllib.request.urlopen(url, timeout=60) as response:
                return ET.fromstring(response.read())
        except urllib.error.HTTPError as err:
            if err.code == 503:
                time.sleep(int(err.headers.get("Retry-After", "30")))
                continue
            raise
        except (urllib.error.URLError, TimeoutError):
            if attempt == 4:
                raise
            time.sleep(30)
    raise RuntimeError("unreachable")


def harvest_month(month: str) -> list[dict[str, str]]:
    """Return all records with an OAI datestamp in the given YYYY-MM month."""
    cache_file = CACHE_DIR / f"{month}.jsonl"
    if cache_file.exists():
        records = []
        with cache_file.open() as fh:
            for line in fh:
                records.append(json.loads(line))
        return records

    year, month_number = int(month[:4]), int(month[5:7])
    last_day = calendar.monthrange(year, month_number)[1]
    params = {
        "verb": "ListRecords",
        "metadataPrefix": "arXiv",
        "from": f"{month}-01",
        "until": f"{month}-{last_day:02d}",
    }
    records = []
    while True:
        root = oai_request(params)
        error = root.find(f"{OAI_NS}error")
        if error is not None:
            if error.get("code") == "noRecordsMatch":
                break
            raise RuntimeError(f"OAI error for {month}: {error.get('code')}: {error.text}")
        list_records = root.find(f"{OAI_NS}ListRecords")
        assert list_records is not None
        for record in list_records.iterfind(f"{OAI_NS}record"):
            meta = record.find(f"{OAI_NS}metadata/{ARXIV_NS}arXiv")
            if meta is None:  # deleted record
                continue
            arxiv_id = meta.findtext(f"{ARXIV_NS}id")
            created = meta.findtext(f"{ARXIV_NS}created")
            categories = meta.findtext(f"{ARXIV_NS}categories")
            license_url = meta.findtext(f"{ARXIV_NS}license")
            if not arxiv_id or not created or not categories:
                continue
            records.append({
                "id": arxiv_id,
                "created": created,
                "primary_category": categories.split()[0],
                "license": license_url or "",
            })
        token = list_records.find(f"{OAI_NS}resumptionToken")
        if token is None or not token.text:
            break
        params = {"verb": "ListRecords", "resumptionToken": token.text}

    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    with cache_file.open("w") as fh:
        for record in records:
            fh.write(json.dumps(record) + "\n")
    return records


def month_range(first: str, last: str) -> list[str]:
    months = []
    year, month_number = int(first[:4]), int(first[5:7])
    while f"{year:04d}-{month_number:02d}" <= last:
        months.append(f"{year:04d}-{month_number:02d}")
        month_number += 1
        if month_number == 13:
            year, month_number = year + 1, 1
    return months


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--from", dest="window_from", required=True, metavar="YYYY-MM",
                        help="first submission month of the window")
    parser.add_argument("--until", dest="window_until", required=True, metavar="YYYY-MM",
                        help="last submission month of the window")
    parser.add_argument("--buffer-months", type=int, default=12,
                        help="harvest this many months past the window to catch revised papers")
    parser.add_argument("--per-stratum", type=int, default=60,
                        help="candidate papers to draw per stratum")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--extend", action="store_true",
                        help="top the existing pool up to --per-stratum per "
                             "stratum, keeping the current draw")
    parser.add_argument("--out", type=pathlib.Path, default=DEFAULT_OUT)
    args = parser.parse_args()

    until_year, until_month = int(args.window_until[:4]), int(args.window_until[5:7])
    total_months = until_year * 12 + (until_month - 1) + args.buffer_months
    harvest_last = f"{total_months // 12:04d}-{total_months % 12 + 1:02d}"
    current_month = datetime.date.today().strftime("%Y-%m")
    harvest_last = min(harvest_last, current_month)

    papers: dict[str, dict[str, str]] = {}
    months = month_range(args.window_from, harvest_last)
    for index, month in enumerate(months):
        records = harvest_month(month)
        for record in records:
            papers[record["id"]] = record
        print(f"[{index + 1}/{len(months)}] {month}: {len(records)} records, "
              f"{len(papers)} unique papers")

    # The ID prefix encodes the v1 submission month; the OAI created field can
    # carry a later version's date. Slash-form IDs are pre-2007 submissions.
    in_window = []
    for paper in papers.values():
        if "/" in paper["id"]:
            continue
        submitted = f"20{paper['id'][:2]}-{paper['id'][2:4]}"
        if args.window_from <= submitted <= args.window_until:
            in_window.append(paper)
    licensed = []
    for paper in in_window:
        if paper["license"] in ALLOWED_LICENSES:
            licensed.append(paper)

    candidates_by_stratum: dict[str, list[dict[str, str]]] = {}
    for paper in licensed:
        stratum = stratum_of(paper["primary_category"])
        if stratum is None:
            continue
        candidates_by_stratum.setdefault(stratum, []).append(paper)

    existing: list[dict] = []
    if args.extend:
        existing = json.loads(args.out.read_text())["papers"]
    existing_ids = {paper["id"] for paper in existing}
    existing_per_stratum: dict[str, int] = {}
    for paper in existing:
        existing_per_stratum[paper["stratum"]] = \
            existing_per_stratum.get(paper["stratum"], 0) + 1

    rng = random.Random(args.seed)
    sampled = list(existing)
    strata_funnel = {}
    for stratum in sorted(candidates_by_stratum):
        candidates = sorted(
            (paper for paper in candidates_by_stratum[stratum]
             if paper["id"] not in existing_ids),
            key=lambda paper: paper["id"])
        quota = max(0, args.per_stratum - existing_per_stratum.get(stratum, 0))
        drawn = rng.sample(candidates, min(quota, len(candidates)))
        for paper in sorted(drawn, key=lambda paper: paper["id"]):
            sampled.append({**paper, "stratum": stratum})
        strata_funnel[stratum] = {
            "candidates": len(candidates) + existing_per_stratum.get(stratum, 0),
            "sampled": len(drawn) + existing_per_stratum.get(stratum, 0)}

    pool = {
        "window": {"from": args.window_from, "until": args.window_until},
        "buffer_months": args.buffer_months,
        "seed": args.seed,
        "per_stratum": args.per_stratum,
        "allowed_licenses": sorted(ALLOWED_LICENSES),
        "funnel": {
            "harvested": len(papers),
            "in_window": len(in_window),
            "allowed_license": len(licensed),
            "strata": strata_funnel,
        },
        "papers": sampled,
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(pool, indent=2) + "\n")

    print(f"\nharvested {len(papers)} -> in window {len(in_window)} "
          f"-> allowed license {len(licensed)}")
    for stratum, counts in strata_funnel.items():
        print(f"  {stratum}: {counts['sampled']}/{counts['candidates']} sampled")
    print(f"wrote {len(sampled)} papers to {args.out}")


if __name__ == "__main__":
    main()
