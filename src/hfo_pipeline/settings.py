"""Pipeline settings: which steps run and with which parameters (YAML, all keys optional).

    inputs:
      edf: false          # also analyze EDF files (else only LabChart and Neuralynx originals)
    steps:
      metadata: true      # subject, comments, channels and recording information
      edf: false          # an EDF copy of each block
      detect: true        # HFO events, in HFOApp's text files (EDF Viewer and HFOApp read them)
    detect:
      bands: []           # one detector YAML per band, relative to this file (or the config itself,
                          # as a mapping); [] = the default bands
      processing: {}      # overrides of the detector's processing section (e.g. mode: blocks)
    run:
      workers: 1          # recordings analyzed at the same time (one process each)
      resume: true        # skip recordings already done with the same settings and files
"""

from __future__ import annotations

import copy
import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from hfo_detect import config as detector_config

DEFAULTS: dict[str, Any] = {
    "inputs": {"edf": False},
    "steps": {"metadata": True, "edf": False, "detect": True},
    "detect": {"bands": [], "processing": {}},
    "run": {"workers": 1, "resume": True},
}


@dataclass
class Settings:
    values: dict = field(default_factory=lambda: copy.deepcopy(DEFAULTS))
    source: str = "<defaults>"

    def step(self, name: str) -> bool:
        return bool(self.values["steps"][name])

    @property
    def detect(self) -> dict:
        return self.values["detect"]

    @property
    def run(self) -> dict:
        return self.values["run"]

    def bands(self) -> list[detector_config.Config]:
        """The detector configs, one per band, with the processing overrides applied."""
        bands = self.detect["bands"]
        if any(isinstance(b, dict) for b in bands):
            cfgs = [detector_config.from_dict(b, source=self.source) if isinstance(b, dict) else detector_config.load(b)
                    for b in bands]
            names = [c.name for c in cfgs]
            if len(cfgs) > 1 and (None in names or len(set(names)) != len(names)):
                raise ValueError("with several bands, each needs its own 'name'")
        else:
            cfgs = detector_config.load_all(bands)
        for c in cfgs:
            c.processing.update(self.detect["processing"])
        return cfgs

    def fingerprint(self) -> str:
        """Changes when anything that affects the outputs changes (steps, bands and their
        files' content, options); not the run options (workers, resume)."""
        relevant = {k: v for k, v in self.values.items() if k != "run"}
        bands = [b if isinstance(b, dict) else Path(b).read_text(encoding="utf-8") for b in self.detect["bands"]]
        text = json.dumps([relevant, bands], sort_keys=True, default=str)
        return hashlib.sha256(text.encode()).hexdigest()[:16]


def _check(section: str, given: dict, allowed: dict) -> None:
    unknown = set(given) - set(allowed)
    if unknown:
        raise ValueError(f"unknown setting(s) in {section}: {sorted(unknown)}")


def _compat(given: dict) -> dict:
    """Settings of older versions: detect.hfoapp_txt (now always on: the events are kept in
    HFOApp's text files); steps.report and report (the report is always made)."""
    given = given or {}
    given.pop("report", None)
    (given.get("steps") or {}).pop("report", None)
    detect = given.get("detect") or {}
    if "hfoapp_txt" in detect:
        if not detect.pop("hfoapp_txt"):
            raise ValueError("detect.hfoapp_txt can no longer be switched off: HFOApp's text files hold the events")
    return given or {}


def from_dict(values: dict, source: str = "<dict>") -> Settings:
    """Settings from a mapping with the same sections as the YAML file (band configs inline)."""
    s = Settings(source=source)
    values = _compat(values)
    _check("settings", values, DEFAULTS)
    for section, v in (values or {}).items():
        v = v or {}
        _check(section, v, DEFAULTS[section])
        s.values[section].update(v)
    return s


def load(path: str | Path | None = None) -> Settings:
    s = Settings()
    if path is None:
        return s
    path = Path(path)
    given = _compat(yaml.safe_load(path.read_text(encoding="utf-8")) or {})
    _check("settings", given, DEFAULTS)
    for section, values in given.items():
        values = values or {}
        _check(section, values, DEFAULTS[section])
        s.values[section].update(values)
    s.values["detect"]["bands"] = [p if isinstance(p, dict) else
                                   str((path.parent / p).resolve()) if not Path(p).is_absolute() else str(p)
                                   for p in s.values["detect"]["bands"]]
    s.source = str(path.resolve())
    return s
