"""Run one DIT kernel with a workload, schedule and memory profile."""

import argparse
from datetime import datetime, timezone
import hashlib
from pathlib import Path
import platform
import shutil
import subprocess

import settings
from measurements import dump, replay, report, timing

ROOT = Path(__file__).resolve().parent


def parse():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("kernel", choices=["baseline", "prefetch_v1"], nargs="?")
    p.add_argument("--workload", help="single_ntt, rns_ntt, rns_ntt_n1024_l4 or JSON path")
    p.add_argument("--modmul", type=str.lower, choices=["montgomery", "shoup"],
                   help="modular multiplication (default: montgomery)")
    p.add_argument("--layout", type=str.lower, choices=["single", "soa", "aos"],
                   help="single Montgomery table (default), or Shoup fields in soa/aos order")
    p.add_argument("--schedule", help="baseline, prefetch, global_prefetch or JSON path")
    for k in "NLCB":
        p.add_argument("--" + k, type=int)
    p.add_argument("--prefetch", help="prefetch policy JSON")
    distance = p.add_mutually_exclusive_group()
    distance.add_argument("--prefetch-distance", type=int)
    distance.add_argument("--prefetch-sweep", type=int, nargs="+")
    p.add_argument("--prefetch-target", choices=["root", "shoup", "twiddle", "operand_pair", "all"])
    p.add_argument(
        "--prefetch-stages",
        type=int,
        nargs="+",
        metavar="STAGE",
        help="zero-based stage, or inclusive first last",
    )
    p.add_argument("--prefetch-interval", type=int)
    p.add_argument("--V", dest="prefetch_V", type=int, help="DIT subvector length in coefficients")
    p.add_argument("--cross-stage", action=argparse.BooleanOptionalAction, default=None)
    p.add_argument("--cache-scope", choices=["workload", "ntt"], default="workload")
    memory = p.add_mutually_exclusive_group()
    memory.add_argument("--model", metavar="FILE", help="CPU cache or configs/hbm_vrf.json")
    memory.add_argument("--logical", action="store_true")
    p.add_argument(
        "--trace",
        type=int,
        nargs="?",
        const=2**63 - 1,
        default=None,
        metavar="LIMIT",
        help="write first LIMIT events, omit LIMIT for all, 0 disables event files",
    )
    p.add_argument("--native", action="store_true")
    p.add_argument("--stage-profile", action="store_true")
    p.add_argument("--hardware", help="hardware profile name or path, apple for legacy PMU capture")
    p.add_argument("--cycles", choices=["serial", "pipeline"],
                   help="simulate Montgomery baseline cycles (default hardware: hbm_vrf_512mb)")
    p.add_argument("--reps", type=int, help="global_prefetch repetitions per replay or CPU sample")
    p.add_argument("--pairs", type=int, default=100)
    p.add_argument("--modes", nargs="+", choices=["warm", "sweep", "first"], default=["warm"])
    p.add_argument("--sweep-mib", type=int, default=64)
    p.add_argument("--check", action="store_true", help="only run four input checks per limb")
    args = p.parse_args()
    args.schedule_options = settings.schedule(args)
    if args.cycles:
        if args.kernel != "baseline" or args.logical or args.check or args.hardware == "apple":
            p.error("--cycles requires HBM/VRF baseline without prefetch")
        if not args.hardware and not args.model:
            args.hardware = "hbm_vrf_512mb"
    if args.reps is not None:
        if args.kernel != "global_prefetch" or args.check:
            p.error("--reps requires global_prefetch replay or timing")
        settings.bounded("reps", args.reps, 1, 100000)
    if args.hardware and args.hardware != "apple":
        if args.logical or args.model:
            p.error("choose only one memory profile")
        args.model = str(settings.profile("hardware", args.hardware))
        args.hardware = None
    if args.kernel == "baseline" and any(
        v is not None
        for k, v in vars(args).items()
        if (k.startswith("prefetch") and k != "prefetch_V") or k == "cross_stage"
    ):
        p.error("select prefetch_v1 to use a prefetch policy")
    if args.hardware and (platform.system() != "Darwin" or args.kernel != "prefetch_v1"):
        p.error("--hardware apple requires macOS and prefetch_v1")
    if args.check and any(
        (args.native, args.model, args.logical, args.trace, args.stage_profile, args.hardware)
    ):
        p.error("--check is a standalone correctness test")
    if not any(
        (args.model, args.logical, args.native, args.stage_profile, args.hardware, args.check)
    ):
        args.model = str(ROOT / "configs/generic_cpu.json")
    if args.trace and not (args.model or args.logical):
        args.logical = True
    if len(set(args.modes)) != len(args.modes):
        p.error("duplicate preparation mode")
    if args.cache_scope == "ntt" and not args.model:
        p.error("--cache-scope ntt needs --model")
    return args


def build(w):
    log = w["N"].bit_length() - 1
    cmd = ["make", "-B", f"LOG_N={log}", f"LAYOUT={w['layout']}"]
    command = subprocess.check_output(cmd, cwd=ROOT, text=True)
    suffix = "" if w["layout"] == "single" else "-" + w["layout"]
    return ROOT / f"build/harness/ntt-{log}{suffix}", command


def snapshot(out, args, w, g, policies, binary, command):
    files = [
        ROOT / x
        for x in (
            "Makefile",
            "settings.py",
            "run.py",
            "measurements.py",
            "apple.py",
            "README.md",
        )
    ]
    for folder in ("src", "workload", "configs", "tests", "visualization"):
        files.extend(
            p
            for p in (ROOT / folder).rglob("*")
            if p.suffix in (".hpp", ".cpp", ".json", ".py", ".html", ".sh", ".md")
            or p.name == "Makefile"
        )
    hashes = {}
    for src in files:
        if not src.is_file():
            continue
        key = str(src.relative_to(ROOT))
        path = out / "source" / key
        path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, path)
        hashes[key] = hashlib.sha256(src.read_bytes()).hexdigest()
    git = None
    if (ROOT / ".git").exists() and shutil.which("git"):

        def gitout(*cmd):
            return subprocess.check_output(["git", *cmd], cwd=ROOT, text=True).strip()

        git = dict(head=gitout("rev-parse", "HEAD"), dirty=bool(gitout("status", "--porcelain")))
    total = w["B"] * w["C"] * w["L"]
    runs = total * (args.reps or 1)
    dump(
        out / "metadata.json",
        dict(
            git=git,
            host=platform.platform(),
            options=vars(args),
            algorithm="radix-2 DIT negacyclic",
            modmul=w["modmul"],
            coefficient_domain="ordinary",
            twiddle_domain="montgomery" if w["modmul"] == "montgomery" else "ordinary",
            layout=w["layout"],
            input_order="bit-reversed",
            output_order="natural",
            ntt_count=runs,
            steps=runs * (w["N"] - 1),
            butterflies=runs * w["N"] // 2 * (w["N"].bit_length() - 1),
            coeff_bytes=total * w["N"] * 8,
            table_payload_bytes=w["L"] * w["N"] * settings.twiddle_words(w) * 8,
            build=command,
            sources=hashes,
            executable_sha256=hashlib.sha256(binary.read_bytes()).hexdigest(),
            policies=policies,
        ),
    )
    dump(out / "workload.json", w)
    dump(
        out / "schedule.json",
        dict(name="prefetch" if args.kernel == "prefetch_v1" else args.kernel, policies=policies),
    )
    if args.model:
        dump(out / "model-config.json", g)


def main():
    args = parse()
    w = settings.workload(args)
    g = settings.geometry(args.model, w)
    p = settings.policy(args, w["N"], g)
    if w["modmul"] == "montgomery" and p["target"] == "shoup":
        raise ValueError("no Shoup table in Montgomery mode, use --prefetch-target twiddle")
    vrf = "vrf" in g
    if args.cycles and (not vrf or w["modmul"] != "montgomery"):
        raise ValueError("--cycles requires the HBM/VRF Montgomery kernel")
    if args.cycles and "timing" not in g:
        raise ValueError("--cycles requires a timing section in the hardware profile")
    if vrf:
        if args.native or args.stage_profile or args.hardware or args.cache_scope != "workload":
            raise ValueError("HBM/VRF runs without CPU timing, PMU or cache options")
        v = g["vrf"]["vector_length"]
        if args.kernel == "prefetch_v1" and p["cross_stage"]:
            raise ValueError("explicit memory prefetch requires --no-cross-stage")
        if p["V"] != v:
            raise ValueError("schedule V must match vrf.vector_length")
        if args.kernel == "baseline":
            p.update(cross_stage=False)
    if args.trace is None:
        args.trace = 2**63 - 1 if vrf and w["B"] * w["C"] * w["L"] * (args.reps or 1) == 1 else 0
    distances = args.prefetch_sweep or ([p["distance"]] if args.kernel != "baseline" else [0])
    if len(set(distances)) != len(distances):
        raise ValueError("duplicate distances")
    max_distance = 2**31 - 1 if p.get("global_prefetch") else w["N"]
    policies = [
        dict(p, distance=settings.bounded("distance", d, 0, max_distance)) for d in distances
    ]
    settings.bounded("pairs", args.pairs, 1, 100000)
    settings.bounded("trace", args.trace, 0, 2**63 - 1)
    settings.bounded("sweep-mib", args.sweep_mib, 1, 1024)
    variants = ["A"] if args.kernel == "baseline" else ["A", "B0", "B1"]
    print("NTT", *(f"{k}={w[k]}" for k in ("N", "L", "C", "B", "modmul", "layout")), flush=True)
    binary, command = build(w)
    for policy in policies:
        subprocess.run(
            [binary, "check"], input=settings.parameters(w, policy), text=True, check=True
        )
    if args.check:
        return
    out = (
        ROOT
        / "results"
        / (
            datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
            + "-"
            + ("cycles-" + args.cycles if args.cycles else "hbm_vrf" if vrf else args.kernel)
        )
    )
    out.mkdir(parents=True)
    print(out, flush=True)
    snapshot(out, args, w, g, policies, binary, command)
    summary = {}
    rows = []
    for policy in policies:
        distance = policy["distance"]
        dest = out / f"d{distance}" if args.prefetch_sweep else out
        dest.mkdir(exist_ok=True)
        dump(dest / "prefetch.json", policy)
        params = settings.parameters(w, policy)
        mem = {}
        record = summary[distance] = {}
        if args.logical or args.model:
            mem = record["traffic"] = replay(binary, params, dest, variants, w, g, args)
        if args.hardware:
            from apple import capture

            record["pmu"] = capture(dest, binary, params, w)
        for mode in args.modes if args.native or args.stage_profile else ["-"]:
            results = record[mode] = {}
            if args.native:
                results["time"] = timing(binary, params, dest, variants, w, args, mode, "time")
            if args.stage_profile:
                results["stage"] = timing(binary, params, dest, variants, w, args, mode, "stage")
            for v in variants:
                if vrf and len(variants) == 1:
                    continue
                t = mem.get(v, {})
                row = dict(modmul=w["modmul"], layout=w["layout"], distance=distance, mode=mode, version=v)
                for key in (
                    "logical_read_B",
                    "logical_write_B",
                    "prefetch_issued",
                    "hbm_read_B",
                    "hbm_write_B",
                    "peak_vr",
                    "model_L1_demand_misses",
                    "model_L1_sw_useful",
                    "model_memory_read_B",
                    "model_memory_write_B",
                ):
                    if key in t:
                        row[key] = t[key]
                if args.hardware:
                    pmu = record["pmu"]
                    for key in ("cycle_est_per_ntt", "l1d_miss_ld_spec_est_per_ntt"):
                        row[f"pmu_ab_{key}"] = (
                            "" if v == "B0" else pmu["ab"]["A" if v == "A" else "B"][key]
                        )
                if args.native:
                    values = results["time"]["ns_per_ntt"]
                    row["mean_ns"] = values[v]["mean"]
                    row["speedup_vs_A"] = values["A"]["mean"] / row["mean_ns"]
                if args.stage_profile:
                    row["last_stage_ns"] = results["stage"][v][w["N"].bit_length() - 2]["mean"]
                print(
                    " ".join(
                        f"{k}={x:.4f}" if isinstance(x, float) else f"{k}={x}"
                        for k, x in row.items()
                    ),
                    flush=True,
                )
                rows.append(row)
    if rows:
        report(out, summary, rows)
    (out / "COMPLETE").touch()


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, subprocess.CalledProcessError) as exc:
        raise SystemExit(f"NTT benchmark: {exc}")
