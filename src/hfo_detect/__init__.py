"""HFO detection: a Python re-implementation of the automatic detectors of HFOApp.

HFOApp (Zhou et al., "HFOApp: A MATLAB graphical user interface for high frequency
oscillation marking", eNeuro 8(5), 2021; MATLAB, GNU GPL v3) is the original work: the
algorithms here are its own (Hilbert detector of HFOApp, and of RippleLab as exposed by
HFOApp), ported line by line and checked event by event against HFOApp run in MATLAB.
Nothing new is invented here; differences on purpose are documented where they occur.

Layers:
    core   -- filters, detectors, matlab (MATLAB-compatible helpers), blocked processing:
              functions on arrays, no I/O
    io     -- edf (streamed reader), source (original recordings read directly),
              tables (TSV events), writer (HFOApp's text files)
    glue   -- config, pipeline (run / run_bands), cli (`hfo-detect`)
"""

__version__ = "0.2.0"
