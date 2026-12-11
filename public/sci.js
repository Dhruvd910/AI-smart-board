// The real-science viewer (realsci.py): molecules and proteins in 3D (3Dmol.js), organs
// from BodyParts3D (three.js), live circuits (CircuitJS) and exact maths (SymPy, shown
// with KaTeX). One full-screen sheet; every view says where its data came from.
import * as THREE from "three";
import { GLTFLoader } from "three/addons/loaders/GLTFLoader.js";
import { OrbitControls } from "three/addons/controls/OrbitControls.js";

const $ = (id) => document.getElementById(id);
const KINDS = new Set(["molecule3d", "protein", "anatomy", "circuit", "exact", "simulate"]);
let stop = null; // tears down whatever the sheet shows now

async function call(method, url, body) {
  const r = await fetch(url, { method, credentials: "same-origin", headers: { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body) });
  const out = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(out.detail || "Something went wrong.");
  return out;
}

function sheet(title, sub = "") {
  close();
  $("sci-title").textContent = title;
  $("sci-sub").textContent = sub;
  $("sci-source").textContent = "";
  $("sci-tools").replaceChildren();
  $("sci-body").replaceChildren();
  $("sci-note").hidden = true;
  $("sci").hidden = false;
  return $("sci-body");
}
function close() {
  if (stop) stop();
  stop = null;
  $("sci").hidden = true;
}
function busy(text) {
  const p = document.createElement("div");
  p.className = "sci-busy";
  p.textContent = text;
  $("sci-body").replaceChildren(p);
}
function fail(err) { busy(err.message || "That didn't load. Try again."); }
function tool(label, run, on = false) {
  const b = document.createElement("button");
  b.textContent = label;
  b.className = on ? "on" : "";
  b.addEventListener("click", () => {
    $("sci-tools").querySelectorAll("button").forEach((x) => x.classList.toggle("on", x === b));
    run();
  });
  $("sci-tools").append(b);
}
function note(text) { $("sci-note").textContent = text; $("sci-note").hidden = !text; }

// ------------------------------------------------------------------ molecules and proteins
let mol3d = null;
function load3Dmol() {
  if (window.$3Dmol) return Promise.resolve();
  return mol3d || (mol3d = new Promise((resolve, reject) => {
    const s = document.createElement("script");
    s.src = "vendor/3dmol/3Dmol-min.js";
    s.onload = resolve;
    s.onerror = () => reject(new Error("The 3D viewer didn't load."));
    document.head.append(s);
  }));
}
async function viewer() {
  await load3Dmol();
  const box = document.createElement("div");
  box.className = "sci-canvas";
  $("sci-body").replaceChildren(box);
  const v = window.$3Dmol.createViewer(box, { backgroundColor: "white", antialias: true });
  const resize = () => { v.resize(); v.render(); };
  addEventListener("resize", resize);
  stop = () => { removeEventListener("resize", resize); v.clear(); };
  return v;
}

async function molecule(payload) {
  sheet(payload.replace(/^smiles:/, ""), "Molecule");
  busy("Finding the real structure…");
  try {
    const m = await call("GET", "api/sci/molecule?q=" + encodeURIComponent(payload));
    $("sci-title").textContent = m.title;
    $("sci-sub").textContent = [m.formula, m.weight && `${m.weight} g/mol`, m.iupac !== m.title && m.iupac].filter(Boolean).join(" · ");
    $("sci-source").textContent = "Source: " + m.source;
    const v = await viewer();
    v.addModel(m.sdf, "sdf");
    const styles = {
      "Ball and stick": { stick: { radius: 0.14 }, sphere: { scale: 0.28 } },
      "Space filling": { sphere: {} },
      "Sticks": { stick: {} },
    };
    const show = (k) => { v.setStyle({}, styles[k]); v.render(); };
    Object.keys(styles).forEach((k, i) => tool(k, () => show(k), i === 0));
    show("Ball and stick");
    v.zoomTo();
    v.spin("y", 0.6);
    note("Drag to turn it · pinch or scroll to zoom. Colours: carbon grey, oxygen red, nitrogen blue, hydrogen white.");
  } catch (err) { fail(err); }
}

async function protein(payload) {
  sheet(payload.split(";")[0], "Protein / nucleic acid");
  busy("Finding it in the Protein Data Bank…");
  try {
    const p = await call("GET", "api/sci/protein?q=" + encodeURIComponent(payload));
    $("sci-sub").textContent = `PDB ${p.id} · ${p.title.toLowerCase()}`;
    $("sci-source").textContent = "Source: " + p.source + " · viewer 3Dmol.js";
    busy("Downloading the structure…");
    const r = await fetch(`https://files.rcsb.org/download/${p.id}.cif`);
    if (!r.ok) throw new Error("The Protein Data Bank didn't answer. Try again.");
    const text = await r.text();
    const v = await viewer();
    v.addModel(text, "cif");
    const ligands = () => v.addStyle({ hetflag: true, not: { resn: ["HOH", "WAT"] } }, { stick: { radius: 0.22 } }); // haem, drugs; no water
    const styles = {
      "Ribbon": () => { v.setStyle({}, { cartoon: { color: "spectrum" } }); ligands(); },
      "Chains": () => { v.setStyle({}, { cartoon: { colorscheme: "chain" } }); ligands(); },
      "Atoms": () => v.setStyle({ not: { resn: ["HOH", "WAT"] } }, { sphere: { colorscheme: "Jmol" } }),
    };
    Object.keys(styles).forEach((k, i) => tool(k, () => { styles[k](); v.render(); }, i === 0));
    styles.Ribbon();
    v.zoomTo();
    v.render();
    note("Ribbon: the chain's path, blue at the start to red at the end. Drag to turn · pinch to zoom.");
  } catch (err) { fail(err); }
}

// ------------------------------------------------------------------ anatomy
async function anatomy(payload) {
  sheet("Anatomy", "Human body in 3D");
  busy("Loading the model…");
  try {
    const a = await call("GET", "api/sci/anatomy?q=" + encodeURIComponent(payload));
    $("sci-title").textContent = a.name.charAt(0).toUpperCase() + a.name.slice(1);
    $("sci-sub").textContent = `${a.parts} named parts · tap one to see its name`;
    $("sci-source").textContent = a.source;
    const box = document.createElement("div");
    box.className = "sci-canvas dark";
    $("sci-body").replaceChildren(box);
    const renderer = new THREE.WebGLRenderer({ antialias: true });
    renderer.setPixelRatio(Math.min(devicePixelRatio, 2));
    box.append(renderer.domElement);
    const scene = new THREE.Scene();
    scene.background = new THREE.Color("#12161d");
    const camera = new THREE.PerspectiveCamera(40, 1, 0.001, 100);
    scene.add(new THREE.HemisphereLight("#ffffff", "#40384a", 1.6));
    const sun = new THREE.DirectionalLight("#ffffff", 1.8);
    camera.add(sun);
    sun.position.set(0.5, 1, 1);
    scene.add(camera);
    const controls = new OrbitControls(camera, renderer.domElement);
    controls.enableDamping = true;
    const gltf = await new GLTFLoader().loadAsync(a.file);
    const model = gltf.scene;
    const meshes = [];
    model.traverse((o) => {
      if (!o.isMesh) return;
      o.geometry.computeVertexNormals(); // not stored in the file, to keep it small
      o.material = o.material.clone();
      o.material.side = THREE.DoubleSide;
      o.userData.part = (o.name || (o.parent && o.parent.name) || "").replace(/_/g, " "); // the loader swaps spaces for _
      meshes.push(o);
    });
    // BodyParts3D stands the body on z: turn it upright for three.js (y up), facing us.
    model.rotation.x = -Math.PI / 2;
    scene.add(model);
    const bounds = new THREE.Box3().setFromObject(model);
    const size = bounds.getSize(new THREE.Vector3()).length();
    const centre = bounds.getCenter(new THREE.Vector3());
    controls.target.copy(centre);
    camera.position.copy(centre).add(new THREE.Vector3(0, 0, size * 1.4));
    const fit = () => {
      const w = box.clientWidth, h = box.clientHeight;
      renderer.setSize(w, h, false);
      camera.aspect = w / h;
      camera.updateProjectionMatrix();
    };
    fit();
    addEventListener("resize", fit);
    let picked = null, alive = true;
    const label = document.createElement("div");
    label.className = "sci-label";
    label.hidden = true;
    box.append(label);
    const ask = document.createElement("button");
    ask.className = "sci-ask";
    ask.textContent = "Ask Liza about this part";
    ask.hidden = true;
    box.append(ask);
    ask.addEventListener("click", () => {
      if (!picked || !window.Liza) return;
      close();
      Liza.turn({ text: `Explain the ${picked.userData.part} (part of the ${a.name}): its structure and its function.`, withPage: false });
    });
    const ray = new THREE.Raycaster(), pointer = new THREE.Vector2();
    let down = null;
    renderer.domElement.addEventListener("pointerdown", (e) => { down = [e.clientX, e.clientY]; });
    renderer.domElement.addEventListener("pointerup", (e) => {
      if (!down || Math.hypot(e.clientX - down[0], e.clientY - down[1]) > 6) return; // a drag turns it, a tap picks
      const r = renderer.domElement.getBoundingClientRect();
      pointer.set(((e.clientX - r.left) / r.width) * 2 - 1, -((e.clientY - r.top) / r.height) * 2 + 1);
      ray.setFromCamera(pointer, camera);
      const hit = ray.intersectObjects(meshes, false).find((h) => h.object.visible);
      if (picked) picked.material.emissive.setHex(0x000000);
      picked = hit ? hit.object : null;
      if (picked) picked.material.emissive.setHex(0x553300);
      label.hidden = ask.hidden = !picked;
      if (picked) label.textContent = picked.userData.part;
    });
    tool("Turn slowly", () => { controls.autoRotate = !controls.autoRotate; }, false);
    tool("Hide picked part", () => { if (picked) { picked.visible = false; label.hidden = ask.hidden = true; picked = null; } });
    tool("Show all", () => meshes.forEach((m) => { m.visible = true; }));
    const loop = () => {
      if (!alive) return;
      controls.update();
      renderer.render(scene, camera);
      requestAnimationFrame(loop);
    };
    loop();
    note("Drag to turn · pinch or scroll to zoom · tap a part to name it. Hide parts to look inside.");
    stop = () => {
      alive = false;
      removeEventListener("resize", fit);
      controls.dispose();
      renderer.dispose();
      scene.traverse((o) => { if (o.isMesh) { o.geometry.dispose(); o.material.dispose(); } });
    };
  } catch (err) { fail(err); }
}

// ------------------------------------------------------------------ circuits
async function circuit(payload) {
  sheet("Circuit", payload);
  busy("Building the circuit…");
  try {
    const c = await call("POST", "api/sci/circuit", { text: payload });
    $("sci-source").textContent = "Simulator: " + c.source + " · drag parts, click a switch, watch the current flow";
    const frame = document.createElement("iframe");
    frame.className = "sci-frame";
    frame.title = "Circuit simulator";
    frame.src = "https://www.falstad.com/circuit/circuitjs.html?running=true&cct=" + encodeURIComponent(c.circuit);
    $("sci-body").replaceChildren(frame);
    note("Yellow dots are the current. Hover or tap a part to see its voltage and current; double-click to change its value.");
  } catch (err) { fail(err); }
}

// ------------------------------------------------------------------ exact maths
async function exact(payload) {
  sheet("Worked out exactly", payload);
  busy("Working it out…");
  try {
    const m = await call("POST", "api/sci/math", { text: payload });
    $("sci-source").textContent = m.source;
    const card = document.createElement("div");
    card.className = "sci-math";
    const tex = (latex, display = true) => {
      const d = document.createElement("div");
      try { window.katex.render(latex, d, { displayMode: display, throwOnError: false }); } catch (_) { d.textContent = latex; }
      return d;
    };
    const head = document.createElement("small");
    head.textContent = m.task;
    const eq = document.createElement("div");
    eq.className = "sci-eq";
    eq.append(tex(m.problem), tex("=", true), tex(m.result));
    card.append(head, eq);
    if (m.checked === true) {
      const ok = document.createElement("p");
      ok.className = "sci-ok";
      ok.textContent = "✓ Checked: SymPy put the answer back into the problem and it holds.";
      card.append(ok);
    }
    const copy = document.createElement("button");
    copy.className = "mini ghost";
    copy.textContent = "Copy answer";
    copy.addEventListener("click", () => navigator.clipboard.writeText(m.text).then(() => { copy.textContent = "Copied"; }, () => {}));
    const explain = document.createElement("button");
    explain.className = "mini";
    explain.textContent = "Ask Liza to explain the steps";
    explain.addEventListener("click", () => {
      close();
      if (window.Liza) Liza.turn({ text: `Explain step by step how to get ${m.text} for: ${payload}`, withPage: false });
    });
    const row = document.createElement("div");
    row.className = "row-btns";
    row.append(explain, copy);
    card.append(row);
    $("sci-body").replaceChildren(card);
  } catch (err) { fail(err); }
}

// ------------------------------------------------------------------ a live simulation of any topic
async function simulate(payload, fresh = false) {
  sheet("Live simulation", payload);
  busy("Building a live simulation of " + payload + "… about 30 seconds the first time");
  let alive = true;
  stop = () => { alive = false; };
  try {
    const s = await call("POST", "api/sci/simulate", { topic: payload, cls: $("cls") ? $("cls").value : "", fresh });
    if (!alive) return;
    $("sci-source").textContent = "Made by AI for this topic · check what it shows against your textbook";
    const frame = document.createElement("iframe");
    frame.className = "sci-frame";
    frame.title = "Simulation of " + payload;
    frame.sandbox = "allow-scripts"; // its own locked-off page: no cookies, no network (CSP from realsci.py)
    frame.srcdoc = s.html;
    $("sci-body").replaceChildren(frame);
    tool("Make a new one", () => simulate(payload, true));
    tool("Ask Liza about it", () => {
      close();
      if (window.Liza) Liza.turn({ text: `Explain ${payload}: what should I try in its simulation, and what does it show?`, withPage: false });
    });
    stop = null;
  } catch (err) { if (alive) fail(err); }
}

function open(offer) {
  const run = { molecule3d: molecule, protein, anatomy, circuit, exact, simulate }[offer.kind];
  if (run) run(offer.payload);
}

$("sci-close").addEventListener("click", close);
addEventListener("keydown", (e) => { if (e.key === "Escape" && !$("sci").hidden) close(); });
window.Sci = { open, kinds: KINDS, close };
