"""Find the recordings under a root folder (any depth); everything else is listed as ignored.

Recordings:
- a LabChart file (`.adicht`);
- a Neuralynx session: a folder with `.ncs` files (one per channel; Persyst `.lay` comment
  files next to them are part of it), or a `.zip` that contains `.ncs` files;
- an EDF file (`.edf`), only when asked (include_edf): EDF files in an archive are often
  exports of the originals.

Ignored, each with its reason: other extensions, hidden files (`.name`, `._name`),
the `.lay` files of a folder without `.ncs`, and anything inside the output folder.
"""

from __future__ import annotations

import os
import zipfile
from dataclasses import dataclass
from pathlib import Path

LABCHART, NEURALYNX, EDF = "labchart", "neuralynx", "edf"
SESSION_PARTS = {".ncs", ".lay"}


@dataclass(frozen=True)
class Item:
    path: Path                   # file, or folder for a Neuralynx session
    kind: str                    # LABCHART, NEURALYNX, or "" for ignored
    reason: str = ""             # why ignored

    @property
    def is_recording(self) -> bool:
        return bool(self.kind)


def _zip_has_ncs(path: Path) -> bool:
    try:
        with zipfile.ZipFile(path) as z:
            return any(n.lower().endswith(".ncs") for n in z.namelist())
    except (zipfile.BadZipFile, OSError):
        return False


NAMES = {LABCHART: "LabChart", NEURALYNX: "Neuralynx", EDF: "EDF"}


def discover(root: str | Path, exclude: str | Path | None = None, include_edf: bool = False,
             formats: set[str] | None = None) -> list[Item]:
    """Recordings and ignored files under root, sorted by path. exclude: a folder not to
    enter (the output folder, if it is inside root). include_edf: EDF files are recordings.
    formats: the kinds analyzed (default LabChart and Neuralynx, + EDF with include_edf);
    a recording of another kind is listed as ignored ("format not selected")."""
    wanted = set(formats) if formats is not None else {LABCHART, NEURALYNX} | ({EDF} if include_edf else set())
    items = _discover(root, exclude)
    return [i if not i.kind or i.kind in wanted else Item(i.path, "", f"{NAMES[i.kind]} recording: format not selected")
            for i in items]


def _discover(root: str | Path, exclude: str | Path | None = None) -> list[Item]:
    root = Path(root).resolve()
    skip = Path(exclude).resolve() if exclude else None
    if not root.is_dir():
        raise NotADirectoryError(f"input folder not found: {root}")
    items: list[Item] = []
    for folder, dirs, files in os.walk(root):
        here = Path(folder)
        if skip and (here == skip or skip in here.parents):
            dirs[:] = []
            continue
        dirs[:] = sorted(d for d in dirs if not d.startswith("."))
        files = sorted(files)
        has_ncs = any(f.lower().endswith(".ncs") for f in files if not f.startswith("."))
        if has_ncs:
            items.append(Item(here, NEURALYNX))
        for name in files:
            p, ext = here / name, Path(name).suffix.lower()
            if name.startswith("."):
                items.append(Item(p, "", "hidden file"))
            elif ext == ".adicht":
                items.append(Item(p, LABCHART))
            elif ext == ".edf":
                items.append(Item(p, EDF))
            elif ext in SESSION_PARTS:
                if not has_ncs:
                    items.append(Item(p, "", f"{ext} without .ncs files in its folder"))
            elif ext == ".zip" and _zip_has_ncs(p):
                items.append(Item(p, NEURALYNX))
            else:
                items.append(Item(p, "", f"not a recording format handled ({ext or 'no extension'})"))
    return sorted(items, key=lambda i: str(i.path))
