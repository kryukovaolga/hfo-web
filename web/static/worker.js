// Runs Pyodide + hfo_port off the main thread. The EDF File is mounted read-only (WORKERFS):
// Python reads it in pieces, the browser never uploads it anywhere.
//
// Long recordings use block processing, whose full-length scratch arrays go to the
// browser's private disk (Origin Private File System), one file per array, through
// synchronous access handles (only available in workers).

// The Pyodide location in the two lines below is filled by build.py: "./pyodide/" (files
// served with the app) or the CDN.
import { loadPyodide, version as PYODIDE_VERSION } from "__PYODIDE_URL__pyodide.mjs";
// Pyodide 314.0.7: Python 3.14, numpy 2.4.6, scipy 1.18.0, PyYAML 6.0.3

const SCRATCH_PREFIX = "hfo-scratch-";
const CONVERT_PREFIX = "hfo-convert-"; // EDF files converted from vendor files, read by all workers
const LOOSE = "loose-files"; // folder for files chosen one by one (same name in hfo_web.py)

let py = null;
let api = null;
let scratch = null; // {name: FileSystemSyncAccessHandle}, opened at the first run

async function init({ clean }) {
  await removeOld(SCRATCH_PREFIX);
  // converted files may be in use by the other workers: only the first worker, at page
  // start or after a cancel, removes them
  if (clean) await removeOld(CONVERT_PREFIX);
  py = await loadPyodide({ indexURL: "__PYODIDE_URL__" });
  await py.loadPackage(["numpy", "scipy", "pyyaml"]);
  const zip = await (await fetch("hfo_port.zip", { cache: "no-cache" })).arrayBuffer();
  py.unpackArchive(zip, "zip");
  api = py.pyimport("hfo_web");
  const v = py.runPython("import numpy, scipy, sys; f'{sys.version.split()[0]}, numpy {numpy.__version__}, scipy {scipy.__version__}'");
  return { hfo_port: api.VERSION, pyodide: PYODIDE_VERSION, python: v };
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
// directly ({files, folder, block}: block = index among all its blocks and animals).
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

const handlers = {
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
