"""Command line: hfo-detect RECORDING [-c config.yaml ...] [-o out_dir] [--strict-hfoapp]

RECORDING: an EDF file, a LabChart .adicht, or a Neuralynx session (folder, .zip, or one of
its .ncs files); originals are read directly, no EDF is written.
Without -c: two bands, HFO 100-250 Hz and pHFO 250-800 Hz (config.DEFAULT_BANDS).
"""

from __future__ import annotations

import argparse
import logging
import sys
import time

from . import __version__, config, pipeline, source, writer


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="hfo-detect", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("recording", help="EDF, .adicht, Neuralynx folder / .zip / .ncs")
    ap.add_argument("-c", "--config", action="append",
                    help="YAML configuration, one per band; repeat for several bands (default: the "
                         "HFO 100-250 Hz and pHFO 250-800 Hz bands; an empty YAML = HFOApp's own defaults)")
    ap.add_argument("-o", "--out-dir", help="output directory (default: next to the recording)")
    ap.add_argument("--strict-hfoapp", action="store_true",
                    help="write HFOApp's original 11-line header, without the parameter block")
    ap.add_argument("--processing", choices=["auto", "whole", "blocks"],
                    help="override processing.mode of the config (blocks: for recordings larger than RAM)")
    ap.add_argument("--tmp-dir", help="where block processing puts its scratch files (default: system temp)")
    ap.add_argument("-v", "--verbose", action="store_true")
    ap.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    args = ap.parse_args(argv)

    logging.basicConfig(level=logging.INFO if args.verbose else logging.WARNING,
                        format="%(levelname)s %(message)s")
    try:
        cfgs = config.load_all(args.config)
    except ValueError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    for cfg in cfgs:
        if args.processing:
            cfg.processing["mode"] = args.processing
        if args.tmp_dir:
            cfg.processing["tmp_dir"] = args.tmp_dir

    t0 = time.perf_counter()
    rec = source.recordings([args.recording])[0]
    with source.open_sources(rec) as items:
        for stem, reader in items:
            for res, cfg in zip(pipeline.run_bands(reader, cfgs), cfgs):
                ev_path, sm_path = writer.output_paths(rec, args.out_dir, cfg, stem)
                ev_path.parent.mkdir(parents=True, exist_ok=True)
                writer.write(res, ev_path, sm_path, strict=args.strict_hfoapp)
                n = sum(len(c.events) for c in res.channels)
                print(f"{stem} {cfg.name or ''}: {n} events in {len(res.channels)} channels".replace("  ", " "))
                print(f"  {ev_path}\n  {sm_path}")
    print(f"{time.perf_counter() - t0:.1f} s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
