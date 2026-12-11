// The real-science viewer (sci.js) in a real browser: a molecule and a protein in 3Dmol.js,
// an organ from BodyParts3D in three.js (tap a part, it is named), a circuit in CircuitJS
// and exact maths in KaTeX. Chromium here has no network, so the data is fetched by Node
// (PubChem, the PDB) and handed to the page; the viewers themselves are real.
// Run: node --experimental-websocket test/sci.mjs [screenshot dir]
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { launch, pageUrl, sleep } from "./cdp.mjs";

const sdf = await (await fetch("https://pubchem.ncbi.nlm.nih.gov/rest/pug/compound/cid/2244/SDF?record_type=3d")).text();
const cif = await (await fetch("https://files.rcsb.org/download/1BNA.cif")).text();
const glb = readFileSync(new URL("../public/anatomy/heart.glb", import.meta.url)).toString("base64");

const b = await launch({ port: 9391, shots: process.argv[2] });
const { send, js, shot, errors } = b;
async function waitFor(expr, what, ms = 30000) {
  const end = Date.now() + ms;
  for (;;) {
    const v = await js(expr);
    if (v) return v;
    if (Date.now() > end) throw new Error("timed out waiting for " + what);
    await sleep(250);
  }
}

try {
  await send("Runtime.enable");
  await send("Page.enable");
  await send("Emulation.setDeviceMetricsOverride", { width: 1280, height: 800, deviceScaleFactor: 1, mobile: false });
  await send("Page.navigate", { url: pageUrl });
  await waitFor("window.Sci && window.katex", "the page");
  await js(`(() => {
    const bytes = Uint8Array.from(atob(${JSON.stringify(glb)}), (c) => c.charCodeAt(0));
    const heart = URL.createObjectURL(new Blob([bytes], { type: "model/gltf-binary" }));
    const json = (d) => Promise.resolve(new Response(JSON.stringify(d), { headers: { "Content-Type": "application/json" } }));
    const real = window.fetch;
    window.__asked = [];
    window.fetch = (input, opts = {}) => {
      const url = typeof input === "string" ? input : input.url || String(input);
      window.__asked.push(url);
      if (url.includes("api/sci/molecule")) return json({ sdf: ${JSON.stringify(sdf)}, title: "Aspirin", formula: "C9H8O4", weight: "180.16", iupac: "2-acetyloxybenzoic acid", source: "PubChem CID 2244 (3D conformer)" });
      if (url.includes("api/sci/protein")) return json({ id: "1BNA", name: "DNA", title: "STRUCTURE OF A B-DNA DODECAMER", source: "RCSB Protein Data Bank, entry 1BNA (CC0)" });
      if (url.includes("files.rcsb.org/download/1BNA.cif")) return Promise.resolve(new Response(${JSON.stringify(cif)}));
      if (url.includes("api/sci/anatomy")) return json({ id: "heart", name: "heart", file: heart, parts: 40, source: "BodyParts3D, © The Database Center for Life Science licensed under CC Attribution 4.0 International" });
      if (url.includes("api/sci/circuit")) return json({ circuit: "$ 1 0.000005 10.2 50 5 43 5e-11\\nr 96 96 160 96 0 100\\n", source: "CircuitJS by Paul Falstad and Iain Sharp (GPL-2.0)" });
      if (url.includes("api/sci/simulate")) return json({ html: "<!DOCTYPE html><html><head></head><body><canvas id=c></canvas><script>document.title = 'sim ok'</script></body></html>", topic: "electric circuit", cached: true });
      if (url.includes("api/sci/math")) return json({ task: "integrate", problem: "\\\\int x^{2} \\\\sin{\\\\left(x \\\\right)}\\\\, dx", result: "- x^{2} \\\\cos{\\\\left(x \\\\right)} + 2 x \\\\sin{\\\\left(x \\\\right)} + 2 \\\\cos{\\\\left(x \\\\right)}", text: "-x**2*cos(x) + 2*x*sin(x) + 2*cos(x)", checked: true, source: "Worked out exactly with SymPy" });
      return real(input, opts);
    };
  })(); 1`);

  console.log("a molecule");
  await js("Sci.open({ kind: 'molecule3d', payload: 'aspirin' }); 1");
  await waitFor("!!(document.querySelector('#sci-body canvas') && window.$3Dmol)", "the molecule viewer");
  assert.equal(await js("document.getElementById('sci-title').textContent"), "Aspirin");
  assert.match(await js("document.getElementById('sci-source').textContent"), /PubChem CID 2244/);
  await sleep(800);
  await shot("sci-molecule");

  console.log("a protein / DNA");
  await js("Sci.open({ kind: 'protein', payload: 'DNA' }); 1");
  await waitFor("!!(document.getElementById('sci-sub').textContent.includes('1BNA') && document.querySelector('#sci-body canvas'))", "the protein viewer");
  await sleep(800);
  await shot("sci-protein");

  console.log("an organ, and tapping a part names it");
  await js("Sci.open({ kind: 'anatomy', payload: 'heart' }); 1");
  await waitFor("!!(document.querySelector('.sci-canvas.dark canvas') && document.getElementById('sci-sub').textContent.includes('40 named parts'))", "the heart");
  await sleep(1500);
  const [cx, cy] = await js("(() => { const r = document.querySelector('.sci-canvas.dark canvas').getBoundingClientRect(); return [r.x + r.width / 2, r.y + r.height / 2]; })()");
  for (const type of ["mousePressed", "mouseReleased"]) await send("Input.dispatchMouseEvent", { type, x: cx, y: cy, button: "left", buttons: type === "mousePressed" ? 1 : 0, clickCount: 1 });
  await waitFor("!document.querySelector('.sci-label').hidden && document.querySelector('.sci-label').textContent.length > 2", "a part's name");
  console.log("  tapped:", await js("document.querySelector('.sci-label').textContent"));
  assert.match(await js("document.getElementById('sci-source').textContent"), /BodyParts3D.*CC Attribution 4\.0/);
  await shot("sci-heart");

  console.log("a circuit");
  await js("Sci.open({ kind: 'circuit', payload: '9 V battery and a resistor' }); 1");
  await waitFor("!!document.querySelector('.sci-frame')", "the simulator frame");
  assert.match(await js("document.querySelector('.sci-frame').src"), /^https:\/\/www\.falstad\.com\/circuit\/circuitjs\.html\?running=true&cct=%24%201/);

  console.log("a live simulation");
  await js("Sci.open({ kind: 'simulate', payload: 'electric circuit' }); 1");
  await waitFor("!!document.querySelector('.sci-frame[srcdoc]')", "the simulation frame");
  assert.equal(await js("document.querySelector('.sci-frame').getAttribute('sandbox')"), "allow-scripts", "locked off from the board");
  assert.match(await js("document.getElementById('sci-source').textContent"), /Made by AI/);
  assert.deepEqual(await js("[...document.querySelectorAll('#sci-tools button')].map(b => b.textContent)"), ["Make a new one", "Ask Liza about it"]);

  console.log("exact maths");
  await js("Sci.open({ kind: 'exact', payload: 'integrate x^2 sin x dx' }); 1");
  await waitFor("document.querySelectorAll('.sci-eq .katex').length === 3", "the worked-out answer");
  assert.match(await js("document.querySelector('.sci-ok').textContent"), /Checked/);
  await shot("sci-math");
  await js("document.getElementById('sci-close').click(); 1");
  assert.equal(await js("document.getElementById('sci').hidden"), true);

  assert.deepEqual(errors.filter((e) => !/Failed to load resource|ERR_|falstad/.test(e)), [], "no errors in the page");
  console.log("sci: all checks pass");
} finally {
  b.close();
}
