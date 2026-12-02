"""The metadata tables of one block: comments.tsv (+ .json, BIDS events columns),
channels.tsv, recording.json.

Comment table columns (BIDS events columns + datetime and source):
onset, duration, datetime, sample, channel, trial_type, source, value.
"""

from __future__ import annotations

import datetime as dt
import json
from pathlib import Path
from typing import Iterable

from ephys_file_readers.recording import Block, Recording

from .subject import subject_of

__version__ = "0.2.0"
UNIT = "mV"                      # physical unit of the tables (and of the EDF files)
TO_UNIT = {"V": 1e3}

EVENT_COLUMNS = ["onset", "duration", "datetime", "sample", "channel", "trial_type", "source", "value"]

# HED 8.4.0, Property/Data-property/Data-source-type/...
SOURCE_HED = {
    "manual": "Expert-annotation",
    "automatic": "Computed-feature",
    "device": "Instrument-measurement",
}

GENERATED_BY = {"Name": "ephys_metadata_extractor", "Version": __version__,
                "Description": "metadata of an original recording, per block, as tables"}


def _cell(v) -> str:
    if v is None or v == "":
        return "n/a"
    # one row per line, tab-separated: no tabs or line breaks inside a cell
    if isinstance(v, float):
        return f"{v:g}"
    return " ".join(str(v).split()) if isinstance(v, str) else str(v)


def write_tsv(path: Path, columns: list[str], rows: Iterable[dict]) -> None:
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write("\t".join(columns) + "\n")
        for r in rows:
            f.write("\t".join(_cell(r.get(c)) for c in columns) + "\n")


def write_json(path: Path, obj: dict) -> None:
    path.write_text(json.dumps(obj, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def _local_iso(start: dt.datetime, seconds: float) -> str:
    # local wall-clock time, as people read it; the offset is in recording.json
    return (start + dt.timedelta(seconds=seconds)).replace(tzinfo=None).isoformat(timespec="milliseconds")


def comment_rows(block: Block) -> list[dict]:
    rows = []
    for c in sorted(block.comments, key=lambda c: c.sample):
        onset = c.sample / block.srate
        rows.append(dict(onset=f"{onset:.6f}", duration="0", datetime=_local_iso(block.start, onset),
                         sample=c.sample, channel=c.channel, trial_type="comment", source="manual",
                         value=c.text))
    return rows


def events_sidecar(source_file: str) -> dict:
    return {
        "onset": {"Description": "Time of the comment from the start of the block (and of its EDF file)", "Units": "s"},
        "duration": {"Description": "Duration of the event (0 for a comment)", "Units": "s"},
        "datetime": {"LongName": "Local date and time",
                     "Description": "onset as local wall-clock time, ISO 8601 with milliseconds "
                                    "(time-zone offset in the *_recording.json file)"},
        "sample": {"Description": "Sample index from the start of the block (0-based)"},
        "channel": {"Description": "Channel the event belongs to; n/a = all channels"},
        "trial_type": {"Description": "Event category",
                       "Levels": {"comment": "comment written in the acquisition software"}},
        "source": {"Description": "Who or what produced the event",
                   "Levels": {"manual": "added by a person",
                              "automatic": "computed by a program",
                              "device": "produced by the recording hardware"},
                   "HED": SOURCE_HED},
        "value": {"Description": "Text of the comment, as written"},
        "GeneratedBy": [GENERATED_BY],
        "SourceFile": source_file,
    }


CHANNEL_COLUMNS = ["name", "type", "units", "sampling_frequency", "low_cutoff", "high_cutoff", "status"]


def channel_columns(block: Block) -> list[str]:
    """BIDS channels.tsv columns; `reference` only when the file states the references."""
    return CHANNEL_COLUMNS + (["reference"] if any(c.reference for c in block.channels) else [])


def channel_rows(block: Block) -> list[dict]:
    # type (SEEG / ECOG / EEG) is not in the vendor file: left n/a, to fill in by hand
    return [dict(name=c.label, type=None, units=UNIT, sampling_frequency=f"{block.srate:g}",
                 low_cutoff=c.highpass_hz, high_cutoff=c.lowpass_hz, status="good", reference=c.reference)
            for c in block.channels]


def recording_json(rec: Recording, block: Block) -> dict:
    subject = subject_of(rec, block)
    out = {
        "SourceFile": rec.path.name,
        "SourceFormat": rec.format,
        "Subject": subject.id,
        "SubjectSource": subject.source,
        **({"Group": block.group} if block.group else {}),
        "Block": block.index,
        "BlocksInSource": sum(b.group == block.group for b in rec.blocks),
        "RecordingStart": block.start.isoformat(timespec="microseconds"),
        "SamplingFrequency": block.srate,
        "Samples": block.n_samples,
        "DurationSeconds": block.n_samples / block.srate,
        "Channels": [{"Label": c.label, "Unit": UNIT, "LSB": c.lsb * TO_UNIT[c.unit],
                      **({"Source": c.source} if c.source else {})} for c in block.channels],
        "GeneratedBy": [GENERATED_BY],
    }
    if block.source:
        out["Source"] = block.source
    return out
