"""Where the detector reads a recording from.

- an EDF file (EdfReader), as HFOApp does;
- the blocks of an original LabChart / Neuralynx recording, read directly through
  ephys_file_readers, without writing an EDF (BlockSource).

Both give the same interface to pipeline.run: a `header` (labels, srate, n_samples,
start, path, n_channels) and read_channel / read_range returning float64 physical values
in mV. A block read directly gives the stored counts x the exact scale of the file; an
EDF gives counts x the scale written in its header, which is the same except when the
8-character header field had to round it (a channel reaching -32768; relative error
~1e-7, reported by the conversion). The detector works on z-scores, so a common factor
on a channel does not change what it finds.
"""

from __future__ import annotations

import datetime as dt
import os
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator

import numpy as np

from .edf import EdfReader

EDF_SUFFIXES = (".edf",)
VENDOR_SUFFIXES = (".adicht", ".ncs", ".zip")     # and Neuralynx session folders
ACCEPTS = EDF_SUFFIXES + VENDOR_SUFFIXES
TO_MV = {"V": 1e3}
CACHE_RAM_BYTES = 256 * 2**20       # larger channels are cached in a scratch file
CACHE_CHUNK = 4_000_000             # samples decoded at a time


class _CachedChannel:
    """One channel's integer counts, decoded once (several bands in block processing)."""

    def __init__(self, counts: np.ndarray, scale: float):
        self._counts, self._scale = counts, scale

    def read_range(self, start: int, stop: int) -> np.ndarray:
        return np.multiply(self._counts[start:stop], self._scale, dtype=np.float64)


@dataclass
class SourceHeader:
    path: Path                      # the original file (or folder)
    labels: list[str]
    srate: float
    n_samples: int
    start: dt.datetime              # exact, to the microsecond
    note: str = ""                  # which part of the original: subject, block

    @property
    def n_channels(self) -> int:
        return len(self.labels)


class BlockSource:
    """One block of an original recording (ephys_file_readers.recording.Block), read directly."""

    def __init__(self, block, path: Path, note: str = ""):
        self._block = block
        self._scale = [c.lsb * TO_MV[c.unit] for c in block.channels]
        self.header = SourceHeader(path=Path(path), labels=[c.label for c in block.channels],
                                   srate=block.srate, n_samples=block.n_samples, start=block.start,
                                   note=note)

    def read_range(self, index: int, start: int, stop: int) -> np.ndarray:
        counts = self._block.read(index, start, stop)
        return np.multiply(counts, self._scale[index], dtype=np.float64)

    def read_channel(self, index: int) -> np.ndarray:
        return self.read_range(index, 0, self.header.n_samples)

    @contextmanager
    def cached(self, index: int, tmp_dir=None) -> Iterator[_CachedChannel]:
        """The channel decoded once: in memory up to CACHE_RAM_BYTES, else in a scratch file
        in tmp_dir (removed at the end). Same values as read_range."""
        n = self.header.n_samples
        first = np.asarray(self._block.read(index, 0, min(n, CACHE_CHUNK)))
        nbytes = n * first.dtype.itemsize
        path = None
        if nbytes <= CACHE_RAM_BYTES:
            counts = np.empty(n, dtype=first.dtype)
        else:
            fd, path = tempfile.mkstemp(prefix="hfo-counts-", suffix=".bin", dir=tmp_dir)
            os.close(fd)
            counts = np.memmap(path, dtype=first.dtype, mode="w+", shape=(n,))
        try:
            counts[:first.size] = first
            for s in range(first.size, n, CACHE_CHUNK):
                counts[s:min(s + CACHE_CHUNK, n)] = self._block.read(index, s, min(s + CACHE_CHUNK, n))
            yield _CachedChannel(counts, self._scale[index])
        finally:
            del counts
            if path:
                os.remove(path)

    def close(self) -> None:
        pass

    def __enter__(self) -> "BlockSource":
        return self

    def __exit__(self, *exc) -> None:
        self.close()


def _note(rec, block) -> str:
    parts = [f"subject {block.group}"] if block.group else []
    if sum(b.group == block.group for b in rec.blocks) > 1:
        parts.append(f"block {block.index}")
    return ", ".join(parts)


@contextmanager
def open_sources(path: str | Path, fmt: str = "auto") -> Iterator[list[tuple[str, object]]]:
    """[(output stem, reader)] for one input: one item for an EDF, one per block (and subject)
    for an original recording. The readers stay open inside the `with`."""
    path = Path(path)
    if path.is_file() and path.suffix.lower() in EDF_SUFFIXES:
        with EdfReader(path) as r:
            yield [(path.stem, r)]
        return
    from ephys_file_readers import open_recording       # only needed for vendor formats
    with open_recording(path, fmt) as rec:
        yield [(rec.stem(b), BlockSource(b, rec.path, _note(rec, b))) for b in rec.blocks]


def recordings(inputs) -> list[Path]:
    """Inputs as recordings: the .ncs files of one Neuralynx session become its folder."""
    out: list[Path] = []
    for p in map(Path, inputs):
        if p.suffix.lower() == ".ncs":
            p = p.parent
        if p not in out:
            out.append(p)
    return out
