// Runs Pyodide + hfo_detect off the main thread. The EDF File is mounted read-only (WORKERFS):
// Python reads it in pieces, the browser never uploads it anywhere.
//
// Long recordings use block processing, whose full-length scratch arrays go to the
// browser's private disk (Origin Private File System), one file per array, through
// synchronous access handles (only available in workers).

// The Pyodide location in the two lines below is filled by build.py: "./pyodide/" (files
// served with the app) or the CDN.
import { loadPyodide, version as PYODIDE_VERSION } from "__PYODIDE_URL__pyodide.mjs";
// Pyodide 314.0.7: Python 3.14, numpy 2.4.6, scipy 1.18.0, PyYAML 6.0.3

const PAGE_UPDATED = "The page was updated a moment ago: reload it (Cmd+Shift+R on a Mac, Ctrl+Shift+R on Windows).";
const SCRATCH_PREFIX = "hfo-scratch-";
const CONVERT_PREFIX = "hfo-convert-"; // EDF files converted from vendor files, read by all workers
const EDF_PREFIX = "hfo-edf-";         // EDF copies, moved by the page into the folder the user chose
const ZIP_PREFIX = "hfo-zip-";         // the results .zip, built one recording at a time
const LOOSE = "loose-files"; // folder for files chosen one by one (same name in hfo_web.py)

let py = null;
let api = null;
let scratch = null; // {name: FileSystemSyncAccessHandle}, opened at the first run
let zipDir = null, zipHandle = null; // the results .zip being written (first worker only)

async function init({ clean }) {
  await removeOld(SCRATCH_PREFIX);
  // converted files may be in use by the other workers: only the first worker, at page
  // start or after a cancel, removes them
  if (clean) { await removeOld(CONVERT_PREFIX); await removeOld(EDF_PREFIX); await removeOld(ZIP_PREFIX); }
  py = await loadPyodide({ indexURL: "__PYODIDE_URL__" });
  await py.loadPackage(["numpy", "scipy", "pyyaml"]);
  // the program of this build (its name carries the build: see build.py); anything else —
  // a missing file or an error page while the site is being updated — means: reload
  const res = await fetch("__PYTHON_ZIP__", { cache: "no-cache" });
  const zip = await res.arrayBuffer();
  const head = new Uint8Array(zip, 0, Math.min(2, zip.byteLength));
  if (!res.ok || head[0] !== 0x50 || head[1] !== 0x4b) throw new Error(PAGE_UPDATED);
  py.unpackArchive(zip, "zip");
  api = py.pyimport("hfo_web");
  const v = py.runPython("import numpy, scipy, sys; f'{sys.version.split()[0]}, numpy {numpy.__version__}, scipy {scipy.__version__}'");
  return { hfo_detect: api.VERSION, pyodide: PYODIDE_VERSION, python: v };
}

// Scratch folders left by runs that were cancelled or crashed (a cancelled run is a
// terminated worker, which releases its handles). Folders still in use by another tab
// cannot be removed and are skipped.
async function removeOld(prefix) {
  try {
    const root = await navigator.storage.getDirectory();
    for await (const name of root.keys()) {
      if (name.startsWith(prefix)) {
        try { await root.removeEntry(name, { recursive: true }); } catch { /* in use */ }
      }
    }
  } catch { /* no OPFS: block processing will use memory */ }
}

async function openScratch() {
  if (scratch) return scratch;
  try {
    const root = await navigator.storage.getDirectory();
    const dir = await root.getDirectoryHandle(SCRATCH_PREFIX + crypto.randomUUID(), { create: true });
    const handles = {};
    for (const name of api.SCRATCH_NAMES) {
      const fh = await dir.getFileHandle(name, { create: true });
      handles[name] = await fh.createSyncAccessHandle();
    }
    scratch = handles;
  } catch {
    scratch = null;
  }
  return scratch;
}

// One file at a time (messages are handled in order). The path appears in the
// "Data file:" header line: the browser does not reveal the real folder.
function withFile(file, fn) {
  const dir = "/input";
  py.FS.mkdirTree(dir);
  py.FS.mount(py.FS.filesystems.WORKERFS, { files: [file] }, dir);
  try {
    return fn(`${dir}/${file.name}`);
  } finally {
    py.FS.unmount(dir);
  }
}

// A vendor recording: one file (.adicht, .zip) -> its path; several files (a Neuralynx
// folder) -> mounted together in one folder, whose path is passed (name: the folder the
// user chose; loose files: LOOSE, then Python names the session from the file headers).
function withInput(files, folder, fn) {
  if (files.length === 1) return withFile(files[0], fn);
  const dir = `/input/${folder || LOOSE}`;
  py.FS.mkdirTree(dir);
  py.FS.mount(py.FS.filesystems.WORKERFS, { files }, dir);
  try {
    return fn(dir);
  } finally {
    py.FS.unmount(dir);
  }
}

// What the analysis reads: an EDF ({file}) or one block of a vendor recording read
// directly ({files, folder, block}: block = index among all its blocks and subjects).
function withTarget(t, fn) {
  return t.file ? withFile(t.file, (p) => fn(p, -1)) : withInput(t.files, t.folder, (p) => fn(p, t.block));
}

// Vendor recording -> its tables (text) and, when names are given (the user wants the EDF
// files), one EDF per block in a new folder of the private disk (sync access handles, only
// available in workers); the page reads them back as File objects.
async function convertRecording({ id, files, folder, name, names }) {
  const post = (s) => self.postMessage({ id, log: JSON.parse(s) });
  if (!names) return { dir: null, blocks: JSON.parse(withInput(files, folder, (p) => api.convert_recording(p, null, "/converted", post, name))) };
  const root = await navigator.storage.getDirectory();
  const dir = await root.getDirectoryHandle(CONVERT_PREFIX + crypto.randomUUID(), { create: true });
  const handles = {};
  try {
    for (const name of names) {
      const fh = await dir.getFileHandle(name, { create: true });
      handles[name] = await fh.createSyncAccessHandle();
    }
    const blocks = JSON.parse(withInput(files, folder, (p) => api.convert_recording(p, handles, "/converted", post, name)));
    return { dir: dir.name, blocks };
  } finally {
    for (const h of Object.values(handles)) h.close();
  }
}

// The folder chosen in the page, at /data (read-only; nothing is copied): every worker of a
// run mounts the same files, with their paths relative to the chosen folder.
let treeMounted = false;
function mountTree(entries) {
  if (treeMounted) { py.FS.unmount("/data"); treeMounted = false; }
  py.FS.mkdirTree("/data");
  py.FS.mount(py.FS.filesystems.WORKERFS, { blobs: entries.map((e) => ({ name: e.path, data: e.file })) }, "/data");
  treeMounted = true;
  return true;
}

const handlers = {
  mountTree: ({ entries }) => mountTree(entries),
  discover: ({ formats }) => JSON.parse(api.pipeline_discover(JSON.stringify(formats))),
  check: ({ path, kind }) => JSON.parse(api.pipeline_check(path, kind)),
  process: async ({ id, path, kind, settings }) => {
    const handles = await openScratch();
    const post = (s) => self.postMessage({ id, log: JSON.parse(s) });
    return JSON.parse(api.pipeline_process(path, kind, JSON.stringify(settings), post, handles));
  },
  // EDF copies of one recording, written to a folder of the private disk whose name is
  // returned: the page moves them into the folder the user chose and removes it.
  edf: async ({ id, path, kind }) => {
    const post = (s) => self.postMessage({ id, log: JSON.parse(s) });
    const root = await navigator.storage.getDirectory();
    const edfDir = EDF_PREFIX + crypto.randomUUID();
    const dir = await root.getDirectoryHandle(edfDir, { create: true });
    const handles = {};
    try {
      for (const name of JSON.parse(api.pipeline_edf_names(path)))
        handles[name] = await (await dir.getFileHandle(name, { create: true })).createSyncAccessHandle();
      return { ...JSON.parse(api.pipeline_edf(path, kind, handles, post)), edfDir };
    } finally {
      for (const h of Object.values(handles)) h.close();
    }
  },
  // The results .zip on the private disk: started, filled recording by recording, closed;
  // the page then downloads the file (a File on disk, not in memory).
  zipStart: async () => {
    await removeOld(ZIP_PREFIX);
    const root = await navigator.storage.getDirectory();
    zipDir = ZIP_PREFIX + crypto.randomUUID();
    const fh = await (await root.getDirectoryHandle(zipDir, { create: true })).getFileHandle("hfo-results.zip", { create: true });
    zipHandle = await fh.createSyncAccessHandle();
    api.zip_start(zipHandle);
  },
  zipAdd: ({ files }) => { api.zip_add(JSON.stringify(files)); },
  zipFinish: () => { api.zip_finish(); zipHandle.close(); zipHandle = null; return zipDir; },
  finish: ({ items, logs, settings, progress, started, inputName }) =>
    JSON.parse(api.pipeline_finish(JSON.stringify(items.map(({ path, kind, reason }) => ({ path, kind, reason }))),
      JSON.stringify(logs), JSON.stringify(settings), JSON.stringify(progress), started, inputName || "input")),
  init: ({ clean }) => init({ clean }),
  inspectRecording: ({ files, folder }) => JSON.parse(withInput(files, folder, (p) => api.inspect_recording(p, folder))),
  convertRecording,
  inspect: ({ file }) => JSON.parse(withFile(file, (p) => api.inspect(p))),
  scratchBytes: ({ n, notch }) => api.scratch_bytes(n, notch),
  plan: ({ target, cfg }) => JSON.parse(withTarget(target, (p, b) => api.plan(p, JSON.stringify(cfg), b))),
  // All bands of one channel at once (each channel read once). The result: one JSON string
  // per band (it may contain NaN), which goes back to writeResults as is.
  runChannels: async ({ id, target, cfgs, labels }) => {
    const handles = await openScratch();
    const post = (s) => self.postMessage({ id, log: JSON.parse(s) });
    return JSON.parse(withTarget(target, (p, b) =>
      api.run_channels(p, JSON.stringify(cfgs), JSON.stringify(labels), post, handles, null, b)));
  },
  writeResults: ({ target, cfg, strict, parts }) =>
    JSON.parse(withTarget(target, (p, b) => api.write_results(p, JSON.stringify(cfg), strict, "/output", parts, null, b))),
};

self.onmessage = async ({ data }) => {
  try {
    const result = await handlers[data.type](data);
    self.postMessage({ id: data.id, result });
  } catch (err) {
    // Python exceptions: keep only the last line ("ValueError: ...")
    const msg = String(err.message || err).trim().split("\n").pop();
    self.postMessage({ id: data.id, error: msg });
  }
};
