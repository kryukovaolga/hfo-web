"""A whole run: find the recordings under INPUT_ROOT, process each one (never stopping on
an error), and write at the top of OUTPUT_ROOT:

- <input>_<date>_<time>_log.jsonl  one per run (the input folder's name, when it started): one
      JSON object per line — run_start (input, output, settings, software versions), progress
      of each recording's steps, result (status, time, warnings, error with traceback), item
      (every file found, recording or not, with its status and why), run_end (counts);
- <input>_<date>_<time>_report.tsv  one row per recording, block, subject and channel
      (report.py), from the logs of every recording in the output folder.
"""

from __future__ import annotations

import datetime as dt
import importlib.metadata
import platform
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path
from typing import Callable

from .discover import Item, discover
from .process import already_done, append_line, describe, log_path, output_folder, process
from .report import LOG_SUFFIX, read_recording_log, run_prefix, write_report
from .settings import Settings

PACKAGES = ["hifo", "adichtion", "numpy", "scipy", "PyYAML"]
SECONDS_PER_CHANNEL_HOUR_AND_BAND = 2.2     # one process, Apple M1 (docs: benchmark)


def versions() -> dict:
    out = {"python": platform.python_version()}
    for name in PACKAGES:
        try:
            out[name] = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            pass
    return out


def _now() -> str:
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")


def run(in_root: str | Path, out_root: str | Path, settings: Settings, *, dry_run: bool = False,
        force: bool = False, workers: int | None = None, say: Callable[[str], None] = print) -> dict:
    in_root, out_root = Path(in_root).resolve(), Path(out_root).resolve()
    if out_root == in_root:
        raise ValueError("the output folder must be different from the input folder")
    if in_root in out_root.parents:
        say("note: the output folder is inside the input folder; it is not searched")
    out_root.mkdir(parents=True, exist_ok=True)
    workers = workers or int(settings.run["workers"])
    resume = settings.run["resume"] and not force
    t0 = time.perf_counter()
    prefix = run_prefix(in_root.name)
    run_log = out_root / f"{prefix}{LOG_SUFFIX}"

    def log(line_type: str, /, **fields) -> None:
        append_line(run_log, {"type": line_type, "time": _now(), **fields})

    items = discover(in_root, exclude=out_root, include_edf=bool(settings.values["inputs"]["edf"]))
    recordings = [i for i in items if i.is_recording]
    rows: dict[Path, dict] = {i.path: {"status": "ignored", "reason": i.reason} for i in items if not i.is_recording}
    log("run_start", input=str(in_root), input_name=in_root.name, output=str(out_root), dry_run=dry_run, workers=workers, resume=resume,
        settings={"source": settings.source, "fingerprint": settings.fingerprint(), "values": settings.values},
        versions=versions(), recordings=len(recordings), others=len(items) - len(recordings))
    say(f"{len(recordings)} recording(s) found, {len(items) - len(recordings)} other item(s) ignored")

    todo: list[Item] = []
    for i in recordings:
        folder = output_folder(i, in_root, out_root)
        if resume and already_done(i, folder, settings):
            rows[i.path] = row(read_recording_log(log_path(folder)), "skipped",
                               "already processed with the same settings and files")
        else:
            todo.append(i)

    try:
        if dry_run:
            _dry_run(todo, rows, settings, say, log)
        else:
            _process_all(todo, in_root, out_root, settings, workers, rows, say, log, run_log)
    finally:
        counts = write_items(items, rows, in_root, out_root, log)
        report = write_report(out_root, prefix)
        log("run_end", seconds=round(time.perf_counter() - t0, 1), counts=counts, report=report.name)
    say(f"{counts} — {report}")
    return {"counts": counts, "log": run_log, "report": report}


def report_all(out_root: str | Path, say: Callable[[str], None] = print) -> Path:
    """`hfo-pipeline report`: a new report from the logs, without detecting again."""
    path = write_report(Path(out_root).resolve())
    say(str(path))
    return path


def row(log: dict, status: str | None = None, reason: str | None = None) -> dict:
    """The item of a processed recording, from its log."""
    blocks, run = log.get("blocks", []), log.get("run", {})
    return {"status": status or run.get("status"), "reason": reason or run.get("error") or "",
            "subjects": ", ".join(dict.fromkeys(b["subject"] for b in blocks if "subject" in b)),
            "blocks": len(blocks) or None, "duration_s": _length(blocks) if blocks else None,
            "seconds": run.get("seconds"), "output": log.get("output", "")}


def _length(blocks: list[dict]) -> float:
    """Length of the recording: its blocks one after the other, for the longest subject
    (subjects recorded together are not added up)."""
    per_subject: dict[str, float] = {}
    for b in blocks:
        if "subject" in b:
            per_subject[b["subject"]] = per_subject.get(b["subject"], 0.0) + b["duration_s"]
    return round(max(per_subject.values()), 3) if per_subject else 0.0


def _process_all(todo, in_root, out_root, settings, workers, rows, say, log, run_log) -> None:
    def record(i: Item, n: int, result: dict) -> None:
        rows[i.path] = row(result)
        r = result["run"]
        say(f"[{n}/{len(todo)}] {r['status']}: {i.path.relative_to(in_root)} ({r.get('seconds', '?')} s)")
        log("result", recording=i.path.relative_to(in_root).as_posix(), n=n, of=len(todo), status=r["status"],
            seconds=r.get("seconds"), warnings=r.get("warnings", []), error=r.get("error"), traceback=r.get("traceback"))

    if workers <= 1:
        for n, i in enumerate(todo, 1):
            record(i, n, process(i, in_root, out_root, settings, run_log))
        return
    with ProcessPoolExecutor(workers) as ex:
        futures = {ex.submit(process, i, in_root, out_root, settings, run_log): i for i in todo}
        for n, f in enumerate(as_completed(futures), 1):
            i = futures[f]
            try:
                result = f.result()
            except Exception as e:                       # the worker process itself died
                result = {"source": {"path": str(i.path)}, "blocks": [],
                          "run": {"status": "failed", "error": f"{type(e).__name__}: {e}"}}
            record(i, n, result)


def _dry_run(todo, rows, settings, say, log) -> None:
    bands = len(settings.detect["bands"]) or 2
    total = 0.0
    for i in todo:
        try:
            blocks = describe(i)
            hours = sum(b["duration_s"] / 3600 * len(b["channels"]) for b in blocks)    # channel-hours
            total += hours * bands * SECONDS_PER_CHANNEL_HOUR_AND_BAND
            rows[i.path] = row({"blocks": blocks, "run": {"status": "to process"}})
        except Exception as e:
            rows[i.path] = {"status": "unreadable", "reason": f"{type(e).__name__}: {e}"}
    say(f"dry run: {len(todo)} recording(s) to process, detection ≈ {total / 3600:.1f} h with one "
        f"process (rough estimate, {SECONDS_PER_CHANNEL_HOUR_AND_BAND} s per channel-hour and band)")
    log("estimate", recordings=len(todo), hours_one_process=round(total / 3600, 2))


def write_items(items, rows, in_root: Path, out_root: Path, log) -> dict:
    """One `item` line per file found (its status and why); returns the counts per status."""
    counts: dict[str, int] = {}
    for i in items:
        r = rows.get(i.path, {"status": "not run", "reason": "the run stopped before it"})
        counts[r["status"]] = counts.get(r["status"], 0) + 1
        out = r.get("output")
        log("item", **{"path": i.path.relative_to(in_root).as_posix(), "kind": i.kind or None, **r,
                       "output": Path(out).relative_to(out_root).as_posix() if out else None})
    return counts
