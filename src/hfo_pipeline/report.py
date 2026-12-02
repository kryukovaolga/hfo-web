"""The logs (JSON lines) and the report.

- <name>_log.jsonl (per recording) and <input>_<date>_<time>_log.jsonl (per run, at the top of
  the output folder: the input folder's name and when the run started): one JSON object per
  line, appended as things happen; read back here.
- <input>_<date>_<time>_report.tsv (at the top): one row per recording, block, subject and channel — status,
  problem, start, length, the channel's montage (sampling rate, reference, hardware filters,
  where the file states them), the number of comments, events and events per hour for each
  band; one row per recording that failed and per file not analyzed, with the reason. Built
  from the logs only: at the end of every run, and by `hfo-pipeline report OUTPUT_ROOT` (a new
  report, with the time it was made, from the last run's log and every recording's log).

Tables are tab-separated (comments contain commas; Excel with any language settings splits
tabs), with a decimal point.
"""

from __future__ import annotations

import datetime as dt
import json
from pathlib import Path

LOG_SUFFIX = "_log.jsonl"           # per recording <name>_log.jsonl, per run <prefix>_log.jsonl
REPORT_SUFFIX = "_report.tsv"       # <prefix>_report.tsv
COMMENTS_SUFFIX = "_rec_comments.tsv"


def stamp(when: dt.datetime | None = None) -> str:
    return (when or dt.datetime.now()).strftime("%Y-%m-%d_%H%M%S")


def run_prefix(input_name: str, when: dt.datetime | None = None) -> str:
    """<input folder name>_<date>_<time>: the name of a run's log and report."""
    return f"{input_name}_{stamp(when)}"

STATUS = {"processed": "done", "skipped": "done in an earlier run", "failed": "failed",
          "ignored": "not analyzed", "to process": "to process (dry run)", "unreadable": "unreadable",
          "not run": "not run"}


# ---- small helpers ---------------------------------------------------------------------------

def read_lines(path: Path) -> list[dict]:
    """The JSON objects of a .jsonl file (a line cut by an interruption is skipped)."""
    out = []
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                try:
                    out.append(json.loads(line))
                except ValueError:
                    continue
    except OSError:
        pass
    return out


def write_tsv(path: Path, columns: list[str], rows: list[dict]) -> None:
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write("\t".join(columns) + "\n")
        for r in rows:
            f.write("\t".join(_cell(r.get(c)) for c in columns) + "\n")


def read_tsv(path: Path) -> list[dict]:
    lines = path.read_text(encoding="utf-8").splitlines()
    head = lines[0].split("\t") if lines else []
    return [dict(zip(head, line.split("\t"))) for line in lines[1:] if line]


def _cell(v) -> str:
    return "" if v is None or v == "n/a" else " ".join(str(v).split())


def _start(iso: str) -> str:
    try:
        return dt.datetime.fromisoformat(iso).strftime("%Y-%m-%d %H:%M:%S")
    except (TypeError, ValueError):
        return iso or ""


# ---- reading the logs --------------------------------------------------------------------------

def read_recording_log(path: Path) -> dict | None:
    """A recording's log as source / blocks / run (the last line of each kind wins)."""
    lines = read_lines(path)
    if not lines or lines[0].get("type") != "start":
        return None
    s = lines[0]
    log = {"source": {"path": s.get("source"), "kind": s.get("kind"), "fingerprint": s.get("fingerprint")},
           "output": s.get("output"), "blocks": [],
           "run": {"status": "running", "current_step": None, "started": s.get("time"), "finished": None,
                   "seconds": None, "settings_fingerprint": s.get("settings_fingerprint"),
                   "steps_enabled": s.get("steps", []), "steps": [], "outputs": [], "warnings": [],
                   "error": None, "traceback": None}}
    blocks: dict[str, dict] = {}
    run = log["run"]
    for x in lines[1:]:
        kind = x.get("type")
        if kind == "block":
            b = {k: v for k, v in x.items() if k not in ("type", "time")}
            blocks.setdefault(b["name"], {}).update(b)
        elif kind == "hfo":
            v = {k: x[k] for k in x if k not in ("type", "time", "block", "band")}
            blocks.setdefault(x["block"], {"name": x["block"]}).setdefault("hfo", {})[x["band"]] = v
        elif kind == "step":
            if x.get("status") == "started":
                run["steps"].append({"step": x["step"], "status": "running", "started": x.get("time"), "seconds": None})
                run["current_step"] = x["step"]
            else:
                for e in reversed(run["steps"]):
                    if e["step"] == x["step"]:
                        e.update(status=x["status"], seconds=x.get("seconds"))
                        break
                run["outputs"] += x.get("files", [])
                run["current_step"] = None if x["status"] == "done" else x["step"]
        elif kind == "warning":
            run["warnings"].append(x.get("message"))
        elif kind == "end":
            run.update(status=x.get("status"), finished=x.get("time"), seconds=x.get("seconds"),
                       error=x.get("error"), traceback=x.get("traceback"))
    log["blocks"] = list(blocks.values())
    return log


def recording_logs(out_root: Path):
    """(recording folder, log) of every recording under out_root."""
    for path in sorted(out_root.rglob(f"*{LOG_SUFFIX}")):
        folder = path.parent
        if folder == out_root or path.name != f"{folder.name}{LOG_SUFFIX}":
            continue
        log = read_recording_log(path)
        if log:
            yield folder, log


def run_logs(out_root: Path) -> list[Path]:
    """The runs' logs at the top of out_root, oldest first."""
    return sorted((p for p in out_root.glob(f"*{LOG_SUFFIX}") if p.is_file()), key=lambda p: p.stat().st_mtime)


def last_run_items(out_root: Path) -> list[dict]:
    """The items (every file found, with its status) of the last run."""
    logs = run_logs(out_root)
    return [x for x in read_lines(logs[-1]) if x.get("type") == "item"] if logs else []


def last_input_name(out_root: Path) -> str:
    """The input folder's name of the last run (for the name of a new report)."""
    for log in reversed(run_logs(out_root)):
        for x in read_lines(log):
            if x.get("type") == "run_start" and x.get("input_name"):
                return x["input_name"]
    return out_root.name


# ---- the report ----------------------------------------------------------------------------------

def report_columns(bands: list[str]) -> list[str]:
    return (["Recording", "Subject", "Block", "Channel", "Status", "Problem", "Start", "Duration (h)",
             "Sampling rate (Hz)", "Reference", "Low cutoff (Hz)", "High cutoff (Hz)", "Comments"]
            + [f"{b} {k}" for b in bands for k in ("events", "per hour")])


def write_report(out_root: str | Path, prefix: str | None = None) -> Path:
    """<prefix>_report.tsv in out_root, from the logs (prefix: the run's, or the last run's
    input folder name and now); returns its path."""
    out_root = Path(out_root)
    prefix = prefix or run_prefix(last_input_name(out_root))
    items = last_run_items(out_root)
    by_output = {i["output"]: i for i in items if i.get("output")}
    rows, bands, reported = [], [], set()
    for folder, log in recording_logs(out_root):
        rel = folder.relative_to(out_root).as_posix()
        reported.add(rel)
        item = by_output.get(rel, {})
        run = log["run"]
        raw = item.get("status") or run["status"]
        status = STATUS.get(raw, raw)
        recording = item.get("path") or rel
        warnings = run["warnings"]
        problem = run["error"] or "; ".join(warnings[:3]) + (" …" if len(warnings) > 3 else "")
        if not log["blocks"]:
            rows.append({"Recording": recording, "Status": status, "Problem": problem})
            continue
        per_subject: dict[str, int] = {}
        for b in log["blocks"]:
            subject = b.get("subject", "")
            per_subject[subject] = per_subject.get(subject, 0) + 1
            hours = (b.get("duration_s") or 0) / 3600
            common = {"Recording": recording, "Subject": subject, "Block": per_subject[subject], "Status": status,
                      "Problem": problem, "Start": _start(b.get("start", "")), "Duration (h)": f"{hours:.2f}",
                      "Sampling rate (Hz)": f"{b['sampling_frequency']:g}" if b.get("sampling_frequency") else "",
                      "Comments": b.get("n_comments")}
            hfo = b.get("hfo") or {}
            for band in hfo:
                if band not in bands:
                    bands.append(band)
            for ch in b.get("channels", []):
                row = {**common, "Channel": ch["name"], "Reference": ch.get("reference"),
                       "Low cutoff (Hz)": ch.get("low_cutoff"), "High cutoff (Hz)": ch.get("high_cutoff")}
                for band, v in hfo.items():
                    n = (v.get("per_channel") or {}).get(ch["name"])
                    if n is not None:
                        row[f"{band} events"] = n
                        row[f"{band} per hour"] = f"{n / hours:.2f}" if hours > 0 else ""
                rows.append(row)
    for i in items:                                     # files with no log: not analyzed, unreadable, …
        if i.get("output") in reported:
            continue
        rows.append({"Recording": i.get("path"), "Subject": i.get("subjects"),
                     "Status": STATUS.get(i.get("status"), i.get("status")), "Problem": i.get("reason"),
                     "Duration (h)": f"{i['duration_s'] / 3600:.2f}" if i.get("duration_s") else ""})
    path = out_root / f"{prefix}{REPORT_SUFFIX}"
    write_tsv(path, report_columns(bands), rows)
    return path
