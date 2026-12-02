"""One recording through the enabled steps, into its own output folder (as few files as possible).

Output folder: OUTPUT_ROOT / <path of the recording relative to INPUT_ROOT, without extension>.
Per block (and subject) <stem>:
- <stem>_<band>_<lo>-<hi>Hz_events.txt and _summary.txt, one pair per band: HFOApp's files,
  the only copy of the events (EDF Viewer and HFOApp read them);
- <stem>_rec_comments.tsv: the comments written in the original (channel ALL: not attached
  to one channel);
- <stem>.edf: an EDF copy (optional, off).
And <name>_log.jsonl: one JSON object per line, appended as things happen (never rewritten:
an interrupted run keeps everything up to its last line) —
  start    source path, kind, fingerprint, settings fingerprint, steps;
  block    per block and subject: subject (and how it was found), start, length, sampling
           rate, channels (units, scale, hardware filters, reference), comments (number);
  step     each step started / done (with its time and files) / failed;
  hfo      per block and band: edges, HFOApp's files, events, events per channel;
  warning  messages of the readers and the detector;
  end      status, time, error and traceback.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import logging
import shutil
import time
import traceback
from pathlib import Path

from .discover import Item
from .report import COMMENTS_SUFFIX, LOG_SUFFIX, read_recording_log, write_tsv
from .settings import Settings

STEPS = ("metadata", "edf", "detect")
LOGGERS = ("ephys_file_readers", "ephys_metadata_extractor", "ephys_edf_writer", "hfo_detect")
COMMENT_COLUMNS = ["onset", "datetime", "sample", "channel", "text"]
ALL_CHANNELS = "ALL"            # a comment attached to no channel in particular


def output_folder(item: Item, in_root: Path, out_root: Path) -> Path:
    rel = item.path.resolve().relative_to(in_root.resolve())
    if rel == Path("."):                                # the input root is itself a session
        return out_root / in_root.resolve().name
    return out_root / rel.parent / (rel.stem if item.path.is_file() else rel.name)


def log_path(folder: Path) -> Path:
    return folder / f"{folder.name}{LOG_SUFFIX}"


def source_fingerprint(item: Item) -> str:
    """Size and modification time of the file, or of the session's .ncs / .lay files."""
    files = [item.path] if item.path.is_file() else sorted(
        p for p in item.path.iterdir() if p.is_file() and p.suffix.lower() in (".ncs", ".lay"))
    text = json.dumps([[p.name, p.stat().st_size, p.stat().st_mtime_ns] for p in files])
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def already_done(item: Item, folder: Path, settings: Settings) -> bool:
    log = read_recording_log(log_path(folder)) if log_path(folder).exists() else None
    return bool(log) and (log["run"]["status"] == "processed"
                          and log["run"]["settings_fingerprint"] == settings.fingerprint()
                          and log["source"]["fingerprint"] == source_fingerprint(item))


def _now() -> str:
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")


def append_line(path: Path, obj: dict) -> None:
    """One JSON object as one line (small appends: safe from parallel processes)."""
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(obj, ensure_ascii=False) + "\n")


class _Collect(logging.Handler):
    """Warnings of the readers, extractors and the detector, into the recording's log."""

    def __init__(self, write):
        super().__init__(logging.WARNING)
        self.write = write

    def emit(self, record):
        self.write("warning", message=f"{record.levelname}: {record.getMessage()}")


class RecordingLog:
    """The recording's log: lines appended to <name>_log.jsonl, and the same facts in `data`
    (source / blocks / run, as report.read_recording_log rebuilds them) for the caller."""

    def __init__(self, item: Item, folder: Path, settings: Settings, run_log: Path | None = None,
                 label: str = "", notify=None):
        self.folder, self.run_log, self.label = folder, run_log, label or item.path.name
        self.notify = notify            # notify(label, text): progress for a user interface
        self.t0 = time.perf_counter()
        self.collect = _Collect(self.write)
        self.data = {
            "source": {"path": str(item.path), "kind": item.kind, "fingerprint": source_fingerprint(item)},
            "output": str(folder), "blocks": [],
            "run": {"status": "running", "current_step": None, "started": _now(), "finished": None, "seconds": None,
                    "settings_fingerprint": settings.fingerprint(),
                    "steps_enabled": [s for s in STEPS if settings.step(s)],
                    "steps": [], "outputs": [], "warnings": [], "error": None, "traceback": None},
        }
        self.write("start", source=self.data["source"]["path"], kind=item.kind,
                   fingerprint=self.data["source"]["fingerprint"], output=str(folder),
                   settings_fingerprint=self.run["settings_fingerprint"], steps=self.run["steps_enabled"])

    @property
    def run(self) -> dict:
        return self.data["run"]

    def write(self, line_type: str, /, **fields) -> None:
        if line_type == "warning":
            self.run["warnings"].append(fields["message"])
        append_line(log_path(self.folder), {"type": line_type, "time": _now(), **fields})

    def line(self, text: str) -> None:
        """Progress, also in the run's log (_log.jsonl) and for a user interface."""
        if self.run_log:
            append_line(self.run_log, {"type": "progress", "time": _now(), "recording": self.label, "text": text})
        if self.notify:
            self.notify(self.label, text)

    def blocks(self) -> None:
        for b in self.data["blocks"]:
            self.write("block", **{k: v for k, v in b.items() if k != "hfo"})

    def start(self, step: str) -> dict:
        entry = {"step": step, "status": "running", "started": _now(), "seconds": None}
        self.run["steps"].append(entry)
        self.run["current_step"] = step
        self.write("step", step=step, status="started")
        self.line(f"{step} started")
        return entry

    def done(self, entry: dict, t: float, outputs: list[Path]) -> None:
        entry.update(status="done", seconds=round(time.perf_counter() - t, 1))
        files = [str(p.relative_to(self.folder)) for p in outputs]
        self.run["outputs"] += files
        self.run["current_step"] = None
        self.write("step", step=entry["step"], status="done", seconds=entry["seconds"], files=files)
        self.line(f"{entry['step']} done ({entry['seconds']} s)")


def process(item: Item, in_root: Path, out_root: Path, settings: Settings, run_log: Path | None = None,
            notify=None) -> dict:
    """Run the enabled steps on one recording; returns its log (source / blocks / run)."""
    folder = output_folder(item, in_root, out_root)
    if folder.exists():                                 # outputs of an earlier run of this recording
        shutil.rmtree(folder)
    folder.mkdir(parents=True)
    log = RecordingLog(item, folder, settings, run_log, str(item.path.resolve().relative_to(in_root.resolve())),
                       notify)
    loggers = [logging.getLogger(n) for n in LOGGERS]
    for lg in loggers:
        lg.addHandler(log.collect)
    try:
        _step(log, "describe", lambda: _describe(item, log, settings))
        if settings.step("metadata"):
            _step(log, "metadata", lambda: _metadata(item, folder, log))
        if settings.step("edf") and item.kind != "edf":         # an EDF input needs no EDF copy
            _step(log, "edf", lambda: _edf(item, folder))
        if settings.step("detect"):
            _step(log, "detect", lambda: _detect(item, folder, settings, log))
        log.run["status"] = "processed"
    except Exception as e:                              # recorded, never raised: the run goes on
        log.run["status"] = "failed"
        log.run["error"] = f"{log.run['current_step']}: {type(e).__name__}: {e}"
        log.run["traceback"] = traceback.format_exc()
        if log.run["steps"] and log.run["steps"][-1]["status"] == "running":
            log.run["steps"][-1]["status"] = "failed"
            log.write("step", step=log.run["steps"][-1]["step"], status="failed")
        log.line(f"FAILED in {log.run['current_step']}: {type(e).__name__}: {e}")
    finally:
        for lg in loggers:
            lg.removeHandler(log.collect)
        log.run["finished"] = _now()
        log.run["seconds"] = round(time.perf_counter() - log.t0, 1)
        log.write("end", status=log.run["status"], seconds=log.run["seconds"], error=log.run["error"],
                  traceback=log.run["traceback"])
    return log.data


def _step(log: RecordingLog, name: str, run) -> None:
    entry, t = log.start(name), time.perf_counter()
    outputs = run() or []
    log.done(entry, t, outputs)


def describe(item: Item) -> list[dict]:
    """Blocks (subjects) of the recording: name, subject, length, channels (names)."""
    from ephys_file_readers import open_recording
    from ephys_metadata_extractor import subject_of
    with open_recording(item.path) as rec:
        out = []
        for b in rec.blocks:
            s = subject_of(rec, b)
            out.append({"name": rec.stem(b), "subject": s.id, "subject_source": s.source,
                        "start": b.start.isoformat(timespec="seconds"),
                        "duration_s": round(b.n_samples / b.srate, 3), "sampling_frequency": b.srate,
                        "channels": [c.label for c in b.channels], "n_comments": len(b.comments)})
        return out


def _describe(item: Item, log: RecordingLog, settings: Settings) -> list[Path]:
    log.data["blocks"] = [{**b, "channels": [{"name": c} for c in b["channels"]]} for b in describe(item)]
    if not settings.step("metadata"):
        log.blocks()
    return []


def _metadata(item: Item, folder: Path, log: RecordingLog) -> list[Path]:
    """<stem>_rec_comments.tsv per block; into the log: the exact start, samples, the
    channels' units, scale, hardware filters and reference."""
    from ephys_file_readers import open_recording
    from ephys_metadata_extractor import tables as mt
    out = []
    with open_recording(item.path) as rec:
        for block, b in zip(rec.blocks, log.data["blocks"]):
            meta = mt.recording_json(rec, block)
            b.update(start=meta["RecordingStart"], samples=meta["Samples"])
            if meta.get("Source"):
                b["source"] = meta["Source"]
            scale = {c["Label"]: c for c in meta["Channels"]}
            b["channels"] = [{"name": r["name"], "units": r["units"], "scale": scale[r["name"]]["LSB"],
                              "low_cutoff": r["low_cutoff"], "high_cutoff": r["high_cutoff"],
                              "reference": r["reference"]} for r in mt.channel_rows(block)]
            rows = [{"onset": r["onset"], "datetime": r["datetime"], "sample": r["sample"],
                     "channel": r["channel"] or ALL_CHANNELS, "text": r["value"]} for r in mt.comment_rows(block)]
            path = folder / f"{b['name']}{COMMENTS_SUFFIX}"
            write_tsv(path, COMMENT_COLUMNS, rows)
            out.append(path)
    log.blocks()
    return out


def _edf(item: Item, folder: Path) -> list[Path]:
    from ephys_edf_writer import write_edf
    return [o.edf for o in write_edf(item.path, folder)]


def _detect(item: Item, folder: Path, settings: Settings, log: RecordingLog) -> list[Path]:
    """HFOApp's text files, one pair per band: the events are kept there only; the log gets
    the events per band and per channel (every analyzed channel, also with none)."""
    from hfo_detect import pipeline, source, writer
    cfgs = settings.bands()
    out = []
    with source.open_sources(item.path) as parts:
        for (stem, reader), block in zip(parts, log.data["blocks"]):
            log.line(f"detect {stem} started")
            results = pipeline.run_bands(reader, cfgs)
            block["hfo"] = {}
            for res, cfg in zip(results, cfgs):
                ev, sm = writer.output_paths(item.path, folder, cfg, stem)
                writer.write(res, ev, sm)
                out += [ev, sm]
                band = cfg.name or cfg.event_type
                block["hfo"][band] = {"low_hz": cfg.bpfreq[0], "high_hz": cfg.bpfreq[1], "events_file": ev.name,
                                      "summary_file": sm.name, "events": sum(len(c.events) for c in res.channels),
                                      "per_channel": {c.label: len(c.events) for c in res.channels}}
                log.write("hfo", block=stem, band=band, **block["hfo"][band])
            log.line(f"detect {stem} done: { {k: v['events'] for k, v in block['hfo'].items()} }")
    return out
