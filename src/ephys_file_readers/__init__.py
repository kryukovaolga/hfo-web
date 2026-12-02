"""Read electrophysiology recordings in their original (vendor) formats into one common model.

    from ephys_file_readers import open_recording
    with open_recording("session/") as rec:          # .adicht, Neuralynx folder / .zip / .ncs
        for block in rec.blocks:                     # one per LabChart block, Neuralynx subject and pause
            counts = block.read(0, 0, 4000)          # integer counts of channel 0; x channel.lsb = volts

Formats: LabChart `.adicht` (through the open-source reader adichtion), Neuralynx `.ncs`
(+ Persyst `.lay` comments), EDF / EDF+ (signal channels at the main rate). The model (recording.py) holds what the file states: samples
as stored, scale, exact start time, sampling rate, channels (filters, reference),
comments. Nothing is derived or written here.
"""

from __future__ import annotations

import importlib
from pathlib import Path

from .recording import Block, Channel, Comment, Recording

__version__ = "0.2.0"

# extension -> "module:function" returning a Recording; imported only when needed, so a
# reader's optional dependency (adichtion) is only required for its own format
READERS = {
    ".adicht": "ephys_file_readers.adicht:open_adicht",
    ".edf": "ephys_file_readers.edf:open_edf",
    ".ncs": "ephys_file_readers.neuralynx:open_neuralynx",   # a session folder, or one of its files
    ".zip": "ephys_file_readers.neuralynx:open_neuralynx",   # a zipped Neuralynx session folder
    "/": "ephys_file_readers.neuralynx:open_neuralynx",      # a folder
}
ACCEPTS = tuple(k for k in READERS if k != "/")


def open_recording(path: str | Path, fmt: str = "auto") -> Recording:
    path = Path(path)
    key = ("/" if path.is_dir() else path.suffix.lower()) if fmt == "auto" else f".{fmt.lstrip('.').lower()}"
    if key not in READERS:
        raise ValueError(f"{path.name}: unsupported format {key!r} (supported: {', '.join(READERS)})")
    module, func = READERS[key].split(":")
    return getattr(importlib.import_module(module), func)(path)


__all__ = ["open_recording", "READERS", "ACCEPTS", "Recording", "Block", "Channel", "Comment"]
