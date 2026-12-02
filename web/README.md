# Web app

A static page that runs the same Python packages as the command line (`src/`) inside the browser, with [Pyodide](https://pyodide.org) (Python, numpy and scipy compiled to WebAssembly). Nothing is installed and **recordings never leave the computer**: the page downloads only the program; files are read locally and results are saved locally.

![Results of a small folder](../docs/img/web-app.png)

## How it works

Every wait is shown with a spinner and says what is happening: preparing the analysis engine (first visit: about 40 MB), reading the folder, reading each recording's header, starting the parallel workers, detecting (per recording, with progress), writing the tables and the `.zip`.

The page is **the pipeline in the browser**: the same Python functions as `hfo-pipeline run`, the same output files. A wizard of five steps (shown at the top, with a short status under each):

1. **Input** — the kinds of recording to look for (LabChart `.adicht` and Neuralynx `.ncs` + `.lay` / `.zip` ticked, EDF `.edf` not), then *Choose a folder…* (Chrome and Edge ask only to *view* the files; other browsers use the classic folder chooser). The files are mounted read-only in the workers with their paths relative to the folder (`/data`); nothing is copied or sent.
2. **Recordings** — found at once (`hfo_pipeline.discover`, only the kinds ticked) and their headers read (`describe`), with subject, length, channels, comments; the other files are listed as skipped, with the reason; the estimated analysis time. Nothing is analyzed.
3. **HFO criteria** — bands (name, frequencies, event type, onset / inclusion thresholds, cycles), detector, filter, Epoch, notch, channels; defaults: the two default bands; *Reset to defaults*.
4. **Detection** — each recording goes to a worker (1–4 at a time, by cores and memory) and through `hfo_pipeline.process` (metadata tables, HFO detection); progress per recording.
5. **Results** — events per subject and band, failures with their reason, the run log; `hifo_<input folder>_<date>_<time>_results.zip` (the program, then the same name as the run's report and log) is downloaded with the same tree and files as the command line: the run's report and log (`<input folder>_<date>_<time>_report.tsv`, `…_log.jsonl`), per recording HFOApp's `.txt` files (to look at the events on the traces in [EDF Viewer](https://blog.giugliano.info/EDFviewer/) ([source](https://github.com/mgiugliano/EDFviewer)) or HFOApp), `<stem>_rec_comments.tsv` and `<name>_log.jsonl` (*Download again* gets it again). The `.zip` is written by the first worker onto the browser's private disk one recording at a time and downloaded from there, so a large run (100 × 24 h ≈ 1 GB of text) does not have to fit in memory.
6. **EDF copies** (optional) — one lossless `.edf` per block and subject, with the estimated size; *Choose a folder and save…* (Chrome and Edge: the files are as large as the recordings, too large for a `.zip`) writes them into that folder with the same subfolders as the results (the browser does not allow Desktop, Downloads or Documents themselves, only folders inside them: the page says so). Each EDF is written by a worker onto the private disk (`hfo-edf-…`), then streamed into the folder and removed.

![HFO criteria](../docs/img/web-app-settings.png)

![EDF copies](../docs/img/web-app-edf.png)

Files: `static/index.html`, `app.js` (the wizard), `static/worker.js` (Web Workers with Pyodide and `python.<build>.zip` = the packages of `src/` + `py/hfo_web.py` + the pinned `.adicht` reader `adichtion`), `py/hfo_web.py` (browser adapter: readers without memory map, scratch arrays on the private disk for long recordings, the `pipeline_*` entry points the page calls).

Differences from the command line: the `.txt` files say `Data file: /data/…` (the browser does not reveal the real folder) and `config: web app`; no resume of an interrupted run; recordings above 10 M samples per channel are processed in blocks (the command line from 50 M), which can change a printed value in the last digit; a single long recording uses one worker. For a whole archive, use the command line.

## Build and run locally

```bash
python3 web/build.py --serve          # build into web/dist/, serve on http://localhost:8000
python3 web/build.py --self-host-pyodide   # Pyodide files served with the app (checked by SHA-256)
```

The page must be served over HTTP (not opened as a `file://` page). `.github/workflows/pages.yml` builds and publishes it on GitHub Pages. The program's zip is named after the build (`python.<commit>.zip`), so while the site is being updated a page never runs with the program of another version; if the zip does not arrive, the page asks to reload.

## Checks

```bash
cd web && npm install                 # Pyodide for Node (pinned in package.json)
node test/check.mjs DIR OUT_DIR [CONFIG.yaml] --pipeline [--edf]       # the page's pipeline, in Node
node test/check.mjs EDF_DIR OUT_DIR [CONFIG.yaml] [--blocks S] [--split N] [--adicht [--direct]]
node test/page.mjs DOWNLOAD_DIR FOLDER [--edf-out] [--max S] [--screenshots DIR] [--url http://127.0.0.1:8001/?workers=2]
```

- `check.mjs --pipeline` runs, in Node, what the page runs on a folder (same Pyodide version, same `python.<build>.zip`); its files are identical to `hfo-pipeline run DIR -o OUT` with `detect: processing: {max_whole_samples: 10000000}`. Without `--pipeline` it runs the detector on EDF files (compare with HFOApp: `tools/compare.py`).
- `page.mjs` drives the real page in headless Chrome through the wizard (folder, recordings, HFO criteria, detection, results), saves the `.zip` and, with `--screenshots`, a picture of each step; `--edf-out` then goes through the EDF copies step, saving into a folder of the browser's private disk instead of a chosen folder, and lists it (start Chrome and a local server first, see the file's header). Give it **copies** of the recordings made with `cp -X` (macOS): files carrying the `com.apple.macl` attribute cannot be read by a test browser. Use a fresh browser profile and a time limit.

## Limits

- WebAssembly memory is 4 GB at most per worker: long recordings use block processing (scratch on disk) and `.adicht` files are read in pieces.
- Headless Chrome caps the private disk at 10 GiB unless started with `--unlimited-storage`.
