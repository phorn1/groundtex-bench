"""Grow the all-pipelines-ok intersection to a per-stratum target and
write the bench set.

Pool papers are processed in an order shuffled with the pool's seed (the
pool file itself is id-sorted per stratum), so the harvested papers are a
uniform random sample no matter where the run stops. Each round pushes a chunk through
the run_pipelines stages; the recorded outcomes make everything
resumable. Chunk mechanics and the straggler sweep live in README.md.

Once every stratum reaches the target, the first --target all-ok papers
per stratum in that order become the bench set, bench_set.json. An
existing file with a different set stops the run.

Usage:
    uv run harvest_intersection.py [--target 10] [--chunk 50] [--jobs 6]
    uv run harvest_intersection.py --dry-run
"""

import argparse
import json
import random
import sys

import run_pipelines

BENCH_SET = run_pipelines.BENCH_SET


def intersection_by_stratum(stratum_of: dict[str, str]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for arxiv_id, stratum in stratum_of.items():
        if all(run_pipelines.result_status(arxiv_id, p) == "ok"
               for p in run_pipelines.PIPELINES):
            counts[stratum] = counts.get(stratum, 0) + 1
    return counts


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--target", type=int, default=10,
                        help="intersection papers per stratum")
    parser.add_argument("--chunk", type=int, default=50,
                        help="papers per stage round")
    parser.add_argument("--jobs", type=int, default=6)
    parser.add_argument("--dry-run", action="store_true",
                        help="show status and the next chunk, process nothing")
    args = parser.parse_args()

    pool = json.loads(run_pipelines.POOL_PATH.read_text())
    stratum_of = {p["id"]: p["stratum"] for p in pool["papers"]}
    order = [p["id"] for p in pool["papers"]]
    random.Random(pool["seed"]).shuffle(order)

    while True:
        counts = intersection_by_stratum(stratum_of)
        below = {s for s in sorted(set(stratum_of.values()))
                 if counts.get(s, 0) < args.target}
        print("intersection: " + "  ".join(
            f"{s} {counts.get(s, 0)}/{args.target}"
            for s in sorted(set(stratum_of.values()))))
        if not below:
            print("all strata at target")
            if args.dry_run:
                break
            papers: dict[str, list[str]] = {s: [] for s in sorted(set(stratum_of.values()))}
            for arxiv_id in order:
                selected = papers[stratum_of[arxiv_id]]
                if len(selected) < args.target and all(
                        run_pipelines.result_status(arxiv_id, p) == "ok"
                        for p in run_pipelines.PIPELINES):
                    selected.append(arxiv_id)
            bench_set = {"seed": pool["seed"], "per_stratum": args.target, "papers": papers}
            if BENCH_SET.exists() and json.loads(BENCH_SET.read_text()) != bench_set:
                sys.exit(f"{BENCH_SET} holds a different set; remove it to write a new one")
            BENCH_SET.write_text(json.dumps(bench_set, indent=2) + "\n")
            print(f"bench set: {sum(len(ids) for ids in papers.values())} papers -> {BENCH_SET}")
            break
        # A straggler has groundtex ok and a later stage not yet run.
        stragglers = [
            arxiv_id for arxiv_id in order
            if stratum_of[arxiv_id] in below
            and run_pipelines.result_status(arxiv_id, "groundtex") == "ok"
            and any(run_pipelines.result_status(arxiv_id, p) is None
                    for p in ("docgenome", "nougat", "nvpdftex", "rainbow"))]
        pending = [
            i for i in order if stratum_of[i] in below
            and run_pipelines.result_status(i, "groundtex") is None]
        if not pending and not stragglers:
            print(f"pool exhausted for {sorted(below)}")
            break
        chunk = pending[:args.chunk]
        if args.dry_run:
            per_stratum: dict[str, int] = {}
            for arxiv_id in chunk:
                per_stratum[stratum_of[arxiv_id]] = \
                    per_stratum.get(stratum_of[arxiv_id], 0) + 1
            print(f"next chunk: {len(chunk)} paper(s) {per_stratum}, "
                  f"{len(pending)} pending and {len(stragglers)} straggler(s) "
                  f"in open strata")
            break

        run_pipelines.stage_groundtex(chunk, args.jobs)
        groundtex_ok = [
            i for i in stragglers + chunk
            if run_pipelines.result_status(i, "groundtex") == "ok"]
        run_pipelines.run_pool_stage("docgenome", groundtex_ok, args.jobs)
        run_pipelines.run_pool_stage("nougat", groundtex_ok, args.jobs)
        run_pipelines.run_pool_stage("nvpdftex", groundtex_ok, args.jobs)
        run_pipelines.run_pool_stage("rainbow", groundtex_ok, args.jobs)


if __name__ == "__main__":
    main()
