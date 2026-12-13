#!/usr/bin/env python3
"""Draws the sky blocks and zips the resource pack to build/portals-pack-<hash>.zip.

Orange glazed terracotta becomes sky. Its four facings are four heights, so the
backdrop fades from the horizon colour up to the colour higher in the sky. The
colours were measured from a clear day in plains.
"""
import hashlib, io, json, shutil, zipfile
from pathlib import Path
from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
PACK, BUILD = ROOT / "pack", ROOT / "build"
HORIZON, MIDDLE, HIGH = (0xB2, 0xCE, 0xFF), (0xA0, 0xC2, 0xFF), (0x8E, 0xB6, 0xFF)
# facing: (colour at the bottom of the block, colour at the top)
BANDS = {"south": (HORIZON, HORIZON), "west": (HORIZON, MIDDLE), "north": (MIDDLE, HIGH), "east": (HIGH, HIGH)}
FACES = ("down", "up", "north", "south", "west", "east")


def write(rel, data):
    p = PACK / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data, indent=2) + "\n")


def main():
    shutil.rmtree(PACK, ignore_errors=True)
    write("pack.mcmeta", {"pack": {"description": "Sky for immersive portals", "min_format": [97, 1], "max_format": [97, 1]}})
    tex = PACK / "assets/portals/textures/block"
    tex.mkdir(parents=True)
    for facing, (low, high) in BANDS.items():
        im = Image.new("RGB", (16, 16))
        for y in range(16):
            k = (15.5 - y) / 16
            im.paste(tuple(round(a + (b - a) * k) for a, b in zip(low, high)), (0, y, 16, y + 1))
        im.save(tex / f"sky_{facing}.png")
        write(f"assets/portals/models/block/sky_{facing}.json", {
            "ambientocclusion": False,
            "textures": {"sky": f"portals:block/sky_{facing}", "particle": "#sky"},
            "elements": [{
                "from": [0, 0, 0], "to": [16, 16, 16],
                # full brightness on every side, at any light level
                "shade_direction_override": "up", "light_emission": 15,
                "faces": {f: {"texture": "#sky", "cullface": f} for f in FACES},
            }],
        })
    write("assets/minecraft/blockstates/orange_glazed_terracotta.json",
          {"variants": {f"facing={f}": {"model": f"portals:block/sky_{f}"} for f in BANDS}})

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for p in sorted(x for x in PACK.rglob("*") if x.is_file()):
            z.writestr(zipfile.ZipInfo(p.relative_to(PACK).as_posix()), p.read_bytes(), zipfile.ZIP_DEFLATED)
    data = buf.getvalue()
    BUILD.mkdir(exist_ok=True)
    for old in BUILD.glob("portals-pack-*.zip"):
        old.unlink()
    out = BUILD / f"portals-pack-{hashlib.sha1(data).hexdigest()[:12]}.zip"
    out.write_bytes(data)
    print(out.relative_to(ROOT), len(data), "bytes")


if __name__ == "__main__":
    main()
