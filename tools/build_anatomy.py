"""Builds the board's 3D anatomy from BodyParts3D (DBCLS, CC BY 4.0) into public/anatomy/:
one .glb per organ, each named sub-part its own mesh (so tapping it can name it), and
catalog.json the server and page read.

    curl -O https://dbarchive.biosciencedbc.jp/data/bodyparts3d/LATEST/partof_BP3D_4.0_obj_99.zip
    (and partof_parts_list_e.txt, partof_element_parts.txt from the same folder)
    .venv/bin/python tools/build_anatomy.py /path/to/that/folder

Attribution the licence asks for (shown in the viewer): "BodyParts3D, © The Database
Center for Life Science licensed under CC Attribution 4.0 International".
"""
import colorsys
import json
import os
import struct
import sys
import zipfile
from collections import defaultdict

import numpy as np

OUT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "public", "anatomy")

# What the board offers: id, the name a student uses, other words for it, the BodyParts3D
# concepts it is made of, and a base colour (each sub-part gets a shade of it).
ORGANS = [
    ("heart", "heart", ["cardiac"], ["heart"], "#c0392b"),
    ("brain", "brain", ["cerebrum", "cerebellum"], ["brain"], "#e8a0a8"),
    ("lungs", "lungs", ["lung", "respiratory system", "trachea", "bronchi"], ["right lung", "left lung", "trachea", "right main bronchus", "left main bronchus"], "#e59a8c"),
    ("liver", "liver", ["hepatic"], ["liver"], "#8e3b2f"),
    ("stomach", "stomach", ["gastric"], ["stomach"], "#d98c7a"),
    ("kidneys", "kidneys", ["kidney", "renal"], ["right kidney", "left kidney"], "#9b3d3d"),
    ("pancreas", "pancreas", [], ["pancreas"], "#e3b26b"),
    ("intestines", "intestines", ["intestine", "small intestine", "large intestine", "colon", "gut", "bowel"], ["small intestine", "large intestine"], "#d9967a"),
    ("digestive", "digestive system", ["alimentary canal", "digestive tract"], ["esophagus", "stomach", "liver", "pancreas", "small intestine", "large intestine"], "#c98a6b"),
    ("bladder", "urinary bladder", ["bladder"], ["urinary bladder"], "#d6a46b"),
    ("eye", "eye", ["eyeball", "eyes"], ["right eye"], "#7aa6c9"),
    ("skull", "skull", ["cranium"], ["skull"], "#e8dcc2"),
    ("spinal_cord", "spinal cord", [], ["spinal cord"], "#f0d080"),
    ("femur", "femur", ["thigh bone"], ["right femur"], "#e8dcc2"),
    ("skeleton", "skeleton", ["skeletal system", "bones", "human skeleton"], ["skeletal system"], "#e8dcc2"),
]


def read_lists(folder):
    names = {}
    for line in open(os.path.join(folder, "partof_parts_list_e.txt"), encoding="utf-8").read().splitlines()[1:]:
        fma, _, name = line.split("\t")[:3]
        names[name.strip().lower()] = fma
    elements = defaultdict(set)  # concept -> element files
    concept_name = {}
    for line in open(os.path.join(folder, "partof_element_parts.txt"), encoding="utf-8").read().splitlines()[1:]:
        fma, name, fj = line.split("\t")[:3]
        elements[fma].add(fj.strip())
        concept_name[fma] = name.strip()
    return names, elements, concept_name


def read_obj(text):
    verts, faces = [], []
    for line in text.splitlines():
        if line.startswith("v "):
            verts.append([float(v) for v in line.split()[1:4]])
        elif line.startswith("f "):
            idx = [int(p.split("/")[0]) for p in line.split()[1:]]
            for i in range(1, len(idx) - 1):  # fan, in case of quads
                faces.append([idx[0] - 1, idx[i] - 1, idx[i + 1] - 1])
    return np.array(verts, np.float32), np.array(faces, np.uint32)


def write_glb(path, parts):
    """parts: [(name, vertices, faces, rgb)] -> a glTF 2.0 binary file, one mesh and node per part."""
    blob, views, accessors, meshes, nodes, materials = bytearray(), [], [], [], [], []

    def view(data, target):
        while len(blob) % 4:
            blob.append(0)
        views.append({"buffer": 0, "byteOffset": len(blob), "byteLength": len(data), "target": target})
        blob.extend(data)
        return len(views) - 1

    # No normals stored (the viewer computes them: half the download), and 16-bit indices when they fit.
    for name, v, f, rgb in parts:
        pa = len(accessors)
        accessors.append({"bufferView": view(v.tobytes(), 34962), "componentType": 5126, "count": len(v), "type": "VEC3",
                          "min": v.min(0).tolist(), "max": v.max(0).tolist()})
        small = len(v) < 65536
        idx = f.astype(np.uint16 if small else np.uint32)
        accessors.append({"bufferView": view(idx.tobytes(), 34963), "componentType": 5123 if small else 5125, "count": f.size, "type": "SCALAR"})
        materials.append({"name": name, "pbrMetallicRoughness": {"baseColorFactor": [*rgb, 1], "metallicFactor": 0, "roughnessFactor": 0.65}})
        meshes.append({"name": name, "primitives": [{"attributes": {"POSITION": pa}, "indices": pa + 1, "material": len(materials) - 1}]})
        nodes.append({"name": name, "mesh": len(meshes) - 1})
    gltf = {"asset": {"version": "2.0", "generator": "Liza Board build_anatomy.py",
                      "copyright": "BodyParts3D, © The Database Center for Life Science, CC BY 4.0"},
            "scene": 0, "scenes": [{"nodes": list(range(len(nodes)))}], "nodes": nodes, "meshes": meshes,
            "materials": materials, "accessors": accessors, "bufferViews": views, "buffers": [{"byteLength": len(blob)}]}
    js = json.dumps(gltf, separators=(",", ":")).encode()
    js += b" " * (-len(js) % 4)
    while len(blob) % 4:
        blob.append(0)
    with open(path, "wb") as out:
        out.write(struct.pack("<III", 0x46546C67, 2, 12 + 8 + len(js) + 8 + len(blob)))
        out.write(struct.pack("<II", len(js), 0x4E4F534A) + js)
        out.write(struct.pack("<II", len(blob), 0x004E4942) + bytes(blob))


def shade(hex_colour, i, n):
    r, g, b = (int(hex_colour[k:k + 2], 16) / 255 for k in (1, 3, 5))
    h, l, s = colorsys.rgb_to_hls(r, g, b)
    l = min(0.85, max(0.25, l + ((i % 5) - 2) * 0.06))
    h = (h + ((i * 0.037) % 0.08) - 0.04) % 1
    return list(colorsys.hls_to_rgb(h, l, s))


def build(folder):
    names, elements, concept_name = read_lists(folder)
    archive = zipfile.ZipFile(os.path.join(folder, "partof_BP3D_4.0_obj_99.zip"))
    files = {os.path.splitext(os.path.basename(n))[0]: n for n in archive.namelist() if n.endswith(".obj")}
    # Each element file belongs to many concepts (heart > left ventricle > ...): name it by the smallest.
    by_size = sorted(elements, key=lambda c: len(elements[c]))
    finest = {}
    for c in by_size:
        for fj in elements[c]:
            finest.setdefault(fj, concept_name[c])
    os.makedirs(OUT, exist_ok=True)
    catalog = []
    for oid, name, aliases, concepts, colour in ORGANS:
        fjs = set()
        for c in concepts:
            fjs |= elements[names[c]]
        groups = defaultdict(list)
        for fj in sorted(fjs):
            if fj in files:
                groups[finest[fj]].append(read_obj(archive.read(files[fj]).decode("utf-8", "replace")))
        if not groups:
            print("  nothing for", name)
            continue
        allv = np.concatenate([v for g in groups.values() for v, _ in g])
        centre = (allv.min(0) + allv.max(0)) / 2
        parts = []
        for i, (part, meshes) in enumerate(sorted(groups.items())):
            vs, fs, off = [], [], 0
            for v, f in meshes:
                vs.append(v)
                fs.append(f + off)
                off += len(v)
            v = (np.concatenate(vs) - centre) / 1000.0  # millimetres to metres, centred on the organ
            parts.append((part, v.astype(np.float32), np.concatenate(fs), shade(colour, i, len(groups))))
        path = os.path.join(OUT, oid + ".glb")
        write_glb(path, parts)
        size = os.path.getsize(path)
        catalog.append({"id": oid, "name": name, "aliases": aliases, "file": f"anatomy/{oid}.glb",
                        "parts": len(parts), "bytes": size})
        print(f"  {name}: {len(parts)} parts, {size / 1e6:.1f} MB")
    with open(os.path.join(OUT, "catalog.json"), "w") as f:
        json.dump(catalog, f, indent=1)
    with open(os.path.join(OUT, "ATTRIBUTION.txt"), "w") as f:
        f.write("BodyParts3D, © The Database Center for Life Science licensed under CC Attribution 4.0 International\n"
                "https://dbarchive.biosciencedbc.jp/en/bodyparts3d/ -- converted to glTF by tools/build_anatomy.py\n")


if __name__ == "__main__":
    build(sys.argv[1])
