"""One recording -> one EDF file per block (and subject), named <stem>.edf."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO, Callable, Optional

from ephys_file_readers import open_recording

from .writer import EdfInfo, write_block

log = logging.getLogger(__name__)


@dataclass
class EdfOutput:
    edf: Path
    info: EdfInfo


def write_edf(path: str | Path, out_dir: str | Path, fmt: str = "auto", name: str = "",
              edf_opener: Optional[Callable[[Path], BinaryIO]] = None,
              progress: Optional[Callable[[int, float], None]] = None) -> list[EdfOutput]:
    """edf_opener(path) -> writable binary file: where an EDF goes instead of out_dir (the
    browser's private disk). progress(block number in the file, fraction of that block).
    name: base of the file names instead of the recording's own."""
    path, out_dir = Path(path), Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    outputs = []
    with open_recording(path, fmt) as rec:
        rec.name = name or rec.name
        for k, block in enumerate(rec.blocks, 1):
            edf = out_dir / f"{rec.stem(block)}.edf"
            info = write_block(block, edf, recording_id=f"{path.name} {block.group} block {block.index}".replace("  ", " "),
                               fileobj=edf_opener(edf) if edf_opener else None,
                               progress=(lambda x, k=k: progress(k, x)) if progress else None)
            for s in info.scales:
                if not s.exact:
                    log.warning("%s %s: data reach %d..%d counts, scale rounded to 8 characters "
                                "(relative error %.1e); digital values are exact",
                                edf.name, s.label, s.data_min, s.data_max, s.relative_error)
            if info.padding:
                log.warning("%s: last EDF record padded with %d zero samples", edf.name, info.padding)
            outputs.append(EdfOutput(edf, info))
    return outputs
