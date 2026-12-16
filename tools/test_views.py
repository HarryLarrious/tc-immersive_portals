"""Runs the compiled plot code on a fake world, then plays the client's part.

The text displays it spawns are laid out the way 26.3 lays out text displays,
each glyph corner goes through a copy of shaders/text.vsh (in float32, with the
camera blocks away, like the GPU), and the faces that come out are ray-traced
from eyes in front of the portal, with text.fsh's clipping. Every ray must hit
the same block face (same glyph) as a ray through the real portal would.

Usage: python3 tools/test_views.py [scenario numbers]
"""
import math, os, random, re, sys
import numpy as np
from dfsim import Sim, Player

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DIRS = {0: (0, 1), 1: (-1, 0), 2: (0, -1), 3: (1, 0)}
TURN = ["south", "west", "north", "east"]
FACES = ["down", "up", "north", "south", "west", "east"]
NORMALS = [(0, -1, 0), (0, 1, 0), (0, 0, -1), (0, 0, 1), (-1, 0, 0), (1, 0, 0)]
DEPTH, SIDE, UP, DOWN = 24, 12, 10, 6
F32 = np.float32

# ---------------------------------------------------------------- block table

TABLE = {}
for chunk in re.findall(r'"(.*?)"', open(os.path.join(ROOT, "tc/blocks.tc"), encoding="utf-8").read()):
    for e in chunk.split(";"):
        if "|" in e:
            k, v = e.split("|")
            TABLE[k] = v


def entry(cell):
    if cell == "air":
        return ""
    mat, st = cell.split(";")
    props = dict(p.split("=") for p in st.split(",") if "=" in p)
    key = mat + "".join(f",{p}={props[p]}" for p in ("axis", "facing", "half", "type", "layers") if p in props)
    return TABLE.get(key, TABLE.get(mat, ""))


# ---------------------------------------------------------------- world

def scenery(sim, cx, cz, floor, rnd, r=30):
    kinds = [("oak_log", "axis=y"), ("bricks", ""), ("glass", ""), ("gold_block", ""),
             ("oak_slab", "type=bottom,waterlogged=false"), ("furnace", "facing=north,lit=false"),
             ("oak_stairs", "facing=east,half=bottom,shape=straight,waterlogged=false"),
             ("oak_leaves", "distance=7,persistent=true,waterlogged=false"), ("short_grass", "")]
    for x in range(cx - r, cx + r + 1):
        for z in range(cz - r, cz + r + 1):
            sim.world[(x, 49, z)] = floor[0]
            sim.states[(x, 49, z)] = floor[1]
            q = rnd.random()
            if max(abs(x - cx), abs(z - cz)) <= 5:
                continue
            if q < 0.06:
                mat, st = rnd.choice(kinds)
                if mat == "furnace":
                    st = f"facing={rnd.choice(TURN)},lit=false"
                top = 51 if mat in ("short_grass", "oak_slab") else 50 + rnd.randint(1, 8)
                for y in range(50, top):
                    sim.world[(x, y, z)] = mat
                    sim.states[(x, y, z)] = st
            elif q < 0.08:
                sim.world[(x, 49, z)] = "water"
                sim.states[(x, 49, z)] = "level=0"


def real(sim, c):
    m = sim.mat(c)
    return "air" if m == "air" else m + ";" + sim.states.get(c, "")


def turned(cell, k):
    if cell == "air":
        return cell
    m, st = cell.split(";")
    out = []
    for t in st.split(","):
        if t.startswith("facing=") and t[7:] in TURN:
            t = "facing=" + TURN[(TURN.index(t[7:]) + k) % 4]
        elif t.startswith("axis=") and k % 2 == 1 and t[5:] in "xz":
            t = "axis=" + ("z" if t[5:] == "x" else "x")
        out.append(t)
    return m + ";" + ",".join(out)


class Portal:
    def __init__(s, rec):
        s.c = (rec["x"], rec["y"], rec["z"])
        s.f, s.r = DIRS[rec["dir"]], DIRS[(rec["dir"] + 1) % 4]
        s.dir, s.w, s.h = rec["dir"], rec["w"], rec["h"]

    def local(s, p):
        x, z = p[0] - s.c[0], p[2] - s.c[2]
        return x * s.r[0] + z * s.r[1], p[1] - s.c[1], x * s.f[0] + z * s.f[1]

    def world(s, r, v, f):
        return s.c[0] + s.r[0] * r + s.f[0] * f, s.c[1] + v, s.c[2] + s.r[1] * r + s.f[1] * f


# ---------------------------------------------------------------- client side

UNIT = 0.025 * 0.002


def glyph_corners(ent):
    """World corners (TL, BL, BR, TR) and colour of every glyph, laid out like DisplayRenderer."""
    head = "<font:portals:faces>"
    text = ent["text"]
    assert text.startswith(head), text[:40]
    lines = text[len(head):].split("<br>")[1:]
    assert len(lines) <= 300
    assert len(text) < 10000, len(text)
    n = len(lines) + 1
    height = 10 * n - 1
    a = ent["at"]
    out = []
    for i, ln in enumerate(lines, start=1):
        m = re.fullmatch(r"<c:#([0-9a-f]{6})>(.)</c>", ln)
        assert m, ln
        corners = []
        for lx, ly in ((0, 10 * i + 2), (0, 10 * i + 7), (5, 10 * i + 7), (5, 10 * i + 2)):
            corners.append((a.x + UNIT * (lx + 1 - 10), a.y - UNIT * (ly - height), a.z))
        out.append((corners, m.group(1), m.group(2)))
    return out


FACE_O = [(0, 0, 1), (0, 1, 0), (1, 1, 0), (0, 1, 1), (0, 1, 0), (1, 1, 1)]
FACE_R = [(1, 0, 0), (1, 0, 0), (-1, 0, 0), (1, 0, 0), (0, 0, 1), (0, 0, -1)]
FACE_D = [(0, 0, -1), (0, 0, 1), (0, -1, 0), (0, -1, 0), (0, -1, 0), (0, -1, 0)]
CROSS_O = [(0.15, 1, 0.15), (0.85, 1, 0.85), (0.15, 1, 0.85), (0.85, 1, 0.15)]
CROSS_R = [(0.7, 0, 0.7), (-0.7, 0, -0.7), (0.7, 0, -0.7), (-0.7, 0, 0.7)]


def vertex(world, colour, cam):
    """text.vsh for one vertex, in float32. Returns (camera-relative position, info)."""
    cam_block = np.floor(np.array(cam))
    offset = (cam_block - np.array(cam)).astype(F32)            # CameraOffset
    pos = (np.array(world) - np.array(cam)).astype(F32)         # Position
    rel = pos - offset
    anchor = np.floor(rel)
    fr = rel - anchor
    w = int(round((fr[0] - F32(0.2)) / F32(0.01))) + 1
    zc = (fr[2] - F32(0.2)) / F32(0.01)
    axis_x = 1 if zc > 29.5 else 0
    h = int(round(zc - 30 * axis_x)) + 1
    ox = (fr[0] - F32(0.2 + 0.01 * (w - 1))) / F32(UNIT)
    cx = 1 if ox > -6.5 else 0
    cy = 1 if math.fmod(float((fr[1] - F32(0.05)) / F32(UNIT)), 10.0) < 4.5 else 0
    r, g, b = (int(colour[i:i + 2], 16) for i in (0, 2, 4))
    cell = np.array([(r & 63) - 32, (b & 63) - 32, (g & 63) - 32], dtype=F32)
    shape = ((r >> 6) & 1) | (((g >> 6) & 1) << 1)
    tint = r >> 7
    face = (g >> 7) | ((b >> 6) << 1)
    base = anchor + offset
    if face < 6:
        local = np.array(FACE_O[face], F32) + cx * np.array(FACE_R[face], F32) + cy * np.array(FACE_D[face], F32)
        y0, y1 = 0.0, 1.0
        if tint and shape == 3:
            y1 = 0.875
        elif shape == 1:
            y1 = 0.5
        elif shape == 2:
            y0 = 0.5
        elif shape == 3:
            y1 = 0.0625
        local[1] = y0 + (y1 - y0) * local[1]
        kind = 1
    elif face == 6:
        local = np.array(CROSS_O[shape], F32) + cx * np.array(CROSS_R[shape], F32) + cy * np.array((0, -1, 0), F32)
        kind = 1
    else:
        kind = 2
        nrm = np.array((1, 0, 0) if axis_x else (0, 0, 1), F32)
        plane_n = float(np.dot(base, nrm)) + 0.5
        cell_n = float(np.dot(base + cell, nrm))
        outward = -nrm if cell_n > plane_n else nrm
        right = np.cross(np.array((0, 1, 0), F32), outward)
        local = 400 * ((2 * cx - 1) * right + (1 - 2 * cy) * np.array((0, 1, 0), F32))
    p = base + cell + local
    lateral = base[2] if axis_x else base[0]
    info = (kind, axis_x, float((base[0] if axis_x else base[2]) + 0.5),
            (float(lateral), float(lateral + w), float(base[1]), float(base[1] + h)), face, tint, shape)
    return p.astype(np.float64), info, (cx, cy)


def decode_all(sim, cam):
    """Every face as (4 camera-relative corners, info, glyph)."""
    quads = []
    for ent in sim.ents.values():
        assert ent["TDisplayOpacity"][0] == [70]
        assert ent["DisplayScale"][0] == [0.002, 0.002, 0.002]
        assert ent["TDisplayAlign"][1]["Text Alignment"] == "Left"
        for corners, colour, ch in glyph_corners(ent):
            vs = [vertex(c, colour, cam) for c in corners]
            got = [v[2] for v in vs]
            assert got == [(0, 0), (0, 1), (1, 1), (1, 0)], got   # corners found right
            infos = {v[1] for v in vs}
            assert len(infos) == 1, infos
            quads.append(([v[0] for v in vs], vs[0][1], ch))
    return quads


def hit_quad(o, d, q):
    """Ray (camera at the origin, direction d) against a quad; returns t or None, and the edge distance."""
    p0, p1, p2, p3 = q
    e1, e2 = p3 - p0, p1 - p0
    n = np.cross(e1, e2)
    den = np.dot(n, d)
    if abs(den) < 1e-12:
        return None, 0
    t = np.dot(n, p0) / den
    if t <= 0:
        return None, 0
    x = t * d - p0
    a = np.dot(x, e1) / np.dot(e1, e1)
    b = np.dot(x, e2) / np.dot(e2, e2)
    if -1e-9 <= a <= 1 + 1e-9 and -1e-9 <= b <= 1 + 1e-9:
        edge = min(a, 1 - a, b, 1 - b) * min(math.sqrt(np.dot(e1, e1)), math.sqrt(np.dot(e2, e2)))
        return t, edge
    return None, 0


def clip(info, d, t):
    """text.fsh: the opening lies between the camera and the face."""
    kind, axis_x, plane, rect = info[:4]
    p = d * t
    pn = p[0] if axis_x else p[2]
    if pn * plane <= 0 or abs(pn) < abs(plane):
        return False
    hit = p * (plane / pn)
    side = hit[2] if axis_x else hit[0]
    return rect[0] <= side <= rect[1] and rect[2] <= hit[1] <= rect[3]


# ---------------------------------------------------------------- truth

def shape_box(e):
    shape = int(e[8])
    return {0: (0, 1), 1: (0, 0.5), 2: (0.5, 1), 3: (0, 0.0625), 5: (0, 0.875)}.get(shape)


def truth(sim, a, b, k, o, d):
    """What a real portal shows along the ray: ('face', cell, face, glyph), ('sky',) or None (unclear)."""
    lo, vo, fo = a.local(o)
    fd = d[0] * a.f[0] + d[2] * a.f[1]
    t0 = -fo / fd
    sgn = 1 if fd > 0 else -1
    start = o + d * (t0 + 1e-6)
    c = [math.floor(v) for v in start]
    step = [1 if v > 0 else -1 for v in d]
    tmax = [((c[i] + (d[i] > 0)) - start[i]) / d[i] if d[i] else 1e9 for i in range(3)]
    tcur = 0
    for _ in range(200):
        mid = (c[0] + .5, c[1] + .5, c[2] + .5)
        r, v, f = a.local(mid)
        layer = round(f * sgn)
        inside = 1 <= layer <= DEPTH and abs(r) < a.w / 2 + SIDE and -DOWN <= v < a.h + UP
        if layer >= 1 and not inside:
            return ("sky",)
        if layer >= 1:
            q = b.world(-r, v, -f)
            cell = turned(real(sim, tuple(math.floor(x) for x in q)), k)
            e = entry(cell)
            box = shape_box(e) if e else None
            if box:
                lo_b = np.array([c[0], c[1] + box[0], c[2]], float)
                hi_b = np.array([c[0] + 1, c[1] + box[1], c[2] + 1], float)
                with np.errstate(divide="ignore", invalid="ignore"):
                    t1 = (lo_b - start) / d
                    t2 = (hi_b - start) / d
                tn = np.minimum(t1, t2)
                tf = np.maximum(t1, t2)
                enter, leave = tn.max(), tf.min()
                if enter <= leave and leave > 0:
                    ax = int(tn.argmax())
                    face = FACES.index({0: ("west", "east"), 1: ("down", "up"), 2: ("north", "south")}[ax][0 if d[ax] > 0 else 1])
                    # too close to an edge to call
                    p = start + d * enter
                    others = [p[i] - lo_b[i] for i in range(3) if i != ax] + [hi_b[i] - p[i] for i in range(3) if i != ax]
                    if min(others) < 2e-3:
                        return None
                    return ("face", tuple(c), face, e[face], t0 + 1e-6 + enter)
        i = tmax.index(min(tmax))
        tcur = tmax[i]
        tmax[i] += abs(1 / d[i])
        c[i] += step[i]
    return ("sky",)


# ---------------------------------------------------------------- scenarios

def scenario(num, yaw_b, size):
    rnd = random.Random(num)
    sim = Sim(ROOT)
    scenery(sim, 0, 0, ("grass_block", "snowy=false"), rnd)
    scenery(sim, 100, 0, ("sandstone", ""), rnd)
    pl = Player(0.5, 50, -2.5, 0)
    sim.fire("PlotStartup")
    sim.fire("Join", pl)

    def say(c):
        pl.command = c
        sim.fire("Command", pl)
    say("portal new a %d %d" % size)
    pl.x, pl.z, pl.yaw = 100.5, 0.5, yaw_b
    say("portal new b %d %d" % size)
    pl.x, pl.z, pl.yaw = 0.5, -6.5, 0
    say("portal link a b")
    ticks = 0
    while True:
        sim.step(20)
        ticks += 20
        if sim.vars.get(("unsaved", "ip.jobs")) == [] and sim.vars.get(("unsaved", "ip.ready a")) == 1:
            break
        assert ticks < 20 * 600, "views never finished"
    recs = sim.vars[("saved", "ip.portals")]
    a, b = Portal(recs["a"]), Portal(recs["b"])
    k = (a.dir - b.dir + 2) % 4
    glyphs = sum(len(glyph_corners(e)) for e in sim.ents.values())
    print(f"scenario {num}: b faces {yaw_b}, {size[0]}x{size[1]}: built in {ticks / 20:.0f} s, "
          f"{len(sim.ents)} displays, {glyphs} faces")

    rays = wrong = unclear = 0
    kinds = {}
    if os.environ.get("SABOTAGE"):
        k = (k + 1) % 4
    for eye_n in range(12):
        side = 1 if eye_n % 2 else -1
        dist = rnd.uniform(1.0, 18.0)
        o = np.array(a.world(rnd.uniform(-4, 4), rnd.uniform(-1, 4), -side * dist), float)
        quads = decode_all(sim, o)
        for _ in range(60):
            tgt = np.array(a.world(rnd.uniform(-a.w / 2, a.w / 2), rnd.uniform(0, a.h), 0), float)
            d = tgt - o
            d /= np.linalg.norm(d)
            want = truth(sim, a, b, k, o, d)
            if want is None:
                unclear += 1
                continue
            best, got, near_edge = 1e18, None, False
            for qs, info, ch in quads:
                if info[4] == 6:
                    continue   # cross plants: the truth looks through them
                t, edge = hit_quad(None, d, [q for q in qs])
                if t is None or not clip(info, d, t):
                    continue
                if t < best:
                    best = t
                    if info[0] == 2:
                        got = ("sky",)
                    else:
                        got = ("face", info[4], ch)
                    near_edge = edge < 2e-3
            rays += 1
            kinds[want[0]] = kinds.get(want[0], 0) + 1
            want_cmp = ("sky",) if want[0] == "sky" else ("face", want[2], want[3])
            if got == want_cmp and want[0] == "face" and abs(best - want[4]) > 1e-3:
                got = ("face at", round(best, 4), "not", round(want[4], 4))
            if got != want_cmp and not near_edge:
                wrong += 1
                if os.environ.get("SHOW"):
                    print("  wrong: eye", o.round(2), "dir", d.round(3), "got", got, "want", want)
    print(f"  {rays} rays ({kinds}), {wrong} wrong, {unclear} on an edge")
    return wrong


if __name__ == "__main__":
    cases = [(180, (3, 3)), (0, (3, 3)), (90, (2, 3)), (-90, (4, 5))]
    pick = [int(x) for x in sys.argv[1:]] or range(len(cases))
    bad = sum(scenario(i, *cases[i]) for i in pick)
    sys.exit(1 if bad else 0)
