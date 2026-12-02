// Drive the real page in headless Chrome (Chrome DevTools Protocol): choose a folder (or
// files), go through the wizard (recordings, settings, analysis), wait for the end, print the page log.
// The results .zip goes to DOWNLOAD_DIR.
//
//   cd web && python3 build.py --self-host-pyodide && (cd dist && python3 -m http.server 8001 --bind 127.0.0.1) &
//   "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" --headless=new \
//       --remote-debugging-port=9333 --user-data-dir=/tmp/hfo-chrome about:blank &
//   node test/page.mjs DOWNLOAD_DIR FOLDER [--edf-out] [--max SECONDS] [--screenshots DIR] [--url http://127.0.0.1:8001/?workers=2]
//
// FOLDER is given to the folder chooser. Default settings; the page gives up after
// --max seconds (default 900); --screenshots DIR saves the page at each step. Give it copies made with `cp -X` (see README).

import WebSocket from "ws";

const args = process.argv.slice(2);
const opt = (name, def) => { const i = args.indexOf(name); return i < 0 ? def : args.splice(i, 2)[1]; };
const flag = (name) => { const i = args.indexOf(name); return i >= 0 && args.splice(i, 1).length > 0; };
const url = opt("--url", "http://127.0.0.1:8001/?workers=3");
flag("--folder");                               // accepted for compatibility
const edfOut = flag("--edf-out");
const selector = "#pickDir";
const maxSeconds = Number(opt("--max", "900"));
const shot = opt("--screenshots", "");         // folder: a PNG of the page at each step
const [downloads, ...files] = args;
const debug = "http://127.0.0.1:9333";
const json = async (u, o) => (await fetch(u, o)).json();
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

function connect(wsUrl) {
  const ws = new WebSocket(wsUrl, { maxPayload: 1 << 30 });
  let id = 0;
  const pending = new Map();
  ws.on("message", (m) => {
    const d = JSON.parse(m);
    if (d.id && pending.has(d.id)) { pending.get(d.id)(d); pending.delete(d.id); }
  });
  return new Promise((ok) => ws.on("open", () => ok((method, params = {}) =>
    new Promise((r) => { pending.set(++id, r); ws.send(JSON.stringify({ id, method, params })); }))));
}

const browser = await connect((await json(`${debug}/json/version`)).webSocketDebuggerUrl);
await browser("Browser.setDownloadBehavior", { behavior: "allow", downloadPath: downloads });
const page = await connect((await json(`${debug}/json/new?about:blank`, { method: "PUT" })).webSocketDebuggerUrl);
const value = async (expression) =>
  (await page("Runtime.evaluate", { expression, returnByValue: true, awaitPromise: true })).result?.result?.value;
await page("Page.enable");
await page("Page.navigate", { url });
for (let i = 0; i < 300 && !(await value("!!document.querySelector('#versions')?.textContent")); i++) await sleep(1000);
console.log(await value("document.querySelector('#versions').textContent"));

const t0 = Date.now();
const deadline = () => Date.now() - t0 > maxSeconds * 1000;
const fs = await import("node:fs");
async function snap(name) {
  if (!shot) return;
  const m = (await page("Page.getLayoutMetrics")).result.cssContentSize;
  await page("Emulation.setDeviceMetricsOverride", { width: 1000, height: Math.ceil(m.height), deviceScaleFactor: 1, mobile: false });
  const r = await page("Page.captureScreenshot", { format: "png", captureBeyondViewport: true });
  fs.mkdirSync(shot, { recursive: true });
  fs.writeFileSync(`${shot}/${name}.png`, Buffer.from(r.result.data, "base64"));
}
await snap("1-folder");
const root = (await page("DOM.getDocument")).result.root.nodeId;
const input = (await page("DOM.querySelector", { nodeId: root, selector })).result.nodeId;
await page("DOM.setFileInputFiles", { nodeId: input, files });
await sleep(300); await snap("2a-reading");
const visible = (panel) => value(`!document.querySelector('[data-panel="${panel}"]').hidden`);
const table = (id) => value(`[...document.querySelectorAll('#${id} tbody tr')].map((r) => [...r.children].map((c) => c.textContent).join(' | ')).join('\\n')`);
while (!deadline() && !(await value("!document.querySelector('#toSettings').disabled"))) await sleep(500);
console.log("recordings:\n" + await table("recordings"));
console.log(await value("document.querySelector('#estimate').textContent + ' — ' + document.querySelector('#estimateNote').textContent"));
await snap("2-recordings");
await value("document.querySelector('#toSettings').click()");
await snap("3-settings");
await value("document.querySelector('#go').click()");
let snapped = false;
while (!deadline() && !(await visible("results")) && !/Stopped|Cancelled/.test(await value("document.querySelector('#working').textContent"))) {
  if (!snapped && await visible("analysis")) { await snap("4-detection"); snapped = true; }
  await sleep(250);
}
console.log(await value("document.querySelector('#doneTitle').textContent + ' — ' + document.querySelector('#doneNote').textContent"));
console.log("results:\n" + await table("results"));
console.log("log:\n" + await value("document.querySelector('#log').textContent"));
console.log("steps:", await value("[...document.querySelectorAll('.stepper li')].map((b) => b.dataset.step + '=' + b.dataset.state + ' ' + b.querySelector('em').textContent).join(' | ')"));
await snap("5-results");
console.log(`run: ${Math.round((Date.now() - t0) / 1000)} s${deadline() ? " (time limit reached)" : ""}`);
if (edfOut) {                                   // the optional EDF step, into a folder of the private disk
  await value(`(window.showDirectoryPicker = async () => (await navigator.storage.getDirectory()).getDirectoryHandle("page-test-out", { create: true }),
    document.querySelector('#toEdf').click(), true)`);
  console.log("EDF step: " + await value("document.querySelector('#edfSize').textContent"));
  await snap("6-edf");
  await value("document.querySelector('#saveEdf').click()");
  while (!deadline() && !/Saved|saved|Stopped/.test(await value("document.querySelector('#edfState').textContent"))) await sleep(500);
  console.log("EDF: " + await value("document.querySelector('#edfState').textContent") + "\n" + await table("edfTable"));
  await snap("6-edf-done");
}
if (edfOut) console.log("output folder:\n" + await value(`(async () => {
  const lines = [], walk = async (d, pre) => { for await (const [n, h] of d.entries())
    h.kind === "file" ? lines.push(pre + n + "  " + (await h.getFile()).size) : await walk(h, pre + n + "/"); };
  const root = await navigator.storage.getDirectory(); await walk(await root.getDirectoryHandle("page-test-out"), "");
  const left = []; for await (const n of root.keys()) if (n.startsWith("hfo-edf-")) left.push(n);
  return lines.sort().join("\\n") + "\\nleft on the private disk: " + (left.join(", ") || "none"); })()`));
await sleep(5000); // last downloads
process.exit(0);
