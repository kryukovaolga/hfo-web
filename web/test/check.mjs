// Headless check of the browser engine: the same Pyodide version and the same python.zip
// as the page, run in Node on EDF files from a folder.
//
//   node test/check.mjs [EDF_DIR] [OUT_DIR] [CONFIG.yaml] [--blocks SECONDS] [--scratch DIR] [--split N] [--adicht [--convert-only]]
//   defaults: OUT_DIR = web/check-out, CONFIG = ../configs/band-hfo.yaml
//
//   --blocks S   force block processing with S-second blocks (default: the page's setting)
//   --scratch D  block-processing scratch arrays in files under D, through objects with the
//                same read/write/truncate/flush methods as the browser's OPFS sync access
//                handles (default: in memory)
//   --split N    analyze the channels in N groups and merge them, as the page does with N
//                workers (plan / run_channels / write_results); the files must be the same
//   --adicht     also the vendor recordings of EDF_DIR (.adicht, Neuralynx .zip): converted as in the page (EDF written
//                through sync-access-handle stand-ins into OUT_DIR/converted/, sidecars
//                next to it), then each EDF analyzed; reports WebAssembly memory after the
//                conversion (the reader may load the whole file into memory)
//   --convert-only  with --adicht: no detection (EDF files are skipped too)
//   --pipeline   run the pipeline as the page does on the whole EDF_DIR tree (mounted at /data):
//                discover, check each recording, process each one, then the run files; written
//                to OUT_DIR/pipeline/, to compare with `hfo-pipeline run EDF_DIR -o ...`
//                (CONFIG.yaml: a YAML list of band configs; --edf: also EDF files)
//   --direct     with --adicht: also analyze each block of the vendor recordings directly
//                (no EDF), with all bands of CONFIG.yaml (a YAML list of configs, e.g. the
//                two default bands) in one pass per channel, as the page does; files in
//                OUT_DIR/direct/, to compare with the ones from the converted EDF
//
// Then compare with MATLAB: python3 ../tools/compare.py -v REF.txt OUT_DIR/HFOEvents_x.txt

import { readFileSync, readdirSync, mkdirSync, writeFileSync, openSync, readSync, writeSync,
  ftruncateSync, fsyncSync, closeSync } from "node:fs";
import { resolve, dirname } from "node:path";
import { fileURLToPath } from "node:url";
import { loadPyodide } from "pyodide";

const web = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const args = process.argv.slice(2);
const opt = (name) => {
  const i = args.indexOf(name);
  return i < 0 ? null : args.splice(i, 2)[1];
};
const blocks = opt("--blocks");
const scratchDir = opt("--scratch");
const split = Number(opt("--split") ?? 0);
const adichtAt = args.indexOf("--adicht");
const adicht = adichtAt >= 0 && args.splice(adichtAt, 1).length > 0;
const convertOnlyAt = args.indexOf("--convert-only");
const convertOnly = convertOnlyAt >= 0 && args.splice(convertOnlyAt, 1).length > 0;
const pipeAt = args.indexOf("--pipeline");
const pipe = pipeAt >= 0 && args.splice(pipeAt, 1).length > 0;
const edfAt = args.indexOf("--edf");
const withEdf = edfAt >= 0 && args.splice(edfAt, 1).length > 0;
const directAt = args.indexOf("--direct");
const direct = directAt >= 0 && args.splice(directAt, 1).length > 0;
if (!args[0]) { console.error("usage: node test/check.mjs EDF_DIR [OUT_DIR] [CONFIG.yaml] [options]"); process.exit(2); }
const edfDir = resolve(args[0]);
const outDir = resolve(args[1] ?? `${web}/check-out`);
const cfgPath = resolve(args[2] ?? `${web}/../configs/band-hfo.yaml`);

const t0 = performance.now();
const py = await loadPyodide();
await py.loadPackage(["numpy", "scipy", "pyyaml"], { messageCallback: () => {} });
py.unpackArchive(new Uint8Array(readFileSync(`${web}/dist/${readdirSync(`${web}/dist`).find((f) => /^python\..*\.zip$/.test(f))}`)), "zip");
const api = py.pyimport("hfo_web");
console.log(`engine ready in ${((performance.now() - t0) / 1000).toFixed(1)} s:`,
  py.runPython("import sys, numpy, scipy; f'Python {sys.version.split()[0]}, numpy {numpy.__version__}, scipy {scipy.__version__}'"));

// File-backed stand-ins for FileSystemSyncAccessHandle; count bytes for the progress constant.
let ioBytes = 0;
function fileHandle(path) {
  const fd = openSync(path, "w+");
  return {
    read: (buf, { at }) => { ioBytes += buf.length; return readSync(fd, buf, 0, buf.length, at); },
    write: (buf, { at }) => { ioBytes += buf.length; return writeSync(fd, buf, 0, buf.length, at); },
    truncate: (n) => ftruncateSync(fd, n),
    flush: () => fsyncSync(fd),
    close: () => closeSync(fd),
  };
}
let scratch = null;
if (scratchDir) {
  mkdirSync(scratchDir, { recursive: true });
  scratch = {};
  for (const name of api.SCRATCH_NAMES) scratch[name] = fileHandle(`${scratchDir}/${name}.f64`);
}
const processing = blocks ? JSON.stringify({ mode: "blocks", block_seconds: Number(blocks) }) : null;

// one config, or a YAML list of configs (bands): the EDF analysis uses the first one
const cfgText = readFileSync(cfgPath, "utf8");
const bandCfgs = /^\s*-/m.test(cfgText.split("\n").find((l) => l.trim() && !l.trim().startsWith("#")) ?? "")
  ? py.runPython(`import yaml, json; json.dumps(yaml.safe_load(${JSON.stringify(cfgText)}))`) : null;
const cfgs = bandCfgs ? JSON.parse(bandCfgs).map((d) => JSON.parse(api.config_from_yaml(JSON.stringify(d)))) : null;
const cfg = cfgs ? cfgs[0] : JSON.parse(api.config_from_yaml(cfgText));
py.FS.mkdirTree("/input");
py.FS.mount(py.FS.filesystems.NODEFS, { root: edfDir }, "/input");
mkdirSync(outDir, { recursive: true });

function analyze(p, name) {
  const t = performance.now();
  ioBytes = 0;
  let res, nSamples = 0, channels = 0;
  const post = (s) => {
    const m = JSON.parse(s);
    if (m.progress) return;
    if (/: \d+ events$/.test(m.msg ?? "")) channels++;
  };
  try {
    nSamples = JSON.parse(api.inspect(p)).n_samples;
    const c = JSON.stringify(cfg);
    if (split) {
      const labels = JSON.parse(api.plan(p, c));
      const groups = Array.from({ length: split }, (_, g) => labels.filter((_, i) => i % split === g));
      const parts = groups.filter((g) => g.length)
        .map((g) => api.run_channels(p, c, JSON.stringify(g), post, scratch, processing));
      res = JSON.parse(api.write_results(p, c, false, "/output", parts, processing));
    } else {
      res = JSON.parse(api.run(p, c, false, "/output", post, scratch, processing));
    }
  } catch (err) {
    console.log(`${name}: FAILED after ${((performance.now() - t) / 1000).toFixed(1)} s: ${String(err.message).trim().split("\n").pop()}`);
    return;
  }
  writeFileSync(`${outDir}/${res.events_name}`, res.events);
  writeFileSync(`${outDir}/${res.summary_name}`, res.summary);
  const io = scratch && channels ? `, scratch I/O ${(ioBytes / channels / nSamples).toFixed(1)} bytes/sample/channel` : "";
  console.log(`${name}: ${res.n_events} events, ${((performance.now() - t) / 1000).toFixed(1)} s${io}`);
}

if (!convertOnly && !pipe) for (const name of readdirSync(edfDir).filter((n) => /\.edf$/i.test(n)).sort()) analyze(`/input/${name}`, name);

if (adicht) {
  const conv = `${outDir}/converted`;
  mkdirSync(conv, { recursive: true });
  py.FS.mkdirTree("/converted-edf");
  py.FS.mount(py.FS.filesystems.NODEFS, { root: conv }, "/converted-edf");
  for (const name of readdirSync(edfDir).filter((n) => /\.(adicht|zip)$/i.test(n)).sort()) {
    const t = performance.now();
    const info = JSON.parse(api.inspect_recording(`/input/${name}`));
    if (info.problem) { console.log(`${name}: cannot convert: ${info.problem}`); continue; }
    const handles = Object.fromEntries(info.blocks.map((b) => [b.edf, fileHandle(`${conv}/${b.edf}`)]));
    let blocks;
    try {
      blocks = JSON.parse(api.convert_recording(`/input/${name}`, handles, "/converted", (s) => {
        const m = JSON.parse(s);
        if (m.msg) console.log(`  ${m.level} ${m.msg}`);
      }, info.name));
    } catch (err) {
      console.log(`${name}: conversion FAILED: ${process.env.DEBUG ? err.message : String(err.message).trim().split("\n").pop()}`);
      continue;
    } finally {
      for (const h of Object.values(handles)) h.close();
    }
    const wasm = py._module.HEAP8.buffer.byteLength;
    for (const b of blocks) for (const [n, text] of Object.entries(b.sidecars)) writeFileSync(`${conv}/${n}`, text);
    console.log(`${name}: ${blocks.length} block(s) converted in ${((performance.now() - t) / 1000).toFixed(1)} s, ` +
      `${blocks.reduce((a, b) => a + b.n_comments, 0)} comments; WebAssembly memory ${(wasm / 1e9).toFixed(2)} GB`);
    if (!convertOnly) for (const b of blocks) analyze(`/converted-edf/${b.edf}`, b.edf);
    if (direct) analyzeDirect(`/input/${name}`, info);
  }
}
// Each block of a vendor recording read directly, all bands per channel (one channel per
// call, as the page gives them out to its workers), then one pair of files per band.
function analyzeDirect(p, info) {
  const bands = cfgs ?? [cfg];
  mkdirSync(`${outDir}/direct`, { recursive: true });
  const post = () => {};
  for (const [k, b] of info.blocks.entries()) {
    const t = performance.now();
    const labels = JSON.parse(api.plan(p, JSON.stringify(bands[0]), k));
    const parts = bands.map(() => []);
    for (const l of labels) {
      JSON.parse(api.run_channels(p, JSON.stringify(bands), JSON.stringify([l]), post, scratch, processing, k))
        .forEach((part, i) => parts[i].push(part));
    }
    const out = bands.map((c, i) => JSON.parse(api.write_results(p, JSON.stringify(c), false, "/output", parts[i], processing, k)));
    const stem = b.edf.replace(/\.edf$/i, "");
    out.forEach((res, i) => {
      const tag = bands.length > 1 ? `_band${i + 1}` : "";
      writeFileSync(`${outDir}/direct/HFOEvents_${stem}${tag}.txt`, res.events);
      writeFileSync(`${outDir}/direct/HFOEvents_${stem}${tag}_summary.txt`, res.summary);
    });
    console.log(`${stem} direct: ${out.map((r) => r.n_events).join(" + ")} events, ${((performance.now() - t) / 1000).toFixed(1)} s`);
  }
}

// The pipeline as the page runs it (hfo_web.pipeline_*), on the folder EDF_DIR.
if (pipe) {
  const t = performance.now();
  py.FS.mkdirTree("/data");
  py.FS.mount(py.FS.filesystems.NODEFS, { root: edfDir }, "/data");
  const items = JSON.parse(api.pipeline_discover(JSON.stringify(["labchart", "neuralynx", ...(withEdf ? ["edf"] : [])])));
  const settings = { inputs: { edf: withEdf }, steps: { metadata: true, edf: false, detect: true },
    detect: { bands: bandCfgs ? JSON.parse(bandCfgs) : [cfg], processing: { max_whole_samples: 10_000_000 } } };
  const logs = {}, lines = [];
  const all = {};
  for (const it of items.filter((i) => i.kind)) {
    const c = JSON.parse(api.pipeline_check(it.path, it.kind));
    console.log(`check ${it.path}: ${c.error ?? c.blocks.map((b) => `${b.name} ${b.subject} ${b.duration_s} s`).join(", ")}`);
    const r = JSON.parse(api.pipeline_process(it.path, it.kind, JSON.stringify(settings),
      (m) => { const x = JSON.parse(m); if (x.step) lines.push({ type: "progress", recording: x.recording, text: x.step }); }, scratch));
    logs[it.path] = r.files.find((f) => f.path.endsWith("_log.jsonl"));
    for (const f of r.files) {
      all[f.path] = f.text;
    }
    console.log(`${it.path}: ${r.log.run.status}, ${r.files.length} files`);
  }
  const fin = JSON.parse(api.pipeline_finish(JSON.stringify(items), JSON.stringify(logs),
    JSON.stringify(settings), JSON.stringify(lines), new Date().toISOString(), "input"));
  Object.assign(all, fin.files);
  for (const [p, text] of Object.entries(all)) {
    mkdirSync(dirname(`${outDir}/pipeline/${p}`), { recursive: true });
    writeFileSync(`${outDir}/pipeline/${p}`, text);
  }
  console.log(`pipeline: ${JSON.stringify(fin.counts)}, ${((performance.now() - t) / 1000).toFixed(1)} s`);
}

if (scratch) for (const h of Object.values(scratch)) h.close();
