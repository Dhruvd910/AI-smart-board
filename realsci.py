"""Real science for the board, from open sources only:

- molecules: PubChem's 3D structure (or RDKit builds one from a SMILES), shown with 3Dmol.js
- proteins and DNA: the RCSB Protein Data Bank (data CC0), shown with 3Dmol.js
- anatomy: BodyParts3D organs (CC BY 4.0, DBCLS), converted by tools/build_anatomy.py
- circuits: the AI lists the parts, this lays them out as a CircuitJS circuit (runs live)
- higher maths: SymPy works it out exactly, in a separate process with a time limit

Each answer says where it came from, so the page can credit it.
"""
import json
import os
import re
import subprocess
import sys

import httpx
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

import access
import boards
import brain

router = APIRouter()
HERE = os.path.dirname(os.path.abspath(__file__))
ANATOMY = os.path.join(HERE, "public", "anatomy", "catalog.json")
UA = {"User-Agent": "LizaBoard/1.0 (education whiteboard)"}
_cache = {}


def _get(url, **kw):
    if url in _cache:
        return _cache[url]
    r = httpx.get(url, headers=UA, timeout=15, follow_redirects=True, **kw)
    if r.status_code == 200:
        if len(_cache) > 500:
            _cache.clear()
        _cache[url] = r
    return r


def anatomy_catalog():
    try:
        with open(ANATOMY) as f:
            return json.load(f)
    except OSError:
        return []


def find_organ(name):
    """The catalogue entry for "heart", "kidneys", "thigh bone"...; None if we have no model."""
    words = re.sub(r"[^a-z ]", " ", (name or "").lower()).split()
    text = " " + " ".join(words) + " "
    best = None
    for entry in anatomy_catalog():
        for alias in [entry["name"]] + entry.get("aliases", []):
            if f" {alias.lower()} " in text and (best is None or len(alias) > best[0]):
                best = (len(alias), entry)
    return best[1] if best else None


# ------------------------------------------------------------------ buttons for a reading
ELECTRIC = re.compile(r"\b(circuits?|ohm'?s?|resistors?|resistance|voltage|potential difference|electricity|electric current|"
                      r"kirchhoff'?s?|capacitors?|inductors?|diodes?|transistors?|wheatstone|lcr|rc circuit|rectifier)\b", re.I)


def offers(found):
    """Extra buttons for what the reader saw: real 3D structures, organs, circuits, exact maths."""
    out = []

    def add(kind, payload, label, sub):
        if payload:
            out.append({"kind": kind, "payload": payload[:200], "settings": [], "label": label, "sub": sub[:34]})

    smiles, molecule = found.get("smiles") or "", found.get("molecule") or ""
    if smiles or molecule:
        add("molecule3d", "smiles:" + smiles if smiles else molecule, "Real 3D structure", molecule or smiles)
    if found.get("protein"):
        add("protein", found["protein"], "Protein in 3D", found["protein"].split(";")[0].strip())
    organ = find_organ(found.get("organ") or "")
    if organ:
        add("anatomy", organ["id"], "Anatomy in 3D", organ["name"].capitalize())
    if found.get("circuit"):
        add("circuit", found["circuit"], "Run the circuit", found["circuit"])
    elif ELECTRIC.search(found.get("read") or ""):  # a topic, not a drawn circuit: the textbook circuit for it
        add("circuit", "the standard textbook circuit that shows: " + found["read"], "Run the circuit", found["read"])
    if found.get("math"):
        add("exact", found["math"], "Work it out exactly", found["math"])
    return out


# ------------------------------------------------------------------ molecules
PUG = "https://pubchem.ncbi.nlm.nih.gov/rest/pug/compound"


def rdkit_3d(smiles):
    """A 3D structure built from a SMILES (RDKit), as an SDF; None if the SMILES isn't a molecule."""
    from rdkit import Chem, RDLogger
    from rdkit.Chem import AllChem
    RDLogger.DisableLog("rdApp.*")  # a bad drawing is an answer (None), not log noise
    mol = Chem.MolFromSmiles(smiles)
    if mol is None or mol.GetNumAtoms() > 200:
        return None
    mol = Chem.AddHs(mol)
    if AllChem.EmbedMolecule(mol, randomSeed=7) != 0:
        return None
    try:
        AllChem.MMFFOptimizeMolecule(mol)
    except Exception:
        pass
    return Chem.MolToMolBlock(mol)


@router.get("/api/sci/molecule")
def molecule(q: str, request: Request):
    """A molecule by name ("aspirin") or by "smiles:CC(=O)O": its 3D structure and facts."""
    q = q.strip()[:200]
    if not q:
        raise HTTPException(400, "Which molecule?")
    from urllib.parse import quote
    if q.startswith("smiles:"):
        smiles = q[7:].strip()
        sdf = rdkit_3d(smiles)
        if not sdf:
            raise HTTPException(422, "That drawing isn't a molecule I can build. Check the bonds.")
        info = None
        r = _get(f"{PUG}/smiles/{quote(smiles, safe='')}/property/Title,MolecularFormula,MolecularWeight,IUPACName/JSON")
        if r.status_code == 200:
            info = r.json()["PropertyTable"]["Properties"][0]
        source = "Built with RDKit from your drawing" + ("; facts from PubChem" if info else "")
    else:
        r = _get(f"{PUG}/name/{quote(q, safe='')}/property/Title,MolecularFormula,MolecularWeight,IUPACName,SMILES/JSON")
        if r.status_code != 200:
            raise HTTPException(404, f"I couldn't find {q} in PubChem.")
        info = r.json()["PropertyTable"]["Properties"][0]
        cid = info["CID"]
        r3 = _get(f"{PUG}/cid/{cid}/SDF", params={"record_type": "3d"})
        if r3.status_code == 200 and r3.text.strip():
            sdf, source = r3.text, f"PubChem CID {cid} (3D conformer)"
        else:  # big or salt compounds have no 3D record: RDKit builds one
            sdf = rdkit_3d(info.get("SMILES") or "")
            if not sdf:
                raise HTTPException(422, f"PubChem has no 3D structure for {q}.")
            source = f"PubChem CID {cid}; 3D built with RDKit"
    access.log(request, "opened", "molecule: " + ((info or {}).get("Title") or q)[:120])
    return {"sdf": sdf, "title": (info or {}).get("Title") or q, "formula": (info or {}).get("MolecularFormula", ""),
            "weight": (info or {}).get("MolecularWeight", ""), "iupac": (info or {}).get("IUPACName", ""),
            "source": source}


# ------------------------------------------------------------------ proteins
# Well-known structures, so a student's "haemoglobin" opens the textbook one, not a mutant.
PROTEINS = {
    "haemoglobin": "4HHB", "hemoglobin": "4HHB", "myoglobin": "1MBN", "insulin": "4INS", "dna": "1BNA",
    "dna double helix": "1BNA", "b-dna": "1BNA", "lysozyme": "1LYZ", "green fluorescent protein": "1EMA",
    "gfp": "1EMA", "antibody": "1IGT", "immunoglobulin": "1IGT", "collagen": "1CAG", "trna": "1EHZ",
    "transfer rna": "1EHZ", "atp synthase": "5ARA", "spike protein": "6VXX", "sars-cov-2 spike": "6VXX",
    "nucleosome": "1AOI", "photosystem i": "1JB0", "sodium potassium pump": "3WGU", "na+/k+ atpase": "3WGU", "rubisco": "8RUC", "keratin": "6EC0",
    "actin": "1J6Z", "myosin": "2MYS", "trypsin": "2PTN", "pepsin": "4PEP", "amylase": "1SMD", "catalase": "1DGF",
    "hiv protease": "1HVR", "potassium channel": "1BL8", "aquaporin": "1J4N", "rhodopsin": "1F88",
    "cytochrome c": "1HRC", "ubiquitin": "1UBQ", "p53": "1TUP", "acetylcholinesterase": "1EA5",
}


def pdb_title(pdb_id):
    r = _get(f"https://data.rcsb.org/rest/v1/core/entry/{pdb_id}")
    if r.status_code != 200:
        return None
    return (r.json().get("struct") or {}).get("title") or pdb_id


@router.get("/api/sci/protein")
def protein(q: str, request: Request):
    """A protein or nucleic acid by name ("insulin") or "name; PDB id": which PDB entry to show."""
    name, _, given = (q or "").partition(";")
    name, given = name.strip()[:120], given.strip().upper()
    pdb_id = PROTEINS.get(name.lower().removeprefix("human ").strip())
    if not pdb_id and re.fullmatch(r"[0-9][A-Z0-9]{3}", given):
        pdb_id = given if pdb_title(given) else None
    if not pdb_id and name:
        query = {"query": {"type": "terminal", "service": "full_text", "parameters": {"value": name}},
                 "return_type": "entry", "request_options": {"paginate": {"start": 0, "rows": 1},
                                                             "results_content_type": ["experimental"]}}
        try:
            r = httpx.post("https://search.rcsb.org/rcsbsearch/v2/query", json=query, headers=UA, timeout=15)
            hits = r.json().get("result_set") or [] if r.status_code == 200 else []
            pdb_id = hits[0]["identifier"] if hits else None
        except (httpx.HTTPError, ValueError):
            pdb_id = None
    title = pdb_title(pdb_id) if pdb_id else None
    if not title:
        raise HTTPException(404, f"I couldn't find a structure for {name or q} in the Protein Data Bank.")
    access.log(request, "opened", f"protein: {name} ({pdb_id})")
    return {"id": pdb_id, "name": name, "title": title, "source": f"RCSB Protein Data Bank, entry {pdb_id} (CC0)"}


# ------------------------------------------------------------------ anatomy
@router.get("/api/sci/anatomy")
def anatomy(q: str, request: Request):
    entry = next((e for e in anatomy_catalog() if e["id"] == q), None) or find_organ(q)
    if not entry:
        raise HTTPException(404, "I don't have a 3D model of that body part yet.")
    access.log(request, "opened", "anatomy: " + entry["name"])
    return {**entry, "source": "BodyParts3D, © The Database Center for Life Science licensed under CC Attribution 4.0 International"}


# ------------------------------------------------------------------ circuits
CIRCUIT_PROMPT = (
    "Turn this circuit into JSON for a simulator: {text}\n"
    "If it names a topic instead of parts, build the standard textbook circuit that shows that topic.\n"
    "Reply with JSON only: {{\"source\": {{\"type\": \"dc|ac\", \"volts\": 9, \"hz\": 50}}, \"items\": [...]}}\n"
    "items is the loop in order, each either {{\"part\": \"resistor|lamp|led|diode|capacitor|inductor|switch\", "
    "\"value\": number}} or {{\"parallel\": [[parts of branch 1], [parts of branch 2], ...]}}.\n"
    "value: resistor and lamp in ohms, capacitor in farads, inductor in henries; none for led, diode, switch. "
    "If a value isn't given, choose a sensible one (resistor 100, lamp 12, capacitor 0.0001, inductor 0.1).")
PARTS = {"resistor", "lamp", "led", "diode", "capacitor", "inductor", "switch"}
STEP = 64


def _part_line(part, x1, y1, x2, y2, volts):
    kind, value = part["part"], part.get("value")
    if kind == "resistor":
        return f"r {x1} {y1} {x2} {y2} 0 {float(value or 100):g}"
    if kind == "lamp":
        ohms = float(value or 12)
        return f"181 {x1} {y1} {x2} {y2} 0 300 {volts * volts / ohms:g} {volts:g} 0.4 0.4"
    if kind == "led":
        return f"162 {x1} {y1} {x2} {y2} 2 default-led 1 0 0 0.01"
    if kind == "diode":
        return f"d {x1} {y1} {x2} {y2} 2 default"
    if kind == "capacitor":
        return f"c {x1} {y1} {x2} {y2} 0 {float(value or 1e-4):g} 0 0.001"
    if kind == "inductor":
        return f"l {x1} {y1} {x2} {y2} 0 {float(value or 0.1):g} 0"
    return f"s {x1} {y1} {x2} {y2} 0 0 false"


def clean_circuit(raw):
    """The model's JSON checked: a source, and a loop of known parts (one level of parallel)."""
    if not isinstance(raw, dict) or not isinstance(raw.get("items"), list):
        return None
    src = raw.get("source") if isinstance(raw.get("source"), dict) else {}
    source = {"type": "ac" if src.get("type") == "ac" else "dc",
              "volts": min(1000.0, max(0.1, float(src.get("volts") or 9))), "hz": min(1e4, max(0.1, float(src.get("hz") or 50)))}

    def part(p):
        if isinstance(p, dict) and p.get("part") in PARTS:
            v = p.get("value")
            return {"part": p["part"], "value": float(v) if isinstance(v, (int, float)) and v > 0 else None}
        return None

    items = []
    for it in raw["items"][:12]:
        if isinstance(it, dict) and isinstance(it.get("parallel"), list):
            branches = [[q for q in map(part, b[:6]) if q] for b in it["parallel"][:6] if isinstance(b, list)]
            branches = [b for b in branches if b]
            if len(branches) >= 2:
                items.append({"parallel": branches})
            elif branches:
                items.extend(branches[0])
        elif part(it):
            items.append(part(it))
    return {"source": source, "items": items} if items else None


def circuit_text(c):
    """A CircuitJS circuit: the source up the left side, the loop along the top, parallel
    branches stacked under each other, and the return wire along the bottom."""
    volts = c["source"]["volts"]
    x0, top = 96, 96
    lines, x = [], x0
    depth = 0
    for it in c["items"]:
        if "parallel" in it:
            width = max(len(b) for b in it["parallel"]) * STEP + 2 * 32
            for i, branch in enumerate(it["parallel"]):
                y = top + i * STEP
                if i:  # down the two sides of the group to this branch
                    lines.append(f"w {x} {y - STEP} {x} {y} 0")
                    lines.append(f"w {x + width} {y - STEP} {x + width} {y} 0")
                bx = x
                lines.append(f"w {bx} {y} {bx + 32} {y} 0")
                bx += 32
                for p in branch:
                    lines.append(_part_line(p, bx, y, bx + STEP, y, volts))
                    bx += STEP
                lines.append(f"w {bx} {y} {x + width} {y} 0")
            depth = max(depth, (len(it["parallel"]) - 1) * STEP)
            x += width
        else:
            lines.append(_part_line(it, x, top, x + STEP, top, volts))
            x += STEP
    bottom = top + depth + 2 * STEP
    lines.append(f"w {x} {top} {x} {bottom} 0")
    lines.append(f"w {x} {bottom} {x0} {bottom} 0")
    s = c["source"]
    wave = f"1 {s['hz']:g}" if s["type"] == "ac" else "0 40"
    lines.append(f"v {x0} {bottom} {x0} {top} 0 {wave} {volts:g} 0 0 0.5")  # + at the top
    return "$ 1 0.000005 10.20027730826997 50 5 43 5e-11\n" + "\n".join(lines) + "\n"


class CircuitIn(BaseModel):
    text: str


@router.post("/api/sci/circuit")
def circuit(body: CircuitIn, request: Request):
    text = boards._words(body.text, 400)
    if not text:
        raise HTTPException(400, "Describe or draw the circuit first.")
    for _ in range(2):
        try:
            raw = boards._json_in(brain.complete([{"role": "user", "content": CIRCUIT_PROMPT.format(text=text)}], max_tokens=500))
        except Exception as exc:
            print(f"[CIRCUIT] {exc}", flush=True)
            raise HTTPException(502, "I couldn't reach the AI just now. Try again.")
        c = clean_circuit(raw)
        if c:
            access.log(request, "opened", "circuit: " + text[:120])
            return {"circuit": circuit_text(c), "parts": c, "source": "CircuitJS by Paul Falstad and Iain Sharp (GPL-2.0)"}
    raise HTTPException(502, "I couldn't build that circuit. Try describing it part by part.")


# ------------------------------------------------------------------ exact maths
MATH_PROMPT = (
    "Turn this maths problem into JSON for SymPy: {text}\n"
    "Reply with JSON only: {{\"task\": \"integrate|differentiate|limit|solve|dsolve|simplify|factor|expand|series|"
    "determinant|inverse|eigenvalues|sum\", \"expr\": \"SymPy expression\", \"var\": \"x\", \"lower\": \"\", \"upper\": \"\", "
    "\"point\": \"\", \"order\": 1}}\n"
    "SymPy syntax: x**2, sin(x), exp(x), log(x), sqrt(x), pi, E, oo. Equations as lhs - rhs (=0). A matrix as "
    "Matrix([[1,2],[3,4]]). A differential equation: Derivative(y(x), x, 2) + y(x) with var x. Definite integral or "
    "sum: lower and upper. Limit: point. Derivative order or series terms: order.")
ALLOWED = {"sin", "cos", "tan", "cot", "sec", "csc", "asin", "acos", "atan", "sinh", "cosh", "tanh", "exp", "log", "ln",
           "sqrt", "pi", "E", "I", "oo", "Abs", "factorial", "Matrix", "Derivative", "Eq", "binomial", "gamma", "erf",
           "theta", "phi", "alpha", "beta", "omega", "lamda", "mu", "sigma", "tau"}
SAFE = re.compile(r"^[\w\s+\-*/^().,\[\]=']*$")


def safe_expr(text):
    """Only maths: numbers, operators, single-letter variables and known function names."""
    text = (text or "").strip()
    if not text or len(text) > 300 or not SAFE.match(text) or "__" in text:
        return False
    return all(len(name) == 1 or name in ALLOWED for name in re.findall(r"[A-Za-z_]\w*", text))


SYMPY_JOB = r"""
import json, sys
from sympy import *
from sympy.parsing.sympy_parser import parse_expr, standard_transformations, implicit_multiplication_application, convert_xor
spec = json.load(sys.stdin)
T = standard_transformations + (implicit_multiplication_application, convert_xor)
names = {"ln": log, "Matrix": Matrix, "Derivative": Derivative, "y": Function("y"), "f": Function("f")}
P = lambda s: parse_expr(s, local_dict=names, transformations=T)
v = Symbol(spec.get("var") or "x")
e = P(spec["expr"])
task, order = spec["task"], int(spec.get("order") or 1)
lo, hi, pt = spec.get("lower") or "", spec.get("upper") or "", spec.get("point") or ""
check = None
if task == "integrate":
    if lo and hi:
        problem, result = Integral(e, (v, P(lo), P(hi))), integrate(e, (v, P(lo), P(hi)))
    else:
        problem, result = Integral(e, v), integrate(e, v)
        check = simplify(diff(result, v) - e) == 0
elif task == "differentiate":
    problem, result = Derivative(e, v, order), simplify(diff(e, v, order))
elif task == "limit":
    problem, result = Limit(e, v, P(pt or "0")), limit(e, v, P(pt or "0"))
elif task == "solve":
    problem, result = Eq(e, 0), solve(e, v)
    check = all(simplify(e.subs(v, r)) == 0 for r in result) if result else None
elif task == "dsolve":
    problem = Eq(e, 0)
    result = dsolve(e, names["y"](v))
    check = checkodesol(e, result)[0]
elif task == "series":
    problem, result = e, series(e, v, P(pt or "0"), max(2, order + 1)).removeO()
elif task == "sum":
    problem, result = Sum(e, (v, P(lo or "1"), P(hi or "oo"))), summation(e, (v, P(lo or "1"), P(hi or "oo")))
elif task == "determinant":
    problem, result = e, e.det()
elif task == "inverse":
    problem, result = e, e.inv()
elif task == "eigenvalues":
    problem, result = e, e.eigenvals()
else:
    problem, result = e, {"factor": factor, "expand": expand}.get(task, simplify)(e)
print(json.dumps({"problem": latex(problem), "result": latex(result), "text": str(result), "checked": check}))
"""


def run_sympy(spec, timeout=10):
    """SymPy in its own process: a hard problem can't hang the server, and nothing but maths gets parsed."""
    try:
        done = subprocess.run([sys.executable, "-c", SYMPY_JOB], input=json.dumps(spec), capture_output=True,
                              text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return None
    if done.returncode != 0:
        print(f"[MATH] {done.stderr.strip().splitlines()[-1:]}", flush=True)
        return None
    return json.loads(done.stdout)


TASKS = {"integrate", "differentiate", "limit", "solve", "dsolve", "simplify", "factor", "expand", "series",
         "determinant", "inverse", "eigenvalues", "sum"}


class MathIn(BaseModel):
    text: str


@router.post("/api/sci/math")
def exact_math(body: MathIn, request: Request):
    text = boards._words(body.text, 300)
    if not text:
        raise HTTPException(400, "Write the problem first.")
    for _ in range(2):
        try:
            spec = boards._json_in(brain.complete([{"role": "user", "content": MATH_PROMPT.format(text=text)}], max_tokens=300))
        except Exception as exc:
            print(f"[MATH] {exc}", flush=True)
            raise HTTPException(502, "I couldn't reach the AI just now. Try again.")
        if not isinstance(spec, dict) or spec.get("task") not in TASKS:
            continue
        fields = {k: str(spec.get(k) or "") for k in ("expr", "lower", "upper", "point")}
        if not safe_expr(fields["expr"]) or not all(not fields[k] or safe_expr(fields[k]) for k in ("lower", "upper", "point")):
            continue
        var = str(spec.get("var") or "x")
        out = run_sympy({"task": spec["task"], **fields, "var": var if re.fullmatch(r"[a-z]", var) else "x",
                         "order": min(10, max(1, int(spec.get("order") or 1)))})
        if out:
            access.log(request, "worked out", f"{spec['task']}: {text[:100]}")
            return {**out, "task": spec["task"], "source": "Worked out exactly with SymPy"}
    raise HTTPException(422, "I couldn't work that one out exactly. Try writing it more simply.")


# ------------------------------------------------------------------ live simulations for any topic
SIM_MODEL = os.getenv("WB_SIM_MODEL", "anthropic/claude-haiku-5.5")  # writes code well, and costs less than the reader's
SIM_PROMPT = (
    "Write one self-contained HTML page: an interactive simulation that teaches \"{topic}\" to a student in {level}, "
    "as good as a PhET simulation.\n"
    "Rules:\n"
    "- HTML, CSS and JavaScript in one file. No external files, libraries, fonts, images or network requests.\n"
    "- Draw the real thing on a <canvas> (or inline SVG) as a clear textbook diagram: the actual apparatus, organ, "
    "structure or system with recognisable shapes and a label on every part (for a circuit: battery with + and -, "
    "wires, switch, bulb or resistor symbols, ammeter and voltmeter readings; for an organ: its chambers, valves and "
    "vessels). Never stand-in boxes or dots.\n"
    "- Animate how it really works with requestAnimationFrame (flowing charge, moving blood, particles, waves...), "
    "driven by the correct equations and laws of the subject with real units. Accuracy matters more than looks.\n"
    "- A live graph of the most important quantity, updating as it runs.\n"
    "- 2 to 4 labelled sliders, switches or buttons for the key quantities, with live readouts in proper units.\n"
    "- A short title, one line telling the student what to try, and a Pause/Play button.\n"
    "- Responsive: fills the page (100% width, 100vh, no scrolling on a laptop), canvas sized to its container and "
    "redrawn on resize, white background, large readable text, works with touch and on a phone.\n"
    "Reply with the HTML only, starting with <!DOCTYPE html>.")
CSP = ('<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; script-src \'unsafe-inline\'; '
       'style-src \'unsafe-inline\'; img-src data: blob:">')
EXTERNAL = re.compile(r"<(script|link|iframe|img|audio|video|source|object|embed)\b[^>]*\b(src|href|data)\s*=\s*[\"']?\s*(https?:|//)[^>]*>(\s*</\1>)?", re.I)
_sims_ready = False


def clean_sim(raw):
    """The model's page, made safe to show: fences dropped, outside files removed, the network locked off."""
    text = re.sub(r"^```(?:html)?\s*|\s*```\s*$", "", (raw or "").strip(), flags=re.I)
    start = re.search(r"<!doctype html|<html", text, re.I)
    if not start:
        return None
    html = EXTERNAL.sub("", text[start.start():])
    if "<script" not in html.lower() or not re.search(r"<canvas|<svg", html, re.I) or len(html) < 400:
        return None
    head = re.search(r"<head[^>]*>", html, re.I)
    return html[:head.end()] + CSP + html[head.end():] if head else CSP + html


class SimIn(BaseModel):
    topic: str = ""
    cls: str = ""
    fresh: bool = False


@router.post("/api/sci/simulate")
def simulate(body: SimIn, request: Request):
    global _sims_ready
    topic = boards._words(body.topic, 160)
    if not topic:
        raise HTTPException(400, "Write a topic on the board first.")
    level = boards.level_words(body.cls)
    if not _sims_ready:
        access.q("CREATE TABLE IF NOT EXISTS sims (key TEXT PRIMARY KEY, html TEXT NOT NULL, made REAL NOT NULL)")
        _sims_ready = True
    key = re.sub(r"\s+", " ", topic.lower()).strip() + "|" + level
    if not body.fresh:
        row = access.q("SELECT html FROM sims WHERE key = ?", (key,))
        if row:  # the same topic at the same level opens instantly, at no AI cost
            return {"html": row[0]["html"], "topic": topic, "cached": True}
    for _ in range(2):
        try:
            raw = brain.complete([{"role": "user", "content": SIM_PROMPT.format(topic=topic, level=level)}], max_tokens=16000, model=SIM_MODEL)
        except Exception as exc:
            print(f"[SIM] {exc}", flush=True)
            raise HTTPException(502, "I couldn't reach the AI just now. Try again.")
        html = clean_sim(raw)
        if html:
            access.q("INSERT OR REPLACE INTO sims (key, html, made) VALUES (?, ?, ?)", (key, html, __import__("time").time()))
            access.log(request, "opened", "simulation: " + topic[:120])
            return {"html": html, "topic": topic, "cached": False}
    raise HTTPException(502, "I couldn't build a simulation for that. Try naming the topic more exactly.")
