"""python -m tests.matchbench [check|accept|labels|mutate|import|replay|refresh|drift|calibrate|results]
- see docs/match-testing.md."""

from __future__ import annotations

import argparse
import sys

from . import bench


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m tests.matchbench", description=__doc__)
    sub = ap.add_subparsers(dest="cmd")
    check = sub.add_parser("check", help="run offline, print the scoreboard, exit 1 if the gate fails (default)")
    check.add_argument("-v", "--verbose", action="store_true",
                       help="also list the weak labels and the full out-of-scope reasons")
    acc = sub.add_parser("accept", help="make this run the baseline; every changed row records --why")
    acc.add_argument("--why", required=True)
    acc.add_argument("--allow-regression", action="store_true",
                     help="accept a row that left the pool or stopped being right (the owner's call)")
    lab = sub.add_parser("labels", help="labels.csv upkeep: --write adds DB-labelled rows and rewrites the "
                                        "evidence columns (never a label itself)")
    lab.add_argument("--write", action="store_true", required=True)
    mut = sub.add_parser("mutate", help="re-run the corpus with one constant moved at a time and print the delta "
                                        "(pre-release check; not part of the CI gate)")
    mut.add_argument("--cases", action="store_true",
                     help="meta-mutation: flip every expectation of every adversarial case instead, and say "
                          "which the gate notices (load-bearing) and which are decoration (~1 s)")
    mut.add_argument("--only", default="", help="only constants (with --cases: cases) whose name contains this")
    mut.add_argument("--record", action="store_true", help="write the profile to mutations.csv")
    mut.add_argument("--check", action="store_true", help="exit 1 if the profile differs from mutations.csv")
    imp = sub.add_parser("import", help="merge a state database into corpus.csv (read-only on the DB)")
    imp.add_argument("--db", required=True)
    imp.add_argument("--drop-missing", action="store_true")
    sub.add_parser("refresh", help="fetch the lookups the frozen cache is missing (network; additions only)")
    dr = sub.add_parser("drift", help="re-fetch every frozen response live and report what would change")
    dr.add_argument("--out", default="", help="write the live catalog here (never over the frozen one)")
    sub.add_parser("calibrate", help="how closely the synthetic catalog model reproduces the frozen answers")
    rep = sub.add_parser("replay", help="re-decide every unit with an asin_override from a state DB "
                                        "(read-only, offline); exit 1 if one would auto-convert another ASIN")
    rep.add_argument("--db", required=True, help="path to the state database (opened read-only)")
    rep.add_argument("--all", action="store_true", help="also print the rows whose decision is unchanged")
    rep.add_argument("--json", action="store_true", help="print the rows as a JSON list")
    res = sub.add_parser("results", help="print this run's per-row results as CSV")
    res.add_argument("--all", action="store_true", help="include the adversarial cases")
    args = ap.parse_args(argv)

    cmd = args.cmd or "check"
    if cmd == "import":
        print(bench.import_db(args.db, args.drop_missing))
        return 0
    if cmd == "replay":
        import sqlite3

        from . import replay

        try:
            results = replay.replay(args.db)
        except (sqlite3.Error, OSError) as exc:
            print(f"replay: cannot read {args.db}: {exc}", file=sys.stderr)
            return 2
        print(replay.render_json(results, args.all) if args.json else replay.render_text(results, args.all))
        return replay.exit_code(results)
    if cmd == "labels":
        print(bench.write_labels())
        return 0
    if cmd == "mutate":
        run_mutation = bench.mutate_cases if args.cases else bench.mutate
        text, code = run_mutation(args.only, args.record, args.check)
        print(text)
        return code
    if cmd == "refresh":
        print(bench.refresh())
        return 0
    if cmd == "calibrate":
        print(bench.calibrate())
        return 0
    if cmd == "drift":
        print(bench.drift(args.out))
        return 0
    run, _ = bench.run_bench()
    if cmd == "accept":
        ok, message = bench.accept(run, args.why, args.allow_regression)
        print(message)
        return 0 if ok else 1
    if cmd == "results":
        import csv

        writer = csv.DictWriter(sys.stdout, fieldnames=bench.RESULT_FIELDS[:-1], lineterminator="\n",
                                extrasaction="ignore")
        writer.writeheader()
        writer.writerows(run.rows() if args.all else [bench.result_row(o) for o in run.corpus])
        return 0
    g = bench.gate(run, bench.load_baseline())
    print(bench.scoreboard(run, g, verbose=getattr(args, "verbose", False)))
    return 0 if g.ok else 1


if __name__ == "__main__":
    sys.exit(main())
