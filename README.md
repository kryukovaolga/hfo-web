# hifo — HFO analysis in the browser

**Open the app: https://kryukovaolga.github.io/hfo-web/**

> **Work in progress.** A research tool under development, not a medical device: results may change between versions, and automatic detections must be reviewed by a person. Use it at your own risk (see the warranty disclaimer in `LICENSE`).

Automatic detection of high frequency oscillations (HFOs) in LabChart, Neuralynx and EDF recordings, for whole folders, in the browser. The name comes from **Hi**gh **F**requency **O**scillations.

- **Nothing to install**: current Chrome or Edge (recommended: the optional EDF copies need them), Firefox or Safari, on Windows or macOS.
- **Your recordings never leave your computer.** The page downloads only the program; the files are read and analyzed inside the browser, and the results are saved on your computer.
- **Whole folders**: every recording in the chosen folder and its subfolders, at any depth.

![Results of a small folder](docs/img/web-app.png)

## How it works

A wizard, with the steps shown at the top:

1. **Input** — tick the kinds of recording to look for (LabChart `.adicht`; Neuralynx `.ncs` + Persyst `.lay`, as a session folder or a `.zip`; EDF `.edf`, off by default), then *Choose a folder…*.
2. **Recordings** — what was found (subject, length, channels, comments), the files skipped and why, the estimated time. Nothing is analyzed yet.
3. **HFO criteria** — bands, thresholds, cycles, filter, Epoch, notch, channels. Defaults: HFO 100–250 Hz and pHFO 250–800 Hz.
4. **Detection** — every channel of every recording; several recordings at a time, depending on the computer's cores and memory.
5. **Results** — events per subject and band; one `.zip` is downloaded.
6. **EDF copies** (optional, Chrome and Edge) — a lossless EDF copy of each recording, saved into a folder you choose (the browser does not allow Desktop, Downloads or Documents themselves, only folders inside them).

![HFO criteria](docs/img/web-app-settings.png)

## What you get

`hifo_<input folder>_<date>_<time>_results.zip`, with the same folders as the input:

- per recording:
  - `<name>_<band>_<low>-<high>Hz_events.txt` and `…_summary.txt`, one pair per band — the events, in [HFOApp](https://www.eneuro.org/content/8/5/ENEURO.0509-20.2021)'s format: open them with the recording in [EDF Viewer](https://blog.giugliano.info/EDFviewer/) ([source](https://github.com/mgiugliano/EDFviewer)) or HFOApp. Each event line ends with three columns not in HFOApp's file: onset (s), duration (ms) and start time. In the header, the line `Onset threshold … Baseline` repeats HFOApp's fixed header values; the thresholds actually used are in the lines starting with `#`;
  - `<name>_rec_comments.tsv` — the comments written in the original: time, date and time, sample, channel (`ALL` when not attached to one channel), text;
  - `<name>_log.jsonl` — the recording (subject, channels, events per channel) and what was done, with any error;
- at the top:
  - `<input folder>_<date>_<time>_report.tsv` — **open this first**: one row per recording, subject and channel, with the status, the channel's montage where the file states it (sampling rate, reference, hardware filters), the number of comments, events and events per hour for each band; one row per recording that failed and per file not analyzed, with the reason;
  - `<input folder>_<date>_<time>_log.jsonl` — the run: settings, versions, progress, errors, every file found.

Tables are tab-separated (`.tsv`) with a decimal point, the international standard. In Excel: *Data > From Text/CSV*, with the point as the decimal separator. The `.txt` files can be opened the same way (comma separator, skipping the header).

Subject: the channel-name prefix for Neuralynx; for LabChart the first comment, when it is within 5 s of the start (to be checked); otherwise `unknown`.

## What it computes

The default detector of HFOApp (*Hilbert Detector (HFOApp)*, Zhou et al., eNeuro 2021): band-pass filter, Hilbert envelope, moving z-score, onset and inclusion thresholds, minimum number of cycles. It is a Python re-implementation of HFOApp's MATLAB code ([HFOApp on GitHub](https://github.com/zelanolab/hfoapp)), checked against HFOApp's own output: same events, same values. The defaults differ from HFOApp's: two bands with their own thresholds, and an *Epoch* of 600 s instead of the whole recording. Also available: *Hilbert Detector (RippleLab)*.

LabChart and Neuralynx files are read directly, without the vendors' software and without converting them first.

## Tips

- Keep the computer on and without a screen saver until the analysis ends; work on recordings that have a backup.
- Long recordings are processed in blocks, so 24 h recordings fit in the browser's memory; they need some free disk space while they run.
- For a whole archive, the same pipeline runs on the command line (also on a computing cluster); it will be published with its documentation in a separate repository.

## Build and run locally

```bash
python3 web/build.py --serve          # build into web/dist/, serve on http://localhost:8000
```

The page must be served over HTTP (not opened as a `file://` page). `.github/workflows/pages.yml` builds and publishes it on GitHub Pages at every push. More in [`web/README.md`](web/README.md).

## Credits and license

The detection algorithm is HFOApp's (Zhou et al., *HFOApp: A MATLAB graphical user interface for high frequency oscillation marking*, eNeuro 2021, [doi:10.1523/ENEURO.0509-20.2021](https://doi.org/10.1523/ENEURO.0509-20.2021)), ported to Python. Python in the browser: [Pyodide](https://pyodide.org). LabChart files are read with [adichtion](https://pypi.org/project/adichtion/).

GPL-3.0, see `LICENSE`.
