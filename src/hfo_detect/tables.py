"""HFO events as plain tables (tab-separated, one header row), all bands of a recording in one file:

- <stem>_hfo.tsv          one event per row, sorted by onset (BIDS events columns first);
- <stem>_hfo.json         what each column means, the detector and the parameters of each band;
- <stem>_hfo_summary.tsv  per channel and band: number of events, total duration, rate per hour
                          (every analyzed channel, also with no events).

HFOApp's own text format is written by writer.py (optional in the pipeline).
"""

from __future__ import annotations

import datetime as dt
import json
import math
from pathlib import Path

from . import __version__
from .config import as_dict
from .pipeline import RunResult

COLUMNS = ["onset", "duration", "datetime", "channel", "band", "band_low_hz", "band_high_hz",
           "peak_zscore", "mean_frequency_hz", "n_cycles", "start_sample", "end_sample"]
SUMMARY_COLUMNS = ["channel", "band", "band_low_hz", "band_high_hz", "n_events", "total_duration_s",
                   "rate_per_hour"]

COLUMN_INFO = {
    "onset": {"Description": "Start of the event from the start of the recording block", "Units": "s"},
    "duration": {"Description": "(end_sample - start_sample) / sampling frequency, as HFOApp's summary",
                 "Units": "s"},
    "datetime": {"Description": "onset as local wall-clock time, ISO 8601 with milliseconds"},
    "channel": {"Description": "Channel label"},
    "band": {"Description": "Name of the frequency band (detection run) that found the event"},
    "band_low_hz": {"Description": "Low edge of the band-pass filter", "Units": "Hz"},
    "band_high_hz": {"Description": "High edge of the band-pass filter", "Units": "Hz"},
    "peak_zscore": {"Description": "Maximum z-score of the envelope inside the event (HFOApp PeakZscore)"},
    "mean_frequency_hz": {"Description": "Mean frequency from the peaks of the filtered signal "
                                         "(HFOApp AverageFreq)", "Units": "Hz"},
    "n_cycles": {"Description": "Number of cycles (HFOApp NoCycles)"},
    "start_sample": {"Description": "First sample of the event, 0-based, from the start of the block"},
    "end_sample": {"Description": "Last sample of the event, 0-based, inclusive"},
}


def _num(x: float, spec: str) -> str:
    return "n/a" if x is None or math.isnan(x) or math.isinf(x) else format(x, spec)


def _band(res: RunResult) -> str:
    return res.config.name or res.config.event_type


def _local(t: dt.datetime) -> str:
    return t.replace(tzinfo=None).isoformat(timespec="milliseconds")


def paths(stem: Path) -> tuple[Path, Path, Path]:
    """(events .tsv, .json, summary .tsv) for an output stem (folder / name, no suffix)."""
    return (stem.with_name(stem.name + "_hfo.tsv"), stem.with_name(stem.name + "_hfo.json"),
            stem.with_name(stem.name + "_hfo_summary.tsv"))


def write(results: list[RunResult], stem: Path) -> list[Path]:
    """All bands (one RunResult each, same recording block) -> the three files."""
    events_path, json_path, summary_path = paths(stem)
    h = results[0].header
    srate = h.srate
    rows, summary = [], []
    for res in results:
        band, (lo, hi) = _band(res), res.config.bpfreq
        for k, ch in enumerate(res.channels):
            ev = ch.events
            durations = []
            for i in range(len(ev)):
                s, e = (int(x) - 1 for x in ev.location[i])          # 1-based -> 0-based
                onset, duration = s / srate, (e - s) / srate
                durations.append(duration)
                rows.append(((onset, k, band), [
                    f"{onset:.6f}", f"{duration:.6f}", _local(h.start + dt.timedelta(seconds=onset)),
                    ch.label, band, f"{lo:g}", f"{hi:g}", _num(ev.peak_zscore[i], ".4f"),
                    _num(ev.avg_freq[i], ".2f"), _num(ev.no_cycles[i], ".2f"), str(s), str(e)]))
            hours = h.n_samples / srate / 3600
            summary.append([ch.label, band, f"{lo:g}", f"{hi:g}", str(len(ev)), f"{sum(durations):.3f}",
                            f"{len(ev) / hours:.2f}" if hours > 0 else "n/a"])
    rows.sort(key=lambda r: r[0])
    _write_tsv(events_path, COLUMNS, [r[1] for r in rows])
    _write_tsv(summary_path, SUMMARY_COLUMNS, summary)
    note = getattr(h, "note", "")
    meta = {
        **COLUMN_INFO,
        "Recording": {"File": Path(h.path).name + (f" ({note})" if note else ""),
                      "Start": h.start.isoformat(timespec="microseconds"),
                      "SamplingFrequency": srate, "Samples": h.n_samples,
                      "DurationSeconds": h.n_samples / srate},
        "Bands": [{"Name": _band(r), "Parameters": as_dict(r.config)} for r in results],
        "GeneratedBy": [{"Name": "hfo_detect", "Version": __version__,
                         "Description": "HFOApp Hilbert detector, Python re-implementation"}],
    }
    json_path.write_text(json.dumps(meta, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return [events_path, json_path, summary_path]


def _write_tsv(path: Path, columns: list[str], rows: list[list[str]]) -> None:
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write("\t".join(columns) + "\n")
        for r in rows:
            f.write("\t".join(r) + "\n")
