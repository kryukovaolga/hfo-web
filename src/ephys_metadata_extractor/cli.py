"""Command line: ephys-metadata RECORDING [...] -o OUT_DIR — subject, comments, channels and
recording information of each block and subject, as tables (.adicht files, Neuralynx
session folders, .zip or .ncs files)."""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

from ephys_file_readers import ACCEPTS

from . import __version__
from .extract import extract


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="ephys-metadata", description=__doc__)
    ap.add_argument("inputs", nargs="+", help=f"recordings ({', '.join(ACCEPTS)}) or Neuralynx session folders")
    ap.add_argument("-o", "--out-dir", help="output directory (default: next to each input)")
    ap.add_argument("--format", default="auto", help="input format (default: from the extension)")
    ap.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    args = ap.parse_args(argv)
    for src in map(Path, args.inputs):
        t0 = time.perf_counter()
        try:
            outputs = extract(src, args.out_dir or src.parent, args.format)
        except (ValueError, ImportError) as e:
            print(f"error: {e}", file=sys.stderr)
            return 1
        for o in outputs:
            print(f"{o.recording}  (subject {o.subject}, {o.n_comments} comments)")
        print(f"{src.name}: {len(outputs)} block(s) in {time.perf_counter() - t0:.1f} s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
