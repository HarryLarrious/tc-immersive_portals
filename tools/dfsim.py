"""A small DiamondFire interpreter: just enough to run this project's compiled code offline.

It is strict where DiamondFire is silent: reading past a list or a missing dict
key raises, because here that is always a bug.
"""
import base64, gzip, json, math, re, subprocess, sys

CHECK = "~/.claude/skills/terracotta/scripts/tc-check.sh"


def r3(x):
    if isinstance(x, bool) or x != x or math.isinf(x):
        raise ArithmeticError(f"bad number {x}")
    x = round(x, 3)
    return int(x) if x == int(x) else x


class Loc:
    __slots__ = ("x", "y", "z", "pitch", "yaw")

    def __init__(s, x, y, z, pitch=0, yaw=0):
        s.x, s.y, s.z, s.pitch, s.yaw = x, y, z, pitch, yaw

    def block(s):
        return (math.floor(s.x), math.floor(s.y), math.floor(s.z))


def balanced(s, i):
    """Index just past the ')' matching the '(' at s[i - 1]."""
    depth = 1
    while depth:
        depth += {"(": 1, ")": -1}.get(s[i], 0)
        i += 1
    return i


def parts(s):
    """Split text into literals, ('var', template) and ('math', template)."""
    out, i, lit = [], 0, ""
    while i < len(s):
        for tag in ("var", "math"):
            if s.startswith(f"%{tag}(", i):
                end = balanced(s, i + len(tag) + 2)
                if lit:
                    out.append(lit)
                    lit = ""
                out.append((tag, s[i + len(tag) + 2:end - 1]))
                i = end
                break
        else:
            if s.startswith("%uuid", i):
                if lit:
                    out.append(lit)
                    lit = ""
                out.append(("uuid", ""))
                i += 5
            else:
                lit += s[i]
                i += 1
    if lit:
        out.append(lit)
    return out


def text(v):
    return str(v)


class Frame:
    def __init__(s, sim, player):
        s.sim, s.player, s.line, s.ref = sim, player, {}, {}


def template(s):
    ps = []
    for p in parts(s):
        if isinstance(p, str):
            ps.append(p)
        elif p[0] == "uuid":
            ps.append(lambda f: f.player.uuid)
        elif p[0] == "var":
            name = template(p[1])
            ps.append(lambda f, n=name: text(f.sim.lookup(f, n(f))))
        else:
            m = mathexp(p[1])
            ps.append(lambda f, m=m: text(m(f)))
    if len(ps) == 1 and isinstance(ps[0], str):
        return lambda f, s=ps[0]: s
    if len(ps) == 1:
        return ps[0]
    return lambda f: "".join(p if isinstance(p, str) else p(f) for p in ps)


def mathexp(s):
    """%math works left to right, as DiamondFire's does."""
    toks = []
    for p in parts(s):
        if isinstance(p, str):
            toks += re.findall(r"\d+\.?\d*|\.\d+|[-+*/%]", p)
        elif p[0] == "math":
            toks.append(mathexp(p[1]))
        else:
            name = template(p[1])
            toks.append(lambda f, n=name: num(f.sim.lookup(f, n(f))))
    vals, ops, neg = [], [], False
    for t in toks:
        if isinstance(t, str) and t in "+-*/%":
            if len(ops) == len(vals):
                neg = not neg if t == "-" else neg
            else:
                ops.append(t)
            continue
        v = (lambda f, c=float(t): c) if isinstance(t, str) else t
        if neg:
            v, neg = (lambda f, v=v: -v(f)), False
        vals.append(v)

    def run(f):
        a = vals[0](f)
        for o, b in zip(ops, vals[1:]):
            b = b(f)
            a = r3(a + b if o == "+" else a - b if o == "-" else a * b if o == "*"
                   else a / b if o == "/" else math.fmod(a, b))
        return r3(a)
    return run


def num(v):
    if isinstance(v, (int, float)):
        return v
    raise TypeError(f"expected a number, got {v!r}")


SOLIDLESS = ("air", "cave_air", "void_air", "water", "short_grass", "torch", "wall_torch")


class Block:
    __slots__ = ("op", "args", "tags", "body", "orelse", "data", "neg", "sub")


class Sim:
    def __init__(s, project):
        import os
        out = subprocess.run([os.path.expanduser(CHECK), "--templates", project], capture_output=True, text=True)
        if out.returncode:
            sys.exit(out.stderr)
        s.vars, s.funcs, s.procs, s.events = {}, {}, {}, {}
        s.threads, s.tick, s.world, s.players, s.msgs = [], 0, {}, [], []
        s.states, s.ops, s.sent = {}, 0, 0
        # text displays: uuid -> {"at": Loc, "text": str, "tags": {}, ...}
        s.ents, s.sel, s.last, s.nextId = {}, [], None, 0
        for l in out.stdout.split():
            bl = json.loads(gzip.decompress(base64.b64decode(l)))["blocks"]
            head = bl[0]
            body, _ = s.build(bl, 1)
            if head["block"] == "func":
                ps = [a["item"]["data"] for a in head["args"]["items"] if a["item"]["id"] == "pn_el"]
                s.funcs[head["data"]] = (ps, body)
            elif head["block"] == "process":
                s.procs[head["data"]] = body
            else:
                s.events[head["action"]] = body

    # ---- parsing
    def arg(s, it):
        d, k = it["data"], it["id"]
        if k == "num":
            return mathexp(d["name"]) if "%" in d["name"] else (lambda f, c=r3(float(d["name"])): c)
        if k in ("txt", "comp"):
            return template(d["name"])
        if k == "var":
            name, scope = template(d["name"]), d["scope"]
            g = lambda f: s.get(f, scope, name(f))
            g.var = (scope, name)
            return g
        if k == "vec":
            return lambda f: [float(d["x"]), float(d["y"]), float(d["z"])]
        if k == "loc":
            q = d["loc"]
            return lambda f: Loc(q["x"], q["y"], q["z"], q["pitch"], q["yaw"])
        if k == "g_val":
            if d["type"] == "UUID" and d.get("target") == "LastEntity":
                return lambda f: s.last
            return lambda f: s.value(f, d["type"])
        if k == "item":
            return lambda f, m=d["item"]: m
        raise NotImplementedError(it)

    def build(s, bl, i):
        out = []
        while i < len(bl):
            b = bl[i]
            if b["id"] == "bracket":
                if b["direct"] == "close":
                    return out, i + 1
                i += 1
                continue
            if b["block"] == "else":
                out[-1].orelse, i = s.build(bl, i + 2)
                continue
            n = Block()
            n.op = (b["block"], (b.get("action") or "").strip())
            n.data = b.get("data")
            n.neg, n.sub = b.get("attribute") == "NOT", b.get("subAction")
            n.args, n.tags, n.body, n.orelse = [], {}, None, None
            for a in b.get("args", {}).get("items", []):
                if a["item"]["id"] == "bl_tag":
                    n.tags[a["item"]["data"]["tag"]] = a["item"]["data"]["option"]
                elif a["item"]["id"] != "hint":
                    n.args.append(s.arg(a["item"]))
            i += 1
            if b["block"] in ("repeat",) or b["block"].startswith("if_"):
                n.body, i = s.build(bl, i + 1)
            out.append(n)
        return out, i

    # ---- variables
    def get(s, f, scope, name, default=0):
        if scope == "line":
            if name in f.ref:
                return s.get(*f.ref[name])
            return f.line.get(name, default)
        return s.vars.get((scope, name), default)

    def put(s, f, scope, name, v):
        if scope == "line":
            if name in f.ref:
                return s.put(*f.ref[name], v)
            f.line[name] = v
        else:
            s.vars[(scope, name)] = v

    def lookup(s, f, name):
        if name in f.ref or name in f.line:
            return s.get(f, "line", name)
        for sc in ("unsaved", "saved", "local"):
            if (sc, name) in s.vars:
                return s.vars[(sc, name)]
        return 0

    def value(s, f, k):
        p = f.player
        return {"Eye Location": lambda: Loc(r3(p.x), r3(p.y + 1.62), r3(p.z), 0, p.yaw),
                "Location": lambda: Loc(r3(p.x), r3(p.y), r3(p.z), 0, p.yaw),
                "Ticks Since Startup": lambda: s.tick, "CPU Usage": lambda: 5,
                "Ping": lambda: p.ping, "Velocity": lambda: [0, -0.08, 0],
                "Event Command": lambda: p.command,
                "Event Block Location": lambda: p.clicked}[k]()

    # ---- running
    def mat(s, b):
        return s.world.get(b, "air")

    def cond(s, f, op, a, n):
        v = [x(f) for x in a]
        if op == "=":
            return v[0] == v[1]
        if op == "!=":
            return v[0] != v[1]
        if op in ("<", ">", "<=", ">="):
            x, y = num(v[0]), num(v[1])
            return {"<": x < y, ">": x > y, "<=": x <= y, ">=": x >= y}[op]
        if op == "VarExists":
            sc, nm = a[0].var
            return s.get(f, sc, nm(f), None) is not None
        if op == "Contains":
            return any(t in v[0] for t in v[1:])
        if op == "ListContains":
            assert isinstance(v[0], list), v
            return any(t in v[0] for t in v[1:])
        if op == "DictHasKey":
            return v[1] in v[0]
        if op == "BlockIsSolid":
            return v[0] not in SOLIDLESS
        if op == "HasPermission":
            return True
        raise NotImplementedError(op)

    def run(s, f, body):
        """Runs blocks. Returns None, ('ret', n), 'break', 'skip' or 'end'."""
        for n in body:
            s.ops += 1
            kind, op = n.op
            if kind == "set_var":
                s.setvar(f, op, n)
            elif kind.startswith("if_"):
                if s.cond(f, op, n.args, n) != n.neg:
                    r = yield from s.run(f, n.body)
                elif n.orelse is not None:
                    r = yield from s.run(f, n.orelse)
                else:
                    r = None
                if r:
                    return r
            elif kind == "repeat":
                for _ in s.loop(f, op, n):
                    r = yield from s.run(f, n.body)
                    if r == "break":
                        break
                    if r and r != "skip":
                        return r
            elif kind == "call_func":
                ps, fb = s.funcs[n.data]
                g = Frame(s, f.player)
                for p, a in zip(ps, n.args):
                    if p["type"] == "var":
                        sc, nm = a.var
                        g.ref[p["name"]] = (f, sc, nm(f))
                    else:
                        v = a(f)
                        want = {"num": (int, float), "txt": str, "list": list, "dict": dict, "loc": Loc}.get(p["type"])
                        assert want is None or isinstance(v, want), (n.data, p, v)
                        g.line[p["name"]] = list(v) if isinstance(v, list) else v
                assert len(n.args) >= len([p for p in ps if not p["optional"]]), n.data
                r = yield from s.run(g, fb)
                if r == "end":
                    return r
                if isinstance(r, tuple) and r[1] > 1:
                    return ("ret", r[1] - 1)
                if r in ("break", "skip"):
                    return r
            elif kind == "start_process":
                s.threads.append(s.run(Frame(s, f.player), s.procs[n.data]))
            elif kind == "control":
                if op == "Wait":
                    for _ in range(int(n.args[0](f)) if n.args else 1):
                        yield
                elif op == "Return":
                    return ("ret", 1)
                elif op == "ReturnNTimes":
                    return ("ret", int(n.args[0](f)))
                else:
                    return {"StopRepeat": "break", "Skip": "skip", "End": "end"}[op]
            else:
                s.action(f, op, n)

    def loop(s, f, op, n):
        a = n.args
        if op == "Forever":
            while True:
                yield
        if op == "While":
            while s.cond(f, n.sub.strip(), a, n) != n.neg:
                s.ops += 1
                yield
        if op == "Multiple":
            for i in range(1, int(math.floor(a[-1](f))) + 1):
                if len(a) == 2:
                    s.assign(f, a[0], i)
                yield
        if op == "ForEach":
            for v in list(a[1](f)):
                s.assign(f, a[0], v)
                yield
        if op == "ForEachEntry":
            for k, v in list(a[2](f).items()):
                s.assign(f, a[0], k)
                s.assign(f, a[1], v)
                yield

    def assign(s, f, a, v):
        sc, nm = a.var
        s.put(f, sc, nm(f), v)

    def setvar(s, f, op, n):
        a, t = n.args, n.tags
        if op == "PurgeVars":
            for x in a:
                for sc in ("unsaved", "saved", "local"):
                    s.vars.pop((sc, x(f)), None)
            return
        # lists and dicts are values in DiamondFire: copy on write
        if op in ("AppendValue", "InsertListValue", "SetListValue", "RemoveListIndex", "SetDictValue", "RemoveDictEntry"):
            cur = a[0](f)
            v = [x(f) for x in a[1:]]
            if op == "AppendValue":
                cur = (cur if isinstance(cur, list) else []) + v
                assert len(cur) <= 10000
            elif op == "InsertListValue":
                cur = list(cur)
                cur.insert(int(v[0]) - 1, v[1])
            elif op == "SetListValue":
                assert 1 <= v[0] <= len(cur), (v, len(cur))
                cur = list(cur)
                cur[int(v[0]) - 1] = v[1]
            elif op == "RemoveListIndex":
                cur = list(cur)
                del cur[int(v[0]) - 1]
            elif op == "SetDictValue":
                cur = dict(cur)
                cur[v[0]] = v[1]
            else:
                cur = dict(cur)
                cur.pop(v[0], None)
            return s.assign(f, a[0], cur)
        v = [x(f) for x in a[1:]]
        if op == "=":
            r = v[0] if v else s.get(f, a[0].var[0], a[0].var[1](f))
        elif op in ("+", "-", "x", "/"):
            r = num(v[0])
            for y in v[1:]:
                r = r3(r + y if op == "+" else r - y if op == "-" else r * y if op == "x" else r / y)
            if op == "+" and len(v) == 0:
                raise NotImplementedError
        elif op in ("+=", "-="):
            cur = num(a[0](f))
            x = sum(v) if v else 1
            r = r3(cur + x if op == "+=" else cur - x)
        elif op == "GetDictValue":
            r = v[0][v[1]]
        elif op == "GetListValue":
            assert 1 <= v[1] <= len(v[0]) and v[1] == int(v[1]), (v[1], len(v[0]))
            r = v[0][int(v[1]) - 1]
        elif op == "CreateList":
            r = v
        elif op == "CreateDict":
            r = dict(zip(v[0], v[1])) if v else {}
        elif op == "GetCoord":
            r = r3({"X": v[0].x, "Y": v[0].y, "Z": v[0].z, "Pitch": v[0].pitch, "Yaw": v[0].yaw}[t["Coordinate"]])
        elif op == "RoundNumber":
            r = {"Floor": math.floor, "Ceiling": math.ceil, "Nearest": round}[t["Round Mode"]](num(v[0]))
        elif op == "SetAllCoords":
            r = Loc(*v)
        elif op == "AbsoluteValue":
            r = abs(num(v[0]))
        elif op == "MaxNumber":
            r = max(map(num, v))
        elif op == "MinNumber":
            r = min(map(num, v))
        elif op == "ClampNumber":
            r = max(v[1], min(v[2], v[0]))
        elif op in ("ListLength", "GetDictSize", "StringLength"):
            r = len(v[0])
        elif op == "ReplaceString":
            r = v[0].replace(v[1], v[2])
        elif op == "SplitString":
            r = v[0].split(v[1])
        elif op == "JoinString":
            r = v[1].join(v[0]) if len(v) > 1 else "".join(v[0])
        elif op == "TrimString":
            r = v[0][int(v[1]) - 1:int(v[2]) if len(v) > 2 else None]
        elif op == "Exponent":
            r = r3(num(v[0]) ** num(v[1]))
        elif op in ("ParseMiniMessage", "ParseMiniMessageExpr"):
            r = v[0]   # kept as MiniMessage; the test reads it
        elif op == "String":
            r = "".join(text(x) for x in v)
        elif op == "ParseNumber":
            r = r3(float(v[0]))
        elif op == "SetItemType":
            r = v[-1]
        elif op == "GetBlockType":
            r = s.mat(v[0].block())
        elif op == "GetAllBlockData":
            full = s.states.get(v[0].block(), "")
            r = full if t["Hide Default"] == "False" else ",".join(x for x in full.split(",") if x != "facing=north")
        elif op == "GetValueIndex":
            r = v[0].index(v[1]) + 1 if v[1] in v[0] else 0
        elif op == "IndexOfSubstring":
            r = v[0].find(v[1]) + 1
        elif op == "SetVectorComp":
            r = list(v[0])
            r["XYZ".index(t["Component"])] = v[1]
        elif op == "GetVectorComp":
            r = r3(v[0]["XYZ".index(t["Component"])])
        else:
            raise NotImplementedError(op)
        s.assign(f, a[0], r)

    def action(s, f, op, n):
        v = [x(f) for x in n.args]
        p = f.player
        if op == "ResourcePack":
            return
        if op == "SpawnTextDisplay":
            s.nextId += 1
            s.last = "ent-%d" % s.nextId
            s.ents[s.last] = {"at": v[0], "text": v[1], "tags": {}}
            return
        if op == "EntityName":
            s.sel = [e for e in v if e in s.ents]
            return
        if op == "Reset":
            s.sel = []
            return
        if op == "EntitiesCond":
            assert n.sub.strip() == "HasCustomTag", n.sub
            s.sel = [k for k, e in s.ents.items() if v[0] in e["tags"]]
            return
        if n.op[0] == "entity_action":
            for k in s.sel:
                e = s.ents[k]
                if op == "Remove":
                    del s.ents[k]
                elif op == "SetCustomTag":
                    e["tags"][v[0]] = v[1]
                elif op == "TDisplayText":
                    e["text"] = v[0]
                else:
                    e[op] = (v, dict(n.tags))
            if op == "Remove":
                s.sel = []
            return
        if op == "SendMessage":
            s.msgs.append(v[0])
            return
        if op in ("DisplayBlock", "ClearDispBlock", "SetRegion"):
            locs = [x.block() for x in v if isinstance(x, Loc)]
            lo = [min(c) for c in zip(*locs)]
            hi = [max(c) for c in zip(*locs)]
            size = math.prod(b - a + 1 for a, b in zip(lo, hi))
            if op == "ClearDispBlock":
                assert size <= 500, size
            s.sent += 1
            for x in range(lo[0], hi[0] + 1):
                for y in range(lo[1], hi[1] + 1):
                    for z in range(lo[2], hi[2] + 1):
                        c = (x, y, z)
                        if op == "SetRegion":
                            s.world[c] = v[0]
                        elif op == "ClearDispBlock":
                            p.fake.pop(c, None)
                        else:
                            p.fake[c] = v[0] + (";" + ",".join(v[3]) if len(v) > 3 else "")
        elif op == "Teleport":
            p.x, p.y, p.z = v[0].x, v[0].y, v[0].z
            if n.tags["Keep Current Rotation"] == "False":
                p.yaw = v[0].yaw
            p.hops += 1
        elif op == "SetVelocity":
            p.vel = v[0]
        else:
            raise NotImplementedError(op)

    def fire(s, name, player=None):
        if name in s.events:
            g = s.run(Frame(s, player), s.events[name])
            for _ in g:
                s.threads.append(g)
                break

    def step(s, n=1):
        for _ in range(n):
            s.tick += 1
            live, s.threads = s.threads, []
            for g in live:
                for _ in g:
                    s.threads.append(g)
                    break


class Player:
    def __init__(s, x, y, z, yaw=0):
        s.uuid, s.x, s.y, s.z, s.yaw, s.ping = "player-1", x, y, z, yaw, 0
        s.fake, s.hops, s.command, s.vel, s.clicked = {}, 0, "", None, None
