"""Walks a fake player around and through portals, running the compiled code, and
checks by raycast that the client shows exactly what a real portal would."""
import math, os, random, sys
from dfsim import Sim, Player, SOLIDLESS

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
rnd = random.Random(4)
DIRS = {0: (0, 1), 1: (-1, 0), 2: (0, -1), 3: (1, 0)}
TURN = ["south", "west", "north", "east"]


def scenery(sim, cx, cz, floor, r=26):
    for x in range(cx - r, cx + r + 1):
        for z in range(cz - r, cz + r + 1):
            sim.world[(x, 49, z)] = floor
            q = rnd.random()
            if q < 0.05 and max(abs(x - cx), abs(z - cz)) > 5:
                for y in range(50, 50 + rnd.randint(1, 8)):
                    sim.world[(x, y, z)] = rnd.choice(["oak_log", "bricks", "glass", "gold_block"])
            elif q < 0.08 and max(abs(x - cx), abs(z - cz)) > 5:
                sim.world[(x, 50, z)] = "oak_stairs"
                sim.states[(x, 50, z)] = f"facing={rnd.choice(TURN)},half=bottom"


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


def real(sim, c):
    st = sim.states.get(c)
    return sim.mat(c) + (";" + st if st and sim.mat(c) != "air" else "")


def same(a, b):
    """Compares blocks, allowing for hidden default states."""
    key = lambda s: (s.split(";")[0], frozenset(t for t in s.split(";")[1].split(",") if t != "facing=north") if ";" in s else frozenset())
    return a == b if "glazed" in a + b else key(a) == key(b)


def turned(cell, k):
    if ";" not in cell:
        return cell
    m, st = cell.split(";")
    return m + ";" + ",".join("facing=" + TURN[(TURN.index(t[7:]) + k) % 4] if t.startswith("facing=") else t for t in st.split(","))


def ray(o, d, far):
    """Cells along a ray (grid walk)."""
    c = [math.floor(v) for v in o]
    step = [1 if v > 0 else -1 for v in d]
    tmax = [((c[i] + (d[i] > 0)) - o[i]) / d[i] if d[i] else 1e9 for i in range(3)]
    t = 0
    while t < far:
        yield tuple(c), t
        i = tmax.index(min(tmax))
        t = tmax[i]
        tmax[i] += abs(1 / d[i])
        c[i] += step[i]


def look(sim, pl, a, b, rays=250, fov=None):
    """Returns (through, outside, wrong) ray counts for the player's view of portal a."""
    sideN, upN, downN, depth = 8, 6, 4, 16
    o = (pl.x, pl.y + 1.62, pl.z)
    el = a.local(o)
    sgn = 1 if el[2] < 0 or fov else -1   # lag checks always come from the front
    k = (a.dir - b.dir + 2) % 4
    through = outside = wrong = 0
    for _ in range(rays):
        # aim near the portal, frame and a bit more
        tr, tv = rnd.uniform(-a.w / 2 - 3, a.w / 2 + 3), rnd.uniform(-2, a.h + 3)
        tgt = a.world(tr, tv, rnd.uniform(-.5, .5))
        d = [tgt[i] - o[i] for i in range(3)]
        n = math.hypot(*d) or 1
        d = [v / n + 1e-7 for v in d]
        if fov and abs(d[0] * a.f[0] + d[2] * a.f[1]) < math.cos(math.radians(fov)):
            continue   # further to the side than a player facing the portal can see
        if fov and d[0] * a.f[0] + d[2] * a.f[1] < 0:
            continue
        entered = el[2] > -.5 and abs(el[0]) < a.w / 2
        for c, t in ray(o, d, 40):
            mid = (c[0] + .5, c[1] + .5, c[2] + .5)
            r, v, f = a.local(mid)
            layer = round(f * sgn)
            if layer == 0 and abs(r) < a.w / 2 and 0 < v < a.h:
                entered = True
                continue
            client = pl.fake.get(c, real(sim, c))
            if layer >= 1 and entered:
                i, j = r + a.w / 2 + sideN, v + downN
                W, H = a.w + 2 * sideN, a.h + upN + downN
                q = b.world(-r, v, -f)
                want = turned(real(sim, tuple(math.floor(x) for x in q)), k)
                edge = not (1 <= i < W - 1 and 1 <= j < H - 1) or layer == depth
                if edge and want.split(";")[0] in SOLIDLESS + ("glass", "oak_stairs"):
                    want = "orange_glazed_terracotta;facing=" + ("east" if v >= 7 or j >= H - 1 else {6: "north", 5: "west"}.get(math.floor(v), "south"))
            else:
                want = real(sim, c)
            if not same(client, want):
                wrong += 1
                if os.environ.get("SHOW"):
                    print("wrong", c, "local", (r, v, f), "client", client, "want", want, "entered", entered, "eye", el)
                break
            if want.split(";")[0] not in ("air", "glass"):
                break
        through += entered
        outside += not entered
    return through, outside, wrong


def scenario(yaw_b, size, ping=0):
    sim = Sim(ROOT)
    scenery(sim, 0, 0, "grass_block")
    scenery(sim, 100, 0, "sandstone")
    pl = Player(0.5, 50, -2.5, 0)
    pl.ping = ping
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
    peak = 0
    while ("unsaved", "ip.ready a") not in sim.vars or sim.vars[("unsaved", "ip.ready a")] != 1:
        before = sim.ops
        sim.step()
        peak = max(peak, sim.ops - before)
        ticks += 1
        assert ticks < 5000
    sim.step(20)
    recs = sim.vars[("saved", "ip.portals")]
    a, b = Portal(recs["a"]), Portal(recs["b"])
    tot = [0, 0, 0]
    lag = [0, 0, 0]

    def check(p, q, n=250):
        for i, v in enumerate(look(sim, pl, p, q, n)):
            tot[i] += v
    check(a, b)

    # wander in front, keeping clear of the portal
    worst = sent = steps = ops = 0
    ang = 0
    while steps < 220:
        ang += rnd.uniform(-.5, .5)
        nx, nz = pl.x + math.cos(ang) * .22, pl.z + math.sin(ang) * .22
        if abs(nx - .5) > 9 or not -12 < nz < -0.2:
            ang += 1
            continue
        pl.x, pl.z = nx, nz
        pl.y = 50 + abs(math.sin(steps / 9)) * 0.8 if steps % 40 > 20 else 50
        o, m = sim.ops, sim.sent
        sim.step()
        ops += sim.ops - o
        sent += sim.sent - m
        worst = max(worst, sim.ops - o)
        steps += 1
        if steps % 4 == 0:
            check(a, b, 120)
    pl.y = 50
    sim.step(3)
    o = sim.ops
    sim.step(20)
    idle = (sim.ops - o) / 20

    # leave, and come back round the other side
    pl.x, pl.z = 0.5, -60
    sim.step(40)
    assert not pl.fake, "blocks left behind out of range"
    pl.x, pl.z, pl.yaw = a.c[0], a.c[2] - 4, 0
    sim.step(40)
    check(a, b)

    # walk through, forwards, and look at every step
    h = pl.hops
    for _ in range(30):
        was = (pl.x, pl.y, pl.z)
        pl.z += .216
        bx = a.local((pl.x, pl.y, pl.z))
        sim.step()
        if pl.hops > h:
            break
        check(a, b, 150)
    assert pl.hops == h + 1, "did not teleport"
    r, v, f = b.local((pl.x, pl.y, pl.z))
    assert abs(r + bx[0]) < .02 and abs(v - bx[1]) < .01, (r, v, bx)
    assert f < 0 and (ping or abs(f + bx[2]) < .03), (f, bx)
    want_yaw = (90 * (b.dir + 2)) % 360
    assert pl.yaw % 360 == want_yaw, (pl.yaw, want_yaw)
    check(b, a)
    sim.step(40)
    check(b, a)
    # keep walking away, then turn back through
    d = b.f
    for _ in range(12):
        pl.x -= d[0] * .216
        pl.z -= d[1] * .216
        sim.step()
        check(b, a, 80)
    assert pl.hops == h + 1, "bounced back"
    for _ in range(40):
        pl.x += d[0] * .216
        pl.z += d[1] * .216
        sim.step()
        if pl.hops > h + 1:
            break
        check(b, a, 80)
    assert pl.hops == h + 2, "did not come back"
    sim.step(40)
    check(a, b)

    # With lag, the client looks from where it is now at blocks made for `late` ticks
    # ago, and is already past the middle before the teleport reaches it.
    late = round(ping / 50) + 2
    for dirx, dirz in [(0, .216), (.15, .15), (-.15, .15), (.05, .28), (.216, 0), (0, -.216)]:
        pl.x, pl.y, pl.z = a.c[0] - dirx * 12, 50, a.c[2] - .1 - dirz * 12
        if dirz <= 0:
            pl.z = a.c[2] - 2.2 - dirz * 8
        sim.step(40)
        h = pl.hops
        for _ in range(14):
            pl.x += dirx
            pl.z += dirz
            sim.step()
            if pl.hops > h:
                break
            back = (pl.x, pl.z)
            pl.x += dirx * late
            pl.z += dirz * late
            for i, v in enumerate(look(sim, pl, a, b, 60, fov=72)):
                lag[i] += v
            pl.x, pl.z = back

    # a block changes on the far side
    pl.x, pl.z = .5, -3.5
    sim.step(10)
    spot = tuple(math.floor(x) for x in b.world(0, 1.5, -3))
    from dfsim import Loc
    pl.clicked = Loc(spot[0] + .5, spot[1] + .5, spot[2] + .5)
    sim.fire("PlaceBlock", pl)
    sim.world[spot] = "diamond_block"
    sim.step(60)
    assert "diamond_block" in pl.fake.values(), "edit not shown"
    check(a, b)
    sim.world.pop(spot)
    sim.fire("BreakBlock", pl)
    sim.step(60)
    assert "diamond_block" not in pl.fake.values(), "edit not removed"
    check(a, b)
    pl.command = "portal unlink a"
    sim.fire("Command", pl)
    sim.step(20)
    assert not pl.fake, "blocks left behind after unlink"
    print(f"b facing {yaw_b:4} size {size} ping {ping:3}: {tot[0]} rays through, {tot[1]} past, {tot[2]} wrong | walking with lag: {lag[2]} of {sum(lag[:2])} wrong | "
          f"build {ticks} ticks, peak {peak} ops | moving {ops / steps:.0f} ops {sent / steps:.1f} sends/tick, worst {worst} | idle {idle:.0f} ops")
    return tot[2]


if __name__ == "__main__":
    bad = 0
    for yaw, size, ping in [(180, (3, 3), 0), (0, (3, 3), 0), (90, (3, 3), 120), (-90, (2, 3), 0), (180, (4, 5), 120)]:
        bad += scenario(yaw, size, ping)
    sys.exit(1 if bad else 0)
