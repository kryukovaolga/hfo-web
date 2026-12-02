"""Command line:

    hfo-pipeline run INPUT_ROOT -o OUTPUT_ROOT [-c settings.yaml] [-w N] [--dry-run] [--force]
    hfo-pipeline discover INPUT_ROOT
    hfo-pipeline report OUTPUT_ROOT [-c settings.yaml]

run: every LabChart (.adicht) and Neuralynx recording (folder of .ncs files, or .zip) under
INPUT_ROOT, at any depth; results in OUTPUT_ROOT, in the same folder structure, as few files as
possible: per recording HFOApp's .txt files (the events), <stem>_rec_comments.tsv (the comments
of the original) and <name>_log.jsonl; at the top _log.jsonl (every run, every file found) and
_report.tsv (one row per recording, subject and channel). report: rebuild _report.tsv from the
logs (no new detection).
"""

from __future__ import annotations

import argparse
import logging
import sys

from . import __version__, settings as settings_mod
from .discover import discover
from .run import report_all, run


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="hfo-pipeline", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="process all recordings under a folder")
    r.add_argument("input_root", help="folder with the recordings (searched at any depth)")
    r.add_argument("-o", "--output-root", required=True, help="folder for the results")
    r.add_argument("-c", "--settings", help="settings YAML (steps, bands, options); default: built-in")
    r.add_argument("-w", "--workers", type=int, help="recordings processed at the same time (default: settings, 1)")
    r.add_argument("--dry-run", action="store_true", help="only list what would be processed, with a time estimate")
    r.add_argument("--force", action="store_true", help="process again recordings already done")
    r.add_argument("-v", "--verbose", action="store_true")
    d = sub.add_parser("discover", help="list the recordings and the ignored files under a folder")
    d.add_argument("input_root")
    m = sub.add_parser("report", aliases=["summarize"], help="rebuild _report.tsv of an output folder from its logs")
    m.add_argument("output_root")
    args = ap.parse_args(argv)

    if args.cmd in ("report", "summarize"):
        report_all(args.output_root)
        return 0

    if args.cmd == "discover":
        items = discover(args.input_root)
        for i in items:
            print(f"{i.kind or 'ignored':10s} {i.path}" + (f"  ({i.reason})" if i.reason else ""))
        n = sum(i.is_recording for i in items)
        print(f"{n} recording(s), {len(items) - n} ignored")
        return 0

    logging.basicConfig(level=logging.INFO if args.verbose else logging.WARNING,
                        format="%(levelname)s %(message)s")
    try:
        s = settings_mod.load(args.settings)
        info = run(args.input_root, args.output_root, s, dry_run=args.dry_run, force=args.force,
                   workers=args.workers)
    except (ValueError, FileNotFoundError, NotADirectoryError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    return 0 if not info["counts"].get("failed") else 2


if __name__ == "__main__":
    sys.exit(main())
