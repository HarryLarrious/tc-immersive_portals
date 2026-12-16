#!/usr/bin/env python3
"""Builds the resource pack and the block table, from the Minecraft 26.3 client jar.

Writes:
  build/pack/                      the pack: shaders and the face font
  build/portals-pack-<sha1>.zip    the same, zipped (the name carries its hash)
  tc/blocks.tc                     block -> face glyphs, for the server

Every block texture the table uses becomes one private-use glyph (U+E001 on) of the default font; DiamondFire drops
<font> tags, and packs add to the default font rather than replace it
(U+E001 upwards). The font points at the vanilla texture files, so the pack
ships no textures and follows any texture pack loaded with it. U+E000 is a
20 px space: the first line of every view, which fixes the layout's width.

Each shader is compiled with glslc under every define set 26.3 can use for
core/text (as the client does: Vulkan 1.2), so a broken shader fails here.

Usage: tools/build_pack.py [--jar <client jar>]
"""
import argparse, hashlib, io, itertools, json, os, re, shutil, subprocess, sys, tempfile, zipfile
from pathlib import Path
from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
BUILD = ROOT / "build"
OUT = BUILD / "pack"
MC = "26.3"
JARS = [
    Path.home() / f".var/app/org.prismlauncher.PrismLauncher/data/PrismLauncher/libraries/com/mojang/minecraft/{MC}/minecraft-{MC}-client.jar",
    Path.home() / f".local/share/PrismLauncher/libraries/com/mojang/minecraft/{MC}/minecraft-{MC}-client.jar",
    Path.home() / f".minecraft/versions/{MC}/{MC}.jar",
]
DIRS = ("down", "up", "north", "south", "west", "east")
# Block state rotation: x first, then y, each a quarter turn per 90.
ROT_X = {"north": "down", "down": "south", "south": "up", "up": "north", "west": "west", "east": "east"}
ROT_Y = {"north": "east", "east": "south", "south": "west", "west": "north", "up": "up", "down": "down"}
# State properties that can change what a block looks like here, in key order.
KEY_PROPS = ("axis", "facing", "half", "type", "layers")
FULL, LOWER, UPPER, LOW, CROSS, WATER = range(6)
FIRST = 0xE001
CHUNK = 1800

INCLUDE_RE = re.compile(r'^(\s*#\s*include\s+)<([a-z0-9_.-]+):([a-z0-9_./-]+)>(.*)$')
GLSLC = ["--target-env=vulkan1.2", "-fauto-bind-uniforms", "-O0"]
TEXT_FLAGS = ["IS_GUI", "IS_SEE_THROUGH", "IS_GRAYSCALE"]
OIT_BASE = {"OIT": "", "OIT_WAVELET_RANK": "2", "OIT_COEFF_COUNT": "8", "OIT_COEFF_ATTACHMENT_COUNT": "2"}
OIT_STAGES = [{}, {"OIT_ALPHA_ONLY": "", "OIT_DEPTH_BOUNDS": ""}, {"OIT_ALPHA_ONLY": "", "OIT_TRANSMITTANCE": ""}, {"OIT_ACCUMULATE": ""}]
DEVICE = ["RENDERPEARL_DEPTH_IS_ZERO_TO_ONE", "RENDERPEARL_EXPLICIT_DEPTH_INVARIANCE", "RENDERPEARL_INSTANCE_INDEX_INCLUDES_BASE_INSTANCE"]


class Jar:
    def __init__(self, path):
        self.zip = zipfile.ZipFile(path)
        self.names = set(self.zip.namelist())
        self.models = {}
        self.images = {}

    def json(self, name):
        return json.loads(self.zip.read(name))

    def model(self, ref):
        ref = ref.removeprefix("minecraft:")
        if ref not in self.models:
            name = f"assets/minecraft/models/{ref}.json"
            self.models[ref] = self.json(name) if name in self.names else None
        return self.models[ref]

    def image(self, tex):
        if tex not in self.images:
            name = f"assets/minecraft/textures/{tex}.png"
            self.images[tex] = Image.open(io.BytesIO(self.zip.read(name))).convert("RGBA") if name in self.names else None
        return self.images[tex]


def resolve(jar, ref):
    """A model's merged textures, elements and parent chain."""
    textures, elements, chain = {}, None, []
    while ref:
        m = jar.model(ref)
        if m is None:
            break
        chain.append(ref.removeprefix("minecraft:"))
        for k, v in m.get("textures", {}).items():
            textures.setdefault(k, v)
        if elements is None and "elements" in m:
            elements = m["elements"]
        ref = m.get("parent")
    def tex(v):
        for _ in range(10):
            if isinstance(v, dict):
                v = v.get("sprite", "")
            if not v.startswith("#"):
                return v.removeprefix("minecraft:")
            v = textures.get(v[1:], "")
        return None
    return elements or [], tex, chain


def faces_of(jar, variant):
    """(shape, {dir: (texture, tinted)}) of a blockstate variant, or None to skip the block."""
    model = variant["model"].removeprefix("minecraft:")
    if model == "block/water":
        return WATER, {d: ("block/water_still", True) for d in DIRS}
    if model == "block/lava":
        return FULL, {d: ("block/lava_still", False) for d in DIRS}
    elements, tex, chain = resolve(jar, model)
    if not elements:
        return None
    if any(c in ("block/cross", "block/tinted_cross") for c in chain):
        f = next(iter(elements[0]["faces"].values()))
        t = tex(f["texture"])
        return (CROSS, {d: (t, "tintindex" in f) for d in DIRS}) if t else None
    lo = [min(e["from"][i] for e in elements) for i in range(3)]
    hi = [max(e["to"][i] for e in elements) for i in range(3)]
    if lo[0] > 0 or lo[2] > 0 or hi[0] < 16 or hi[2] < 16 or lo[1] > 8:
        return None
    if lo[1] == 0 and hi[1] == 16:
        shape = FULL
    elif lo[1] >= 8:
        shape = UPPER
    elif hi[1] <= 4:
        shape = LOW
    elif hi[1] <= 11:
        shape = LOWER
    else:
        shape = FULL
    out = {}
    for d in DIRS:
        # the face on the outside of the block, from the first element that has one
        for e in elements:
            f = e.get("faces", {}).get(d)
            if f is None:
                continue
            axis, end = {"down": (1, 0), "up": (1, 1), "north": (2, 0), "south": (2, 1), "west": (0, 0), "east": (0, 1)}[d]
            edge = e["to"][axis] if end else e["from"][axis]
            if edge == (hi[axis] if end else lo[axis]):
                t = tex(f["texture"])
                if t:
                    out[d] = (t, "tintindex" in f)
                    break
    if len(out) < 6:
        return None
    rx, ry = variant.get("x", 0) // 90 % 4, variant.get("y", 0) // 90 % 4
    turned = {}
    for d, v in out.items():
        n = d
        for _ in range(rx):
            n = ROT_X[n]
        for _ in range(ry):
            n = ROT_Y[n]
        turned[n] = v
    if rx % 2 == 1 and shape in (LOWER, UPPER, LOW):
        return None
    if rx == 2 and shape in (LOWER, UPPER):
        shape = UPPER if shape == LOWER else LOWER
    full_element = any(e["from"] == [0, 0, 0] and e["to"] == [16, 16, 16] for e in elements)
    return shape, turned, full_element


def opaque(jar, shape, faces, full_element, model):
    if shape != FULL or not full_element or "leaves" in model:
        return False
    for t, _ in faces.values():
        img = jar.image(t)
        if img is None or img.getextrema()[3][0] < 255:
            return False
    return True


def props_of(key):
    return dict(p.split("=", 1) for p in key.split(",") if "=" in p)


def block_table(jar):
    """name or "name,prop=value,..." -> (shape, faces, opaque)."""
    table = {}
    for name in sorted(jar.names):
        m = re.fullmatch(r"assets/minecraft/blockstates/([a-z0-9_]+)\.json", name)
        if not m:
            continue
        block = m.group(1)
        data = jar.json(name)
        if "variants" not in data:
            continue
        entries = {}
        for key, v in data["variants"].items():
            v = v[0] if isinstance(v, list) else v
            got = faces_of(jar, v)
            if got is None:
                entries[key] = None
                continue
            if got[0] in (WATER, CROSS) or len(got) == 2:
                shape, faces = got[:2]
                full = False
            else:
                shape, faces, full = got
            entries[key] = (shape, faces, opaque(jar, shape, faces, full, v["model"]))
        if not entries:
            continue
        first = next(iter(entries.values()))
        if all(e == first for e in entries.values()):
            if first is not None:
                table[block] = first
            continue
        used = [p for p in KEY_PROPS if all(p in props_of(k) for k in entries)]
        seen = {}
        for key, e in entries.items():
            props = props_of(key)
            combo = ",".join(f"{p}={props[p]}" for p in used)
            if combo not in seen:
                seen[combo] = e
        for combo, e in seen.items():
            if e is not None:
                table[f"{block},{combo}" if combo else block] = e
        if first is not None:
            table.setdefault(block, first)
    return table


def font_and_codes(jar, table):
    textures = sorted({t for _, faces, _ in table.values() for t, _ in faces.values()})
    textures = [t for t in textures if jar.image(t) is not None]
    code = {t: chr(FIRST + i) for i, t in enumerate(textures)}
    providers = [{"type": "space", "advances": {"": 20}}]
    for t in textures:
        img = jar.image(t)
        rows = max(1, img.height // img.width)
        providers.append({
            "type": "bitmap", "file": f"minecraft:{t}.png", "height": 5, "ascent": 5,
            "chars": [code[t]] + ["\u0000"] * (rows - 1),
        })
    return {"providers": providers}, code


def table_tc(table, code):
    entries = []
    for key in sorted(table):
        shape, faces, solid = table[key]
        glyphs = "".join(code.get(faces[d][0], ".") for d in DIRS)
        if "." in glyphs:
            continue
        tint = sum(1 << i for i, d in enumerate(DIRS) if faces[d][1])
        entries.append(f"{key}|{glyphs}{tint:02x}{shape}{1 if solid else 0}")
    chunks, cur = [], ""
    for e in entries:
        if len(cur) + len(e) + 1 > CHUNK:
            chunks.append(cur)
            cur = ""
        cur += e + ";"
    chunks.append(cur)
    body = ",\n        ".join(json.dumps(c, ensure_ascii=False) for c in chunks)
    return f"""// blocks.tc: generated by tools/build_pack.py from the Minecraft {MC} client. Do not edit.
//
// Each entry is "block|" or "block,prop=value,...|" followed by six glyphs of the
// default font (down, up, north, south, west, east), the faces that are
// tinted green (two hex digits, bit 0 = down), the shape (0 full, 1 lower half,
// 2 upper half, 3 low, 4 cross plant, 5 water) and 1 if it hides the faces
// next to it.

/** Every block the views can show, {len(entries)} in all. */
function ipBlockChunks(): list {{
    return [
        {body}
    ];
}}
"""


def compile_shaders(jar_path, sources):
    glslc = shutil.which("glslc")
    if not glslc:
        sys.exit("glslc not found: install shaderc")
    errors = 0
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        with zipfile.ZipFile(jar_path) as jar:
            for name in jar.namelist():
                if name.startswith("assets/minecraft/shaders/include/") and name.endswith(".glsl"):
                    out = tmp / "inc/minecraft" / name.rsplit("/", 1)[1]
                    out.parent.mkdir(parents=True, exist_ok=True)
                    out.write_bytes(jar.read(name))
        def fix(text):
            lines = []
            for line in text.splitlines():
                m = INCLUDE_RE.match(line)
                lines.append(f"{m.group(1)}<{m.group(2)}/{m.group(3)}>{m.group(4)}" if m else line)
            return "\n".join(lines) + "\n"
        for f in (tmp / "inc").rglob("*.glsl"):
            f.write_text(fix(f.read_text()))
        runs = 0
        for src in sources:
            staged = tmp / src.name
            staged.write_text(fix(src.read_text()))
            stage = "vert" if src.suffix == ".vsh" else "frag"
            for n in range(len(TEXT_FLAGS) + 1):
                for flags in itertools.combinations(TEXT_FLAGS, n):
                    for oit in OIT_STAGES:
                        for dev in ([], DEVICE):
                            d = {f: "" for f in flags}
                            if oit:
                                d.update(OIT_BASE)
                                d.update(oit)
                            d.update({m: "" for m in dev})
                            args = [glslc, f"-fshader-stage={stage}", *GLSLC, "-I", str(tmp / "inc")]
                            args += [f"-D{k}={v}" if v else f"-D{k}" for k, v in d.items()]
                            p = subprocess.run(args + [str(staged), "-o", os.devnull], capture_output=True, text=True)
                            runs += 1
                            if p.returncode != 0:
                                errors += 1
                                if errors <= 3:
                                    print(f"{src.name} {sorted(d)}:\n{p.stderr}")
        print(f"shaders: {runs} compiles, {errors} failed")
    if errors:
        sys.exit(1)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--jar")
    args = ap.parse_args()
    jar_path = Path(args.jar) if args.jar else next((p for p in JARS if p.is_file()), None)
    if jar_path is None:
        sys.exit(f"Minecraft {MC} client jar not found: pass --jar")
    jar = Jar(jar_path)
    table = block_table(jar)
    font, code = font_and_codes(jar, table)
    shaders = [ROOT / "shaders/text.vsh", ROOT / "shaders/text.fsh"]
    compile_shaders(jar_path, shaders)

    shutil.rmtree(OUT, ignore_errors=True)
    files = {
        "pack.mcmeta": json.dumps({"pack": {"description": "Immersive portals: views drawn by the GPU",
                                            "min_format": [97, 1], "max_format": [97, 1]}}, indent=2),
        "assets/minecraft/font/default.json": json.dumps(font, indent=1, ensure_ascii=True),
    }
    for s in shaders:
        files[f"assets/minecraft/shaders/core/{s.name}"] = s.read_text()
    for rel, text in files.items():
        p = OUT / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text + ("" if text.endswith("\n") else "\n"))

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for rel in sorted(files):
            info = zipfile.ZipInfo(rel, date_time=(2026, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            z.writestr(info, (OUT / rel).read_bytes())
    data = buf.getvalue()
    sha = hashlib.sha1(data).hexdigest()
    for old in BUILD.glob("portals-pack-*.zip"):
        old.unlink()
    zip_path = BUILD / f"portals-pack-{sha[:12]}.zip"
    zip_path.write_bytes(data)
    (ROOT / "tc/blocks.tc").write_text(table_tc(table, code))
    shapes = [s for s, _, _ in table.values()]
    print(f"blocks: {len(table)} entries ({shapes.count(FULL)} full, {shapes.count(CROSS)} cross), {len(code)} textures")
    print(f"pack: {zip_path.relative_to(ROOT)} ({len(data)} bytes), sha1 {sha}")


if __name__ == "__main__":
    main()
