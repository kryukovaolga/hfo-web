"""EDF / EDF+ reader into the common model: one block, the signal channels at the main rate.

- Samples: the stored int16 values; scale = (PhysMax - PhysMin) / (DigMax - DigMin) in the
  channel's unit (V, mV, uV), the offset ignored as HFOApp does (zero for symmetric ranges).
- Channels at another sampling rate and EDF+ annotation channels are skipped (logged).
- EDF+ annotations are not read (logged when present); a discontinuous EDF+ (EDF+D) is read
  as continuous (logged).
- Subject: the patient field of the header (kept in the block's source details).
- Read with seek/read (no memory map), so it also works in the browser.
"""

from __future__ import annotations

import datetime as dt
import logging
from pathlib import Path

import numpy as np

from .recording import Block, Channel, Recording

log = logging.getLogger(__name__)

TO_VOLT = {"v": 1.0, "mv": 1e-3, "uv": 1e-6, "µv": 1e-6, "μv": 1e-6, "nv": 1e-9}
ANNOTATIONS = "EDF Annotations"


def _fields(text: str, n: int, width: int) -> list[str]:
    return [text[i * width:(i + 1) * width].strip() for i in range(n)]


def open_edf(path: str | Path) -> Recording:
    path = Path(path)
    f = open(path, "rb")
    fixed = f.read(256).decode("latin-1")
    ns = int(fixed[252:256])
    sig = f.read(ns * 256).decode("latin-1")
    pos, cols = 0, {}
    for name, width in (("label", 16), ("transducer", 80), ("dim", 8), ("pmin", 8), ("pmax", 8),
                        ("dmin", 8), ("dmax", 8), ("prefilter", 80), ("spr", 8), ("reserved", 32)):
        cols[name] = _fields(sig[pos:pos + width * ns], ns, width)
        pos += width * ns
    header_bytes, n_records = int(fixed[184:192]), int(fixed[236:244])
    record_dur = float(fixed[244:252])
    if n_records < 0:
        f.close()
        raise ValueError(f"{path.name}: EDF with unknown number of records (-1) is not supported")
    spr = [int(x) for x in cols["spr"]]
    record_len = sum(spr)
    offsets = np.concatenate([[0], np.cumsum(spr)[:-1]]).astype(int)

    signals = [i for i in range(ns) if cols["label"][i] != ANNOTATIONS]
    if len(signals) < ns:
        log.warning("%s: EDF+ annotations are not read", path.name)
    if not signals:
        f.close()
        raise ValueError(f"{path.name}: no signal channels")
    main = max(set(spr[i] for i in signals), key=lambda s: sum(spr[i] == s for i in signals))
    for i in signals:
        if spr[i] != main:
            log.warning("%s: channel %r at another sampling rate, skipped", path.name, cols["label"][i])
    keep = [i for i in signals if spr[i] == main]
    if fixed[192:197] == "EDF+D":
        log.warning("%s: discontinuous EDF+ read as continuous", path.name)

    channels = []
    for i in keep:
        unit = cols["dim"][i]
        factor = TO_VOLT.get(unit.lower())
        if factor is None:
            log.warning("%s: channel %r unit %r not recognized, taken as volts", path.name, cols["label"][i], unit)
            factor = 1.0
        cal = (float(cols["pmax"][i]) - float(cols["pmin"][i])) / (float(cols["dmax"][i]) - float(cols["dmin"][i]))
        channels.append(Channel(label=cols["label"][i], lsb=cal * factor, unit="V", range_counts=None,
                                source={"Unit": unit, "Prefiltering": cols["prefilter"][i]} if cols["prefilter"][i]
                                else {"Unit": unit}))

    d, m, y = (int(x) for x in fixed[168:176].split("."))
    hh, mm, ss = (int(x) for x in fixed[176:184].split("."))
    start = dt.datetime(y + (2000 if y < 91 else 1900), m, d, hh, mm, ss)

    def read(c: int, s0: int, s1: int) -> np.ndarray:
        i = keep[c]
        r0, r1 = s0 // main, (s1 - 1) // main + 1
        f.seek(header_bytes + r0 * record_len * 2)
        raw = np.frombuffer(f.read((r1 - r0) * record_len * 2), dtype="<i2").reshape(r1 - r0, record_len)
        x = raw[:, offsets[i]:offsets[i] + main].reshape(-1)
        return x[s0 - r0 * main:s1 - r0 * main].copy()

    patient = fixed[8:88].strip()
    block = Block(index=1, start=start, srate=main / record_dur, n_samples=n_records * main, channels=channels,
                  read=read, source={"Patient": patient, "Recording": fixed[88:168].strip(),
                                     "Format": fixed[192:197].strip() or "EDF"})
    return Recording(path=path, format="edf", blocks=[block], close=f.close)
