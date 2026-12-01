"""Pipeline stage entry point: recordings in (EDF, or original LabChart / Neuralynx files
read directly), HFOApp event files out.

A thin wrapper around pipeline.run_bands + writer.write, the same calls as the hfo-port
command. Recordings are independent: with workers > 1 they are analyzed in parallel, one
recording per process; the files written are the same.
"""

from __future__ import annotations

from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from . import config, pipeline, source, writer

ACCEPTS = source.ACCEPTS


def detect_recording(rec: Path, cfgs: list, out_dir: Path, strict: bool = False) -> list[Path]:
    """All bands on every block / animal of one recording; returns the files written."""
    outputs = []
    with source.open_sources(rec) as items:
        for stem, reader in items:
            for res, cfg in zip(pipeline.run_bands(reader, cfgs), cfgs):
                ev, sm = writer.output_paths(rec, out_dir, cfg, stem)
                writer.write(res, ev, sm, strict=strict)
                outputs += [ev, sm]
    return outputs


def run(inputs: list[str | Path], params: dict, out_dir: str | Path) -> list[Path]:
    """params: configs (list of YAML paths, one per band) or config (one YAML path);
    neither: the default bands (config.DEFAULT_BANDS). strict_hfoapp (bool), processing
    (dict overriding the configs' processing section), workers (recordings analyzed in
    parallel, default 1)."""
    paths = params.get("configs") or ([params["config"]] if params.get("config") else [])
    cfgs = config.load_all(paths)
    for cfg in cfgs:
        cfg.processing.update(params.get("processing", {}))
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    strict = params.get("strict_hfoapp", False)
    recs = source.recordings(inputs)
    workers = min(int(params.get("workers", 1)), len(recs))
    if workers <= 1:
        return [p for rec in recs for p in detect_recording(rec, cfgs, out_dir, strict)]
    with ProcessPoolExecutor(workers) as ex:
        done = ex.map(detect_recording, recs, [cfgs] * len(recs), [out_dir] * len(recs), [strict] * len(recs))
        return [p for paths in done for p in paths]
