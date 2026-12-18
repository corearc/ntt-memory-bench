"""Validate the three independent inputs and serialize them for the C++ harness."""

import json
import math
from pathlib import Path

DEFAULT_Q = 1152921504577486849
DEFAULT_PSI = 787073698427430429
HERE = Path(__file__).resolve().parent


def read_json(path, keys):
    def check(pairs):
        obj = dict(pairs)
        if len(obj) != len(pairs):
            raise ValueError(f"duplicate key in {path}")
        return obj

    data = json.loads(Path(path).read_text(), object_pairs_hook=check)
    if not isinstance(data, dict) or data.keys() - set(keys):
        raise ValueError(f"{path} accepts only {', '.join(keys)}")
    return data


def bounded(name, x, lo, hi):
    if type(x) is not int or not lo <= x <= hi:
        raise ValueError(f"{name} must be an integer in [{lo}, {hi}]")
    return x


def prime(q):
    # Deterministic Miller-Rabin witness set for 64-bit integers.
    odd = q - 1
    shifts = 0
    while odd % 2 == 0:
        shifts += 1
        odd >>= 1
    for a in (2, 325, 9375, 28178, 450775, 9780504, 1795265022):
        if a % q == 0:
            continue
        y = pow(a, odd, q)
        if y in (1, q - 1):
            continue
        for _ in range(shifts - 1):
            y = y * y % q
            if y == q - 1:
                break
        else:
            return False
    return True


def generate(n, bits, count):
    primes = [DEFAULT_Q] if (n, bits) == (65536, 60) else []
    limit = 2**bits
    for q in range(limit - (limit - 2) % (2 * n) - 1, limit // 2 - 1, -2 * n):
        if len(primes) == count:
            break
        if q not in primes and prime(q):
            primes.append(q)
    if len(primes) != count:
        raise ValueError("too few NTT primes, increase modulus_bits")
    return primes


def generator(q, n):
    if (q, n) == (DEFAULT_Q, 65536):
        return DEFAULT_PSI
    for base in range(2, q):
        r = pow(base, (q - 1) // (2 * n), q)
        if pow(r, n, q) == q - 1:
            return r
    raise ValueError("missing root")


def profile(folder, value):
    path = Path(value)
    if path.is_file() or path.is_absolute() or len(path.parts) > 1 or path.suffix:
        return path
    return HERE / "configs" / folder / f"{value}.json"


def schedule(args):
    if args.schedule:
        if args.kernel is not None:
            raise ValueError("choose a positional schedule or --schedule")
        spec = read_json(
            profile("schedule", args.schedule),
            ["name", "distance", "interval", "target", "stages", "cross_stage", "V"],
        )
        name = spec.pop("name", None)
        if name not in ("baseline", "prefetch", "global_prefetch") or (name == "baseline" and spec):
            raise ValueError("invalid schedule profile")
        args.kernel = "prefetch_v1" if name == "prefetch" else name
        return spec
    args.kernel = args.kernel or "baseline"
    return {}


def twiddle_words(w):
    return 1 if w.get("layout", "single") == "single" else 2


def workload(args):
    keys = ["N", "L", "C", "B", "seed", "modulus_bits", "moduli", "roots", "layout", "modmul"]
    w = read_json(HERE / "configs/single.json", keys)
    if args.workload:
        w.update(read_json(profile("workload", args.workload), keys))
    # Explicit legacy layouts continue to select the two-table Shoup kernel.
    layout = args.layout or w.get("layout")
    modmul = args.modmul or w.get("modmul")
    if modmul is None:
        modmul = "shoup" if layout in ("soa", "aos") else "montgomery"
    if layout is None:
        layout = "single" if modmul == "montgomery" else "soa"
    if (modmul, layout) not in (("montgomery", "single"), ("shoup", "soa"), ("shoup", "aos")):
        raise ValueError("montgomery requires layout single; shoup requires layout soa or aos")
    w.update(modmul=modmul, layout=layout)
    for key, hi in zip("NLCB", [131072, 64, 3, 512]):
        if getattr(args, key) is not None:
            w[key] = getattr(args, key)
        bounded(key, w[key], 1, hi)
    n = w["N"]
    if n < 2 or n & (n - 1):
        raise ValueError("N must be a power of two >= 2")
    if isinstance(w["seed"], str):
        w["seed"] = int(w["seed"], 0)
    bounded("seed", w["seed"], 1, 2**64 - 1)
    bounded("modulus_bits", w["modulus_bits"], 3, 62)
    if "moduli" not in w:
        w["moduli"] = generate(n, w["modulus_bits"], w["L"])
    qs = w["moduli"]
    if (
        not isinstance(qs, list)
        or len(qs) != w["L"]
        or any(
            type(q) is not int or not 2 < q < 2**62 or q % (2 * n) != 1 or not prime(q) for q in qs
        )
        or len(set(qs)) != len(qs)
    ):
        raise ValueError("need L distinct primes below 2^62 congruent to 1 modulo 2N")
    if "roots" not in w:
        w["roots"] = [generator(q, n) for q in qs]
    roots = w["roots"]
    if (
        not isinstance(roots, list)
        or len(roots) != len(qs)
        or any(
            type(r) is not int or not 0 < r < q or pow(r, n, q) != q - 1 for r, q in zip(roots, qs)
        )
    ):
        raise ValueError("need a primitive 2N-th root for each modulus")
    return w


def policy(args, n, geometry=None):
    last = n.bit_length() - 2
    p = dict(distance=min(n, 4), interval=1, target="all", stages="all", cross_stage=True, V=64)
    if geometry and "vrf" in geometry:
        p.update(V=geometry["vrf"]["vector_length"], cross_stage=False)
    global_prefetch = getattr(args, "kernel", None) == "global_prefetch"
    if global_prefetch:
        p.update(distance=4, cross_stage=True)
    p.update(getattr(args, "schedule_options", {}))
    if args.prefetch:
        p.update(read_json(args.prefetch, p))
    for key in p:
        val = getattr(args, key if key == "cross_stage" else "prefetch_" + key)
        if val is not None:
            p[key] = val
    if p["stages"] == "all":
        p["stages"] = [0, last]
    stages = p["stages"]
    if not isinstance(stages, list) or len(stages) not in (1, 2):
        raise ValueError("stages expects one index or inclusive first and last")
    for s in stages:
        bounded("stage", s, 0, last)
    if (
        stages[0] > stages[-1]
        or p["target"] not in ("twiddle", "root", "shoup", "operand_pair", "all")
        or type(p["cross_stage"]) is not bool
    ):
        raise ValueError("bad stage range, target or cross_stage flag")
    bounded("V", p["V"], 1, 131072)
    if p["V"] & (p["V"] - 1):
        raise ValueError("V must be a power of two")
    bounded("interval", p["interval"], 1, n)
    if global_prefetch:
        if (
            not p["cross_stage"]
            or p["interval"] != 1
            or p["target"] != "all"
            or (stages[0], stages[-1]) != (0, last)
        ):
            raise ValueError(
                "global_prefetch requires all stages and operands, interval=1 and cross_stage=true"
            )
        p["global_prefetch"] = True
        p["reps"] = args.reps or 1
    bounded("distance", p["distance"], 0, 2**31 - 1 if global_prefetch else n)
    return p


TIMING_FIELDS = {
    "hbm": ("load_latency_cycles", "store_latency_cycles",
            "shared_bandwidth_bytes_per_cycle", "max_outstanding"),
    "vrf": ("read_latency_cycles", "read_ports", "read_ii_cycles",
            "write_latency_cycles", "write_ports", "write_ii_cycles", "port_width_bytes"),
    "compute": ("lanes", "montgomery_mul_latency_cycles", "modular_add_latency_cycles",
                "modular_sub_latency_cycles", "butterfly_ii_cycles"),
}


def timing_input(g, mode):
    if not mode:
        return "0\n"
    t = g["timing"]
    values = [t[unit][key] for unit, fields in TIMING_FIELDS.items() for key in fields]
    return f"1 {int(mode == 'serial')} " + " ".join(map(str, values)) + "\n"


def validate_timing(t, vector_bytes):
    if not isinstance(t, dict) or set(t) != set(TIMING_FIELDS) | {"clock_frequency_mhz"}:
        raise ValueError("invalid timing fields")
    bounded("clock_frequency_mhz", t["clock_frequency_mhz"], 1, 1000000)
    for unit, fields in TIMING_FIELDS.items():
        if not isinstance(t[unit], dict) or set(t[unit]) != set(fields):
            raise ValueError(f"invalid {unit} timing fields")
        for key in fields:
            bounded(key, t[unit][key], 1, 256 if key.endswith("_ports") else 2**24)
    if t["vrf"]["port_width_bytes"] % 8:
        raise ValueError("port_width_bytes must be a multiple of 8")
    h = t["hbm"]
    if min(h["load_latency_cycles"], h["store_latency_cycles"]) * h["shared_bandwidth_bytes_per_cycle"] < vector_bytes:
        raise ValueError("HBM latency must include bus service time")


def validate_explicit(g, w):
    """Reject unsupported policies instead of silently simulating a different machine."""
    if set(g) - {"prefetch", "timing"} != {"name", "element_bits", "vrf", "hbm"}:
        raise ValueError("expected name, element_bits, vrf and hbm")
    bounded("element_bits", g["element_bits"], 64, 64)
    v = g["vrf"]
    if not isinstance(v, dict) or set(v) != {
        "vector_length",
        "register_count",
        "allocation",
        "management",
        "temporary_registers",
        "in_place_update",
    }:
        raise ValueError("invalid vrf fields")
    if (
        v["allocation"] != "shared"
        or v["management"] != "explicit"
        or v["in_place_update"] is not True
    ):
        raise ValueError("VRF requires shared, explicit, in-place allocation")
    width = bounded("vector_length", v["vector_length"], 1, 131072)
    if width & (width - 1):
        raise ValueError("vector_length must be a power of two")
    capacity = bounded("register_count", v["register_count"], 1, 1048576)
    temp = bounded("temporary_registers", v["temporary_registers"], 0, capacity)
    coeff = 1 if w["N"] <= width else 2
    tables = 1 if w.get("layout") == "aos" and width >= 2 else twiddle_words(w)
    required = temp + coeff + tables
    if required > capacity:
        raise ValueError(
            f"VRF overflow: need at least {required} registers including {temp} temporary"
        )
    h = g["hbm"]
    if not isinstance(h, dict) or set(h) != {"load_bytes", "store_bytes", "alignment_bytes"}:
        raise ValueError("expected HBM load_bytes, store_bytes and alignment_bytes")
    for key, value in h.items():
        bounded(key, value, width * 8, width * 8)
    pf = g.get("prefetch", {"enabled": False, "distance": 0})
    if not isinstance(pf, dict) or set(pf) != {"enabled", "distance"} or pf["enabled"] is not False:
        raise ValueError("HBM/VRF baseline requires prefetch disabled")
    bounded("prefetch distance", pf["distance"], 0, 0)
    if "timing" in g:
        validate_timing(g["timing"], width * 8)
    return g


def geometry(path, w):
    coeff_size = math.prod(w[k] for k in "NLCB") * 8
    table_size = w["N"] * w["L"] * twiddle_words(w) * 8
    if not path:
        return dict(levels=[], coeff_base=0, table_base=coeff_size)
    g = read_json(
        path,
        ["name", "levels", "coeff_base", "table_base", "element_bits", "vrf", "hbm", "prefetch", "timing"],
    )
    if "vrf" in g:
        return validate_explicit(g, w)
    if g.keys() - {"name", "levels", "coeff_base", "table_base"}:
        raise ValueError("invalid CPU cache model fields")
    levels = g.get("levels")
    if not isinstance(levels, list) or not 1 <= len(levels) <= 8:
        raise ValueError("cache profile needs 1..8 levels")
    entries = 0
    for level in levels:
        if not isinstance(level, dict) or set(level) - {
            "capacity",
            "line_size",
            "ways",
            "prefetch",
        }:
            raise ValueError("invalid cache fields")
        cap = bounded("capacity", level.get("capacity"), 8, 2**32 - 1)
        line = bounded("line_size", level.get("line_size"), 8, cap)
        ways = bounded("ways", level.get("ways"), 1, cap // line)
        entries += cap // line
        if (
            cap % (line * ways)
            or line & (line - 1)
            or entries > 2**24
            or level.setdefault("prefetch", "none") not in ("none", "next_line")
        ):
            raise ValueError("invalid cache dimensions or prefetch")
    a = bounded("coeff_base", g.setdefault("coeff_base", 0), 0, 2**63 - coeff_size)
    align = max(level["line_size"] for level in levels)
    if g.get("table_base", "auto") == "auto":
        g["table_base"] = (a + coeff_size + align - 1) // align * align
    t = bounded("table_base", g["table_base"], 0, 2**63 - table_size)
    if a % 8 or t % 8 or (a < t + table_size and t < a + coeff_size):
        raise ValueError("unaligned or overlapping regions")
    return g


def parameters(w, p):
    values = [
        w["B"],
        w["C"],
        w["L"],
        w["seed"],
        p["distance"],
        p["stages"][0],
        p["stages"][-1],
        p["interval"],
        int(p["target"] in ("root", "twiddle", "all")),
        int(twiddle_words(w) == 2 and p["target"] in ("shoup", "twiddle", "all")),
        int(p["cross_stage"]),
        int(p["target"] in ("operand_pair", "all")),
        p["V"],
        int(p.get("global_prefetch", False)),
        p.get("reps", 1),
    ]
    return (
        " ".join(map(str, values))
        + "\n"
        + "".join(f"{q} {r}\n" for q, r in zip(w["moduli"], w["roots"]))
    )


def cache_input(g, scope, trace):
    lines = [str(len(g["levels"]))]
    for x in g["levels"]:
        lines.append(
            "{} {} {} {}".format(
                x["capacity"], x["line_size"], x["ways"], int(x["prefetch"] == "next_line")
            )
        )
    lines.append(f"{g['coeff_base']} {g['table_base']} {int(scope == 'ntt')} {trace}")
    return "\n".join(lines) + "\n"
