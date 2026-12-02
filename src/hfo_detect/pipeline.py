"""EDF (or a block of an original recording) + Config -> per-channel events
(HFOApp automatic mode, all selected channels)."""

from __future__ import annotations

import logging
from contextlib import nullcontext
from dataclasses import dataclass
from pathlib import Path

from .config import Config
from .detectors import Events, detect_hilbert, detect_hilbert_blocked
from .edf import EdfHeader, EdfReader

log = logging.getLogger(__name__)


@dataclass
class ChannelResult:
    label: str
    events: Events


@dataclass
class RunResult:
    header: EdfHeader               # or source.SourceHeader (same fields used)
    labels: list[str]            # all channel labels after duplicate handling (EDF order)
    channels: list[ChannelResult]
    config: Config


def _labels(raw: list[str], policy: str) -> tuple[list[str], list[int]]:
    """Return (labels, indices to analyze).

    'hfoapp': HFOApp looks channels up by label (ismember -> first match), so a
              duplicated label is analyzed once, with the data of its first channel.
    'rename': duplicates become 'A1#2', 'A1#3', ... and every channel is analyzed.
    """
    if policy == "rename":
        seen: dict[str, int] = {}
        out = []
        for lab in raw:
            seen[lab] = seen.get(lab, 0) + 1
            out.append(lab if seen[lab] == 1 else f"{lab}#{seen[lab]}")
        return out, list(range(len(raw)))
    first = {}
    for i, lab in enumerate(raw):
        first.setdefault(lab, i)
    for lab in {l for l in raw if raw.count(l) > 1}:
        log.warning("duplicate channel label %r: only the first one is analyzed (HFOApp behavior)", lab)
    return list(raw), sorted(first.values())


@dataclass
class _Plan:
    """What one config does on one recording: channels, detector arguments, processing."""
    labels: list[str]
    to_analyze: list[int]
    kwargs: dict                 # common + detector arguments
    blocks: bool
    block: int = 0
    margin: int = 0


def _plan(h, cfg: Config) -> _Plan:
    labels, to_analyze = _labels(h.labels, cfg.duplicate_labels)
    if cfg.channels != "all":
        wanted = list(cfg.channels)
        missing = set(wanted) - set(labels)
        if missing:
            raise ValueError(f"channels not found in EDF: {sorted(missing)}")
        to_analyze = [i for i in to_analyze if labels[i] in wanted]

    srate = h.srate
    n = h.n_samples
    p = cfg.params
    # HFOApp's default epoch is the "length" of the time range: diff(xrange) / srate,
    # i.e. (n - 1) samples, not n.
    epoch = (n - 1) / srate if p.get("epoch", "whole") == "whole" else float(p["epoch"])
    common = dict(bpfreq=cfg.bpfreq, bptype=cfg.bptype, notch=cfg.notch,
                  notch_freq=cfg.notch_freq, notch_type=cfg.notch_type,
                  notch_bandwidth=cfg.notch_bandwidth, epoch=epoch)

    if cfg.detector == "hfoapp_hilbert":
        det = dict(z_thresh=p["z_thresh"], peak_thresh=p["peak_thresh"],
                   nocycle_thresh=p["nocycle_thresh"], avg_method="mov")
    else:  # ripplelab_hilbert
        det = dict(z_thresh=p["sd_thresh"], peak_thresh=p["sd_thresh"],
                   dur_thresh=p["min_dur_ms"] / 1000, avg_method="epoch")

    proc = cfg.processing
    blocks = proc["mode"] == "blocks" or (proc["mode"] == "auto" and n > proc["max_whole_samples"])
    plan = _Plan(labels, to_analyze, {**common, **det}, blocks)
    if blocks:
        plan.block = int(round(proc["block_seconds"] * srate))
        plan.margin = int(round(proc["margin_seconds"] * srate))
        log.info("block processing: %d-sample blocks, %d-sample envelope margins", plan.block, plan.margin)
    return plan


def run(source, cfg: Config) -> RunResult:
    """source: an EDF path, or an open reader with the same interface (source.BlockSource:
    a block of an original recording, read directly)."""
    return run_bands(source, [cfg])[0]


def run_bands(source, cfgs: list[Config]) -> list[RunResult]:
    """Several configs (bands) on one recording, one RunResult each, the same as calling
    run() once per config. Each channel is read once for all of them: in memory for
    whole-signal processing; for block processing a reader with a `cached` method (an
    original recording, whose samples must be decoded) keeps the channel's integer counts
    in memory or in a scratch file, while an EDF is read again (memory-mapped, cheap)."""
    ctx = EdfReader(source) if isinstance(source, (str, Path)) else nullcontext(source)
    with ctx as reader:
        h = reader.header
        srate, n = h.srate, h.n_samples
        plans = [_plan(h, cfg) for cfg in cfgs]
        results: list[list[ChannelResult]] = [[] for _ in cfgs]
        for i in sorted(set().union(*(p.to_analyze for p in plans))):
            todo = [(k, p) for k, p in enumerate(plans) if i in p.to_analyze]
            # read once when several whole-signal bands need it; with one, pass it directly
            # (no local name) so the detector can free it early, as before
            signal = reader.read_channel(i) if sum(not p.blocks for _, p in todo) > 1 else None
            cache = (reader.cached(i, cfgs[0].processing["tmp_dir"])
                     if callable(getattr(reader, "cached", None)) and sum(p.blocks for _, p in todo) > 1
                     else nullcontext(None))
            with cache as cached:
                read = cached.read_range if cached is not None else (lambda s, e, i=i: reader.read_range(i, s, e))
                for k, p in todo:
                    if p.blocks:
                        ev = detect_hilbert_blocked(read, n, srate, block=p.block, margin=p.margin,
                                                    tmp_dir=cfgs[k].processing["tmp_dir"], **p.kwargs)
                    else:
                        # the detector does not modify the signal: the same array serves every band
                        ev = detect_hilbert(signal if signal is not None else reader.read_channel(i),
                                            srate, **p.kwargs)
                    log.info("%s: %d events", p.labels[i], len(ev))
                    results[k].append(ChannelResult(p.labels[i], ev))
            del signal

    return [RunResult(header=h, labels=p.labels, channels=res, config=cfg)
            for p, res, cfg in zip(plans, results, cfgs)]
