// Page logic: the pipeline in the browser, as a wizard — folder, recordings (found and their
// headers read, nothing analyzed), HFO detection settings, analysis (each recording in a worker:
// hfo_pipeline tables + detection), results (one .zip with the same files as `hfo-pipeline run`).

const $ = (s) => document.querySelector(s);
const form = $("#cfg");

// ---- workers ----------------------------------------------------------------------------
// Each Engine is one worker with its own Python. engines[0] always runs (it also reads the
// file headers); more are started when a file is analyzed. Cancelling terminates them all
// (Python cannot be interrupted) and starts engines[0] again.
class Engine {
  constructor(clean = false) {
    this.pending = new Map();
    this.nextId = 1;
    this.worker = new Worker("worker.js", { type: "module" });
    this.worker.onerror = (e) => { e.preventDefault(); fail(e.message || "the analysis engine could not start"); };
    this.worker.onmessage = ({ data }) => {
      const p = this.pending.get(data.id);
      if (!p) return;
      if (data.log) return p.onLog?.(data.log);
      this.pending.delete(data.id);
      data.error ? p.reject(new Error(data.error)) : p.resolve(data.result);
    };
    this.ready = this.call("init", { clean });
  }
  call(type, payload = {}, onLog) {
    const id = this.nextId++;
    return new Promise((resolve, reject) => {
      this.pending.set(id, { resolve, reject, onLog });
      this.worker.postMessage({ type, id, ...payload });
    });
  }
  stop() {
    this.worker.terminate();
    for (const p of this.pending.values()) p.reject(new Error("cancelled"));
    this.pending.clear();
  }
}
let engines = [];
const call = (type, payload, onLog) => engines[0].call(type, payload, onLog);
function startEngines() {
  engines = [new Engine(true)];
  return engines[0].ready;
}
async function useEngines(k) {
  while (engines.length < k) engines.push(new Engine());
  await Promise.all(engines.slice(0, k).map((e) => e.ready));
  return engines.slice(0, k);
}

// ---- default settings (config dict, same keys as the YAML configuration of hfo-detect) ----
// Common settings, then one row per band; each enabled band is a separate analysis with its
// own two output files. Not in the form, always used: duplicate channel names as HFOApp
// (only the first is analyzed), HFOApp's header values, header with the parameters used.
const HEADER_DEFAULTS = { onset: 3, inclusion: 5, cycles: 3, baseline: "5 s" };
const DEFAULTS = {
  detector: "hfoapp_hilbert", bp_type: "fir", epoch: 600,
  notch: { enabled: false, freq: 60, type: "fir", bandwidth: 4 },
  channels: "all", duplicate_labels: "hfoapp",
};
const DEFAULT_BANDS = [
  { enabled: true, name: "HFO", freq: [100, 250], event_type: "ripple",
    z_thresh: 2, peak_thresh: 2, nocycle_thresh: 4, sd_thresh: 5, min_dur_ms: 10 },
  { enabled: true, name: "pHFO", freq: [250, 800], event_type: "fastripple",
    z_thresh: 3, peak_thresh: 3, nocycle_thresh: 4, sd_thresh: 5, min_dur_ms: 10 },
];
const DETECTOR_PARAMS = {
  hfoapp_hilbert: ["z_thresh", "peak_thresh", "nocycle_thresh"],
  ripplelab_hilbert: ["sd_thresh", "min_dur_ms"],
};
const EVENT_TYPES = ["gamma", "ripple", "fastripple", "ultrafast", "spike"];

// ---- form <-> config ------------------------------------------------------------------
const f = (name) => form.elements[name];
function number(input, what) {
  const v = input.value.trim();
  if (v === "" || !Number.isFinite(Number(v))) throw new Error(`${what} is not a number`);
  return Number(v);
}
const num = (name) => number(f(name), `“${f(name).closest("label").firstChild.textContent.trim()}”`);
let channelChoice = "all"; // "all" or list of labels

function bandRow(b) {
  const keyed = (e, key) => { e.dataset.key = key; return e; };
  const input = (key, value, type = "number") => keyed(el("input", { type, step: "any", value }), key);
  const cell = (child, det) => { const td = el("td", {}, [child]); if (det) td.dataset.det = det; return td; };
  const type = keyed(el("select", {}, EVENT_TYPES.map((t) => el("option", { value: t, textContent: t }))), "event_type");
  type.value = b.event_type;
  const cells = [cell(keyed(el("input", { type: "checkbox", checked: b.enabled }), "enabled")),
    cell(input("name", b.name, "text")), cell(input("lo", b.freq[0])), cell(input("hi", b.freq[1])), cell(type)];
  for (const [det, keys] of Object.entries(DETECTOR_PARAMS)) for (const k of keys) cells.push(cell(input(k, b[k]), det));
  return el("tr", {}, cells);
}

function setForm() {
  f("detector").value = DEFAULTS.detector;
  f("bp_type").value = DEFAULTS.bp_type;
  f("epoch_mode").value = DEFAULTS.epoch === "whole" ? "whole" : "sec";
  f("epoch_sec").value = DEFAULTS.epoch === "whole" ? "" : DEFAULTS.epoch;
  f("notch").checked = DEFAULTS.notch.enabled;
  f("notch_freq").value = DEFAULTS.notch.freq;
  f("notch_bw").value = DEFAULTS.notch.bandwidth;
  f("notch_type").value = DEFAULTS.notch.type;
  $("#bands tbody").replaceChildren(...DEFAULT_BANDS.map(bandRow));
  channelChoice = DEFAULTS.channels;
  renderChannels();
  syncForm();
}

// One config dict per enabled band: [{name, freq, cfg}]
function getConfigs() {
  const det = f("detector").value;
  const epoch = f("epoch_mode").value === "whole" ? "whole" : num("epoch_sec");
  const common = {
    detector: det,
    notch: { enabled: f("notch").checked, freq: num("notch_freq"), type: f("notch_type").value, bandwidth: num("notch_bw") },
    channels: readChannels(), duplicate_labels: DEFAULTS.duplicate_labels, header: HEADER_DEFAULTS,
  };
  const bands = [];
  for (const row of $("#bands tbody").rows) {
    const get = (k) => row.querySelector(`[data-key="${k}"]`);
    if (!get("enabled").checked) continue;
    const name = get("name").value.trim().replace(/[^A-Za-z0-9-]+/g, "-");
    if (!name) throw new Error("Each band needs a name");
    if (bands.some((b) => b.name === name)) throw new Error(`Two bands are called “${name}”`);
    const lo = number(get("lo"), `${name}: low frequency`), hi = number(get("hi"), `${name}: high frequency`);
    if (!(lo < hi)) throw new Error(`${name}: the low frequency must be below the high one`);
    const params = { epoch };
    for (const k of DETECTOR_PARAMS[det]) params[k] = number(get(k), `${name}: ${k}`);
    bands.push({ name, freq: [lo, hi], cfg: {
      ...common, event_type: get("event_type").value,
      bandpass: { freq: [lo, hi], type: f("bp_type").value }, params } });
  }
  if (!bands.length) throw new Error("Select at least one band");
  return bands;
}

function syncForm() {
  const det = f("detector").value;
  form.querySelectorAll("[data-det]").forEach((el) => (el.hidden = el.dataset.det !== det));
  $(".epoch-sec").hidden = f("epoch_mode").value !== "sec";
  for (const n of ["notch_freq", "notch_bw", "notch_type"]) f(n).disabled = !f("notch").checked;
}
form.addEventListener("change", syncForm);


// ---- channels (labels found in the recordings) ----------------------------------------------
function allLabels() {
  const seen = [];
  for (const c of Object.values(checks)) for (const b of c.blocks ?? []) for (const l of b.channels) if (!seen.includes(l)) seen.push(l);
  return seen;
}
function renderChannels() {
  const labels = allLabels(), box = $("#channels");
  if (!labels.length) { box.innerHTML = "<em>All channels.</em>"; return; }
  const chosen = channelChoice === "all" ? labels : channelChoice;
  box.innerHTML = "";
  box.append(el("label", {}, [el("input", { type: "checkbox", id: "chAll" }), "all"]));
  for (const l of labels) box.append(el("label", {}, [el("input", { type: "checkbox", value: l, checked: chosen.includes(l) }), l]));
  const boxes = () => [...box.querySelectorAll("input[value]")];
  const syncAll = () => ($("#chAll").checked = boxes().every((b) => b.checked));
  $("#chAll").addEventListener("change", (e) => boxes().forEach((b) => (b.checked = e.target.checked)));
  boxes().forEach((b) => b.addEventListener("change", syncAll));
  syncAll();
}
function readChannels() {
  const boxes = [...$("#channels").querySelectorAll("input[value]")];
  if (!boxes.length) return channelChoice;
  const on = boxes.filter((b) => b.checked).map((b) => b.value);
  if (!on.length) throw new Error("Select at least one channel");
  return on.length === boxes.length ? "all" : on;
}

// ---- helpers --------------------------------------------------------------------------------
// Waiting states show a spinner and say what is happening (a disabled button alone does not).
const spinner = () => el("span", { className: "spinner", ariaHidden: "true" });
function label(node, text, busy = false) { node.replaceChildren(...(busy ? [spinner()] : []), text); }
function el(tag, props = {}, children = []) { const e = Object.assign(document.createElement(tag), props); e.append(...children); return e; }
const size = (b) => (b > 1e9 ? `${(b / 1e9).toFixed(2)} GB` : `${(b / 1e6).toFixed(1)} MB`);
const hms = (s) => { const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60);
  return h ? `${h} h ${m} min` : m ? `${m} min ${Math.round(s % 60)} s` : `${Math.round(s)} s`; };
const mmss = (s) => (s >= 3600 ? `${Math.floor(s / 3600)} h ${Math.round((s % 3600) / 60)} min` : s >= 60 ? `${Math.round(s / 60)} min` : `${Math.round(s)} s`);
const KINDS = { labchart: "LabChart", neuralynx: "Neuralynx", edf: "EDF" };
const logBox = $("#log");
function log(line) { logBox.textContent += `${line}\n`; }

// ---- wizard -----------------------------------------------------------------------------------
const STEPS = ["folder", "recordings", "settings", "analysis", "results", "edf"];
const stepText = { edf: "optional" };
function show(step) {
  for (const p of document.querySelectorAll("[data-panel]")) p.hidden = p.dataset.panel !== step;
  const k = STEPS.indexOf(step);
  STEPS.forEach((s, i) => {
    const li = document.querySelector(`.stepper li[data-step="${s}"]`);
    li.dataset.state = i < k ? "done" : i === k ? "current" : "";
    li.querySelector("em").textContent = i <= k || s === "edf" ? (stepText[s] ?? "") : "";
  });
  refresh();
}
function note(step, text) { stepText[step] = text; const li = document.querySelector(`.stepper li[data-step="${step}"] em`); if (li) li.textContent = text; }
for (const b of document.querySelectorAll(".back")) b.onclick = () => show(b.dataset.to);

// ---- 1 · folder -------------------------------------------------------------------------------
let tree = [], items = [], checks = {}, folderName = "", channelHours = 0;
let ready = false, running = false, cancelled = false, reading = false;
async function readDir(dir, prefix = "", out = []) {          // File System Access API (Chrome, Edge)
  for await (const [name, h] of dir.entries()) {
    if (h.kind === "file") out.push({ path: prefix + name, file: await h.getFile() });
    else await readDir(h, `${prefix}${name}/`, out);
  }
  return out;
}
$("#choose").onclick = async () => {
  if (!("showDirectoryPicker" in window)) return $("#pickDir").click();
  let dir;
  try { dir = await window.showDirectoryPicker({ id: "hfo-in", mode: "read" }); } catch { return; /* cancelled */ }
  reading = true; refresh();
  try { setTree(await readDir(dir), dir.name); }
  catch (e) { alert(`The folder cannot be read: ${e.message}`); }
  finally { reading = false; refresh(); }
};
$("#pickDir").onchange = (e) => {
  const files = [...e.target.files];
  setTree(files.map((file) => ({ path: file.webkitRelativePath.split("/").slice(1).join("/"), file })),
    files[0]?.webkitRelativePath.split("/")[0] ?? "");
  e.target.value = "";
};
const formats = () => [...document.querySelectorAll('input[name="fmt"]:checked')].map((c) => c.value);
for (const c of document.querySelectorAll('input[name="fmt"]')) c.addEventListener("change", refresh);
$("#same").onclick = () => { items = []; checks = {}; show("recordings"); preview(); };
function setTree(entries, name) {
  tree = entries.filter((e) => e.path); folderName = name; items = []; checks = {}; stepText.edf = "optional";
  if (!tree.length) return show("folder");
  document.querySelectorAll(".chosen").forEach((c) => (c.textContent = `${folderName} — ${tree.length} files, ${size(tree.reduce((s, e) => s + e.file.size, 0))}`));
  note("folder", folderName);
  show("recordings");
  preview();
}
async function mountAll(pool) {
  const entries = tree.map(({ path, file }) => ({ path, file }));
  await Promise.all(pool.map((e) => e.call("mountTree", { entries })));
}

// ---- 2 · recordings (found, headers read, nothing analyzed) -------------------------------------
const SECONDS_PER_CHANNEL_HOUR_AND_BAND = 7;
function setStatus(td, text, cls = "", fraction = null) {
  td.className = `status ${cls}`;
  const busy = cls === "busy";
  td.replaceChildren(el("span", {}, [...(busy ? [spinner()] : []), text]));
  if (fraction !== null) td.append(el("span", { className: "progress" }, [el("span", { style: `width:${Math.round(fraction * 100)}%` })]));
}
function nameCell(it) { return el("td", {}, [el("span", { textContent: it.path || folderName }), el("small", { textContent: it.meta ?? KINDS[it.kind] })]); }
function subjectsOf(c) { return [...new Set((c?.blocks ?? []).map((b) => b.subject))]; }
async function preview() {
  if (!ready) return;                                   // started again when the engine is ready
  running = true; refresh();
  $("#recordings tbody").replaceChildren(); $("#ignored").hidden = true;
  label($("#estimate"), "Looking for recordings…", true); $("#estimateNote").textContent = "";
  try {
    await mountAll([engines[0]]);
    items = await call("discover", { formats: formats() });
    const recs = items.filter((i) => i.kind), skipped = items.filter((i) => !i.kind);
    for (const it of recs) {
      it.status = el("td", { className: "status" });
      it.cells = [el("td"), el("td")];
      it.tr = el("tr", {}, [nameCell(it), ...it.cells, it.status]);
      setStatus(it.status, "waiting", "wait");
    }
    $("#recordings tbody").replaceChildren(...recs.map((it) => it.tr));
    $("#ignored").hidden = !skipped.length;
    $("#ignored summary").textContent = `${skipped.length} other file${skipped.length === 1 ? "" : "s"} skipped (why)`;
    $("#ignored ul").replaceChildren(...skipped.map((i) => el("li", { textContent: `${i.path} — ${i.reason}` })));
    channelHours = 0;
    let k = 0;
    for (const it of recs) {
      $("#estimateNote").textContent = `reading recording ${++k} of ${recs.length}`;
      setStatus(it.status, "reading the header…", "busy");
      const c = checks[it.path] = await call("check", { path: it.path, kind: it.kind });
      if (c.error) { setStatus(it.status, `cannot be read: ${c.error}`, "err"); continue; }
      const subjects = subjectsOf(c);
      const chans = [...new Set(c.blocks.map((b) => b.channels.length))].join("/");
      const comm = c.blocks.reduce((t, b) => t + b.n_comments, 0) / subjects.length;
      it.meta = `${KINDS[it.kind]} · ${chans} channels · ${comm} comment${comm === 1 ? "" : "s"}`;
      it.tr.firstChild.replaceWith(nameCell(it));
      it.cells[0].textContent = subjects.join(", ");
      it.cells[1].textContent = hms(Math.max(...subjects.map((s) => c.blocks.filter((b) => b.subject === s).reduce((t, b) => t + b.duration_s, 0))));
      setStatus(it.status, "ready", "ok");
      for (const b of c.blocks) channelHours += b.duration_s / 3600 * b.channels.length;
    }
    const n = recs.filter((it) => !checks[it.path]?.error).length;
    note("recordings", `${n} found` + (skipped.length ? `, ${skipped.length} skipped` : ""));
    $("#estimate").textContent = n ? `${n} recording${n === 1 ? "" : "s"}` : "No recordings";
    $("#estimateNote").textContent = n ? `detection ${estimate()} on this computer` : "in this folder";
    renderChannels();
  } catch (e) {
    $("#estimate").textContent = "Cannot read the folder"; $("#estimateNote").textContent = e.message;
  } finally { running = false; refresh(); }
}
function readable() { return items.filter((i) => i.kind && !checks[i.path]?.error); }
function estimate() {
  let bands = 2;
  try { bands = getConfigs().length; } catch { /* form being edited */ }
  const t = channelHours * bands * SECONDS_PER_CHANNEL_HOUR_AND_BAND / workerCount(readable().length);
  return t < 60 ? "< 1 min" : `≈ ${mmss(t)}`;
}

// ---- 3 · settings -------------------------------------------------------------------------------
$("#toSettings").onclick = () => { $("#estimate2").textContent = estimate(); show("settings"); };
form.addEventListener("input", () => { $("#estimate2").textContent = estimate(); });
$("#reset").onclick = () => { channelChoice = "all"; setForm(); renderChannels(); $("#estimate2").textContent = estimate(); };

// ---- 4 · analysis -------------------------------------------------------------------------------
const MAX_WORKERS = Number(new URLSearchParams(location.search).get("workers")) || 4;
function workerCount(n) {
  const memory = Math.max(1, Math.floor((navigator.deviceMemory || 8) * 0.6 / 2));
  return Math.max(1, Math.min(MAX_WORKERS, (navigator.hardwareConcurrency || 2) - 1, Math.max(1, n), memory));
}
function settingsFromForm() {
  const bands = getConfigs();
  return { bands, values: { inputs: { edf: formats().includes("edf") }, steps: { metadata: true, edf: false, detect: true },
    detect: { bands: bands.map((b) => ({ name: b.name, ...b.cfg })), processing: { max_whole_samples: 10_000_000 } } } };
}

// The results .zip is written by the first worker onto the browser's private disk, one
// recording at a time (a large run gives GBs of text: it must not stay in memory), and
// downloaded from there.
let zipDir = null, zipName = "hifo_results.zip";    // hifo_<input folder>_<date>_<time>_results.zip
async function download() {
  if (!zipDir) return;
  const root = await navigator.storage.getDirectory();
  const file = await (await (await root.getDirectoryHandle(zipDir)).getFileHandle("hfo-results.zip")).getFile();
  const a = el("a", { href: URL.createObjectURL(file), download: zipName });
  a.click(); setTimeout(() => URL.revokeObjectURL(a.href), 60_000);
}
$("#download").onclick = download;

$("#go").onclick = async () => {
  let st;
  try { st = settingsFromForm(); } catch (e) { return alert(e.message); }
  const recs = readable();
  note("settings", st.bands.map((b) => b.name).join(", "));
  show("analysis");
  label($("#working"), "Starting the detection…", true); $("#workingNote").textContent = "";
  running = true; cancelled = false; refresh();
  logBox.textContent = ""; zipDir = null;
  const lock = await navigator.wakeLock?.request("screen").catch(() => null);
  const t0 = performance.now(), started = new Date().toISOString(), progress = [], logs = {};
  for (const it of recs) { it.pstatus = el("td", { className: "status" }); setStatus(it.pstatus, "in queue", "wait"); it.log = null; }
  $("#progress tbody").replaceChildren(...recs.map((it) => el("tr", {}, [nameCell(it), el("td", { textContent: subjectsOf(checks[it.path]).join(", ") }), it.pstatus])));
  try {
    const want = workerCount(recs.length);
    if (engines.length < want) $("#workingNote").textContent = `preparing ${want} parallel workers (a few seconds)`;
    const pool = await useEngines(want);
    await call("zipStart");
    let zipping = Promise.resolve();                         // appends in order, by the first worker
    const addToZip = (files) => (zipping = zipping.then(() => call("zipAdd", { files })));
    label($("#working"), "Detecting HFOs…", true);
    await mountAll(pool);
    $("#workingNote").textContent = `${recs.length} recording${recs.length === 1 ? "" : "s"}, ${pool.length} at a time · about ${estimate().replace("≈ ", "")}`;
    const queue = [...recs];
    let done = 0;
    note("analysis", `0/${recs.length}`);
    await Promise.all(pool.map(async (engine) => {
      while (queue.length && !cancelled) {
        const it = queue.shift();
        const channels = (checks[it.path]?.blocks ?? []).reduce((t, b) => t + b.channels.length, 0) * st.bands.length || 1;
        let k = 0;
        setStatus(it.pstatus, "reading the recording…", "busy", 0);
        const r = await engine.call("process", { path: it.path, kind: it.kind, settings: st.values }, (m) => {
          if (m.step) progress.push({ type: "progress", time: new Date().toISOString(), recording: m.recording, text: m.step });
          if (m.step === "detect started") setStatus(it.pstatus, "detecting HFOs…", "busy", 0);
          else if (/: \d+ events$/.test(m.msg ?? "")) { const fr = Math.min(0.99, ++k / channels); setStatus(it.pstatus, `detecting HFOs… ${Math.floor(fr * 100)}%`, "busy", fr); }
        });
        const files = {};
        for (const f of r.files) files[f.path] = f.text;
        addToZip(files);
        it.log = r.log;
        logs[it.path] = r.files.find((f) => f.path.endsWith("_log.jsonl"));
        const run = r.log.run, ok = run.status === "processed";
        setStatus(it.pstatus, ok ? "✓ done" : `✗ ${run.error}`, ok ? "ok" : "err");
        log(`${ok ? "✓" : "✗"} ${it.path} (${run.seconds} s)${ok ? "" : ": " + run.error}`);
        for (const w of run.warnings ?? []) log(`    ${w}`);
        ++done;
        note("analysis", `${done}/${recs.length}`);
      }
    }));
    if (cancelled) throw new Error("cancelled");
    label($("#working"), "Writing the result tables and the .zip…", true);
    const fin = await call("finish", { items: items.map(({ path, kind, reason }) => ({ path, kind, reason })),
      logs, settings: st.values, progress, started, inputName: folderName });
    addToZip(fin.files);
    await zipping;
    zipDir = await call("zipFinish");
    const reportName = Object.keys(fin.files).find((f) => f.endsWith("_report.tsv"));
    zipName = "hifo_" + reportName.replace(/_report\.tsv$/, "_results.zip");    // the run's name, and which program made it
    showResults(recs, st, fin.counts, (performance.now() - t0) / 1000, reportName);
    download();
  } catch (e) {
    $("#working").textContent = cancelled ? "Cancelled" : "Stopped";
    $("#workingNote").textContent = cancelled ? "" : e.message;
    log(cancelled ? "Cancelled." : `ERROR ${e.message}`);
  } finally { lock?.release(); running = false; refresh(); }
};

// ---- 5 · results -------------------------------------------------------------------------------
function showResults(recs, st, counts, secs, reportName) {
  const ok = counts.processed ?? 0, failed = counts.failed ?? 0, skipped = counts.ignored ?? 0;
  $("#doneTitle").textContent = `${ok} recording${ok === 1 ? "" : "s"} analyzed` + (failed ? `, ${failed} failed` : "");
  $("#doneNote").textContent = `in ${mmss(secs)}` + (skipped ? ` · ${skipped} other file${skipped === 1 ? "" : "s"} skipped` : "") +
    ` · ${zipName} downloaded: start with ${reportName}`;
  const bands = st.bands.map((b) => b.name);
  $("#results thead").replaceChildren(el("tr", {}, [el("th", { textContent: "Recording" }), el("th", { textContent: "Subject" }),
    ...bands.map((b) => el("th", { className: "num", textContent: `${b} events` })), el("th", { textContent: "Status" })]));
  const rows = [];
  for (const it of recs) {
    const lg = it.log, okRec = lg?.run.status === "processed";
    const blocks = okRec ? lg.blocks : [{ subject: subjectsOf(checks[it.path]).join(", ") }];
    blocks.forEach((b, i) => rows.push(el("tr", {}, [
      i === 0 ? nameCell(it) : el("td"),
      el("td", { textContent: b.subject }),
      ...bands.map((n) => el("td", { className: "num", textContent: okRec ? (b.hfo?.[n]?.events ?? 0) : "" })),
      el("td", { className: `status ${okRec ? "ok" : "err"}`, textContent: okRec ? "✓" : `✗ ${lg?.run.error ?? "not run"}` })])));
  }
  $("#results tbody").replaceChildren(...rows);
  note("results", "downloaded (.zip)");
  show("results");
}
$("#again").onclick = () => setTree([], "");

// ---- 6 · EDF copies (optional) -------------------------------------------------------------------
// As large as the recordings: written by the workers onto the private disk, then streamed into
// a folder the user chooses (File System Access API: Chrome, Edge), with the results' subfolders.
const canWriteFolder = "showDirectoryPicker" in window;
const gb = (b) => (b >= 1e9 ? `${(b / 1e9).toFixed(1)} GB` : `${Math.max(1, Math.round(b / 1e6))} MB`);
const edfBytes = (c) => (c?.blocks ?? []).reduce((t, b) => t + b.duration_s * (b.sampling_frequency ?? 0) * b.channels.length * 2, 0);
const edfItems = () => readable().filter((it) => it.kind !== "edf");          // an EDF input needs no copy
async function writeFile(dir, rel, file) {                  // a File streamed from disk, not read into memory
  const parts = rel.split("/");
  for (const part of parts.slice(0, -1)) dir = await dir.getDirectoryHandle(part, { create: true });
  await file.stream().pipeTo(await (await dir.getFileHandle(parts.at(-1), { create: true })).createWritable());
}
async function moveEdfs(r, out) {                            // private disk -> chosen folder
  const root = await navigator.storage.getDirectory();
  try {
    const dir = await root.getDirectoryHandle(r.edfDir);
    for (const name of r.files) await writeFile(out, `${r.folder}/${name}`, await (await dir.getFileHandle(name)).getFile());
  } finally { await root.removeEntry(r.edfDir, { recursive: true }).catch(() => {}); }
}
$("#toEdf").onclick = () => {
  const recs = edfItems();
  for (const it of recs) { it.estatus = el("td", { className: "status" }); setStatus(it.estatus, canWriteFolder ? "not saved" : "", "wait"); }
  $("#edfTable tbody").replaceChildren(...recs.map((it) => el("tr", {}, [nameCell(it),
    el("td", { textContent: subjectsOf(checks[it.path]).join(", ") }),
    el("td", { className: "num", textContent: gb(edfBytes(checks[it.path])) }), it.estatus])));
  $("#edfSize").textContent = `about ${gb(recs.reduce((t, it) => t + edfBytes(checks[it.path]), 0))} for ${recs.length} recording${recs.length === 1 ? "" : "s"}`;
  $("#edfNoFolder").hidden = canWriteFolder; $("#edfHint").hidden = !canWriteFolder;
  $("#edfState").textContent = ""; $("#edfNote").textContent = "";
  show("edf");
};
$("#saveEdf").onclick = async () => {
  let out;
  try { out = await window.showDirectoryPicker({ id: "hfo-edf", mode: "readwrite", startIn: "downloads" }); } catch { return; }
  const recs = edfItems();
  running = true; cancelled = false; refresh();
  label($("#edfState"), "Saving the EDF copies…", true); $("#edfNote").textContent = `into ${out.name}`;
  const lock = await navigator.wakeLock?.request("screen").catch(() => null);
  let done = 0, failed = 0;
  try {
    const pool = await useEngines(workerCount(recs.length));
    await mountAll(pool);
    const queue = [...recs];
    note("edf", `0/${recs.length}`);
    await Promise.all(pool.map(async (engine) => {
      while (queue.length && !cancelled) {
        const it = queue.shift();
        setStatus(it.estatus, "writing…", "busy", 0);
        try {
          const r = await engine.call("edf", { path: it.path, kind: it.kind }, (m) => {
            if (m.edf) setStatus(it.estatus, `writing… ${Math.floor(m.edf.fraction * 100)}%`, "busy", m.edf.fraction);
          });
          setStatus(it.estatus, "copying into the folder…", "busy");
          await moveEdfs(r, out);
          setStatus(it.estatus, `✓ ${r.files.length} file${r.files.length === 1 ? "" : "s"}`, "ok");
        } catch (e) {
          failed++; setStatus(it.estatus, `✗ ${e.message}`, "err"); log(`EDF ✗ ${it.path}: ${e.message}`);
        }
        note("edf", `${++done}/${recs.length}`);
      }
    }));
    $("#edfState").textContent = failed ? `${done - failed} saved, ${failed} failed` : "Saved";
    $("#edfNote").textContent = `into ${out.name}`;
  } catch (e) {
    $("#edfState").textContent = "Stopped"; $("#edfNote").textContent = e.message;
  } finally { lock?.release(); running = false; refresh(); }
};

// ---- buttons, start ----------------------------------------------------------------------------
function refresh() {
  const anyFormat = formats().length > 0;
  $("#choose").disabled = !ready || !anyFormat || reading;
  label($("#choose"), reading ? "Reading the folder…" : !ready ? "Preparing…" : "Choose a folder…", reading || !ready);
  $("#fmtNote").hidden = anyFormat;
  $("#same").hidden = !tree.length;
  $("#same").disabled = !ready || !anyFormat || running;
  $("#same").textContent = `Continue with “${folderName}”`;
  $("#toSettings").disabled = running || !readable().length;
  label($("#toSettings"), running ? "Reading the recordings…" : "Next: HFO criteria →", running);
  $("#go").disabled = !ready || running || !readable().length;
  $("#saveEdf").disabled = !ready || running || !canWriteFolder || !edfItems().length;
  for (const b of document.querySelectorAll("[data-panel=edf] .back, #toEdf, #again")) b.disabled = running;
  label($("#go"), !ready ? "Preparing…" : `Start detection (${readable().length} recording${readable().length === 1 ? "" : "s"})`, !ready);
}
$("#cancel").onclick = () => {
  if (!confirm("Stop the detection? The recordings being processed will have no results.")) return;
  cancelled = true; engines.forEach((e) => e.stop()); ready = false; refresh();
  engineStatus("Stopping, and restarting the analysis engine…", true);
  startEngines().then(() => { ready = true; refresh(); engineStatus(""); show("settings"); }).catch((e) => fail(e.message));
};
function engineStatus(text, busy = false) {
  const e = $("#engine"); label(e, text, busy); e.hidden = !text; e.classList.toggle("error", !busy && !!text);
}
function fail(msg) {
  // a page and its program from two versions (the site was being updated, or a stale cache): reload
  if (/page was updated|is not a zip file/.test(msg || ""))
    return engineStatus("The page was updated a moment ago: reload it (Cmd+Shift+R on a Mac, Ctrl+Shift+R on Windows).");
  engineStatus(`The analysis engine could not start: ${msg}. An internet connection is needed the first time.`);
}

setForm();
show("folder");
engineStatus("Preparing the analysis engine… (about 40 MB the first time, then kept by the browser)", true);
if (location.protocol === "file:") { $("#fileWarning").hidden = false; engineStatus(""); }
else startEngines().then((v) => {
  ready = true; refresh(); engineStatus("");
  $("#versions").textContent = `Analysis engine: Pyodide ${v.pyodide} (Python ${v.python})`;
  if (tree.length && !items.length) preview();
}).catch((e) => fail(e.message));
