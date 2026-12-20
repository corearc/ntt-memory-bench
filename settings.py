"""Validate workload and hardware and serialize them for the C++ harness."""

import json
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


def workload(args):
    keys = ["N", "L", "C", "B", "seed", "modulus_bits", "moduli", "roots", "layout", "modmul"]
    w = read_json(HERE / "configs/workload/single_ntt.json", keys)
    if args.workload:
        w.update(read_json(profile("workload", args.workload), keys))
    w.setdefault("modmul", "montgomery")
    w.setdefault("layout", "single")
    if w["modmul"] != "montgomery" or w["layout"] != "single":
        raise ValueError("only single-table Montgomery workloads are supported")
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


TIMING_FIELDS = {
    "hbm": ("load_latency_cycles", "store_latency_cycles",
            "shared_bandwidth_bytes_per_cycle", "max_outstanding"),
    "vrf": ("read_latency_cycles", "read_ports", "read_ii_cycles",
            "write_latency_cycles", "write_ports", "write_ii_cycles", "port_width_bytes"),
    "compute": ("lanes", "montgomery_mul_latency_cycles", "modular_add_latency_cycles",
                "modular_sub_latency_cycles", "butterfly_ii_cycles"),
}


def timing_input(g, mode):
    if mode == "off":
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


def hardware(path, w, mode):
    g = read_json(profile("hardware", path), ("name", "element_bits", "vrf", "hbm", "timing"))
    if set(g) - {"timing"} != {"name", "element_bits", "vrf", "hbm"}:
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
    required = temp + coeff + 1  # one Montgomery root vector
    if required > capacity:
        raise ValueError(
            f"VRF overflow: need at least {required} registers including {temp} temporary"
        )
    h = g["hbm"]
    if not isinstance(h, dict) or set(h) != {"load_bytes", "store_bytes", "alignment_bytes"}:
        raise ValueError("expected HBM load_bytes, store_bytes and alignment_bytes")
    for key, value in h.items():
        bounded(key, value, width * 8, width * 8)
    if "timing" in g:
        validate_timing(g["timing"], width * 8)
    elif mode != "off":
        raise ValueError("hardware requires a timing section or --cycles off")
    return g


def parameters(w, g, mode, trace):
    """Input order matches src/config.hpp and src/timing/cycle_model.hpp."""
    v = g["vrf"]
    header = [w["B"], w["C"], w["L"], w["seed"], v["vector_length"],
              v["register_count"], v["temporary_registers"], trace]
    limbs = "".join(f"{q} {r}\n" for q, r in zip(w["moduli"], w["roots"]))
    return " ".join(map(str, header)) + "\n" + limbs + timing_input(g, mode)
