"""Run the Montgomery DIT baseline on an explicit HBM + VRF model."""

import argparse
from datetime import datetime, timezone
import hashlib
from pathlib import Path
import platform
import shutil
import subprocess

import settings
from visualization.metrics import dump, summarize

ROOT = Path(__file__).resolve().parent


def parse():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--workload", help="single_ntt (default), rns_ntt or JSON path")
    p.add_argument("--hardware", default="hbm_vrf_512mb",
                   help="hbm_vrf_512mb (default), hbm_vrf_64kb or JSON path")
    for key, label in zip("NLCB", ("points", "RNS limbs", "components", "batch size")):
        p.add_argument("--" + key, type=int, help=label)
    p.add_argument("--cycles", choices=["off", "serial", "pipeline"], default="pipeline",
                   help="cycle model (default: pipeline), off for memory counters only")
    p.add_argument("--trace", type=int, nargs="?", const=2**63 - 1, metavar="LIMIT",
                   help="record first LIMIT events, omit LIMIT for all, 0 for totals only")
    p.add_argument("--check", action="store_true", help="only verify four inputs per limb")
    return p.parse_args()


def snapshot(out, args, w, g, binary, command):
    """Save a reproducible copy of the sources, inputs and build provenance."""
    files = [ROOT / name for name in ("Makefile", "settings.py", "run.py", "README.md")]
    for folder in ("src", "workload", "configs", "tests", "visualization", "docs"):
        files.extend(p for p in (ROOT / folder).rglob("*") if p.name == "Makefile"
                     or p.suffix in (".hpp", ".cpp", ".json", ".py", ".html", ".sh", ".md", ".txt"))
    hashes = {}
    for src in files:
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
    runs = w["B"] * w["C"] * w["L"]
    dump(out / "metadata.json", dict(
        git=git, host=platform.platform(), options=vars(args), algorithm="radix-2 DIT negacyclic",
        modmul=w["modmul"], coefficient_domain="ordinary", twiddle_domain="montgomery",
        layout=w["layout"], input_order="bit-reversed", output_order="natural",
        ntt_count=runs, steps=runs * (w["N"] - 1),
        butterflies=runs * w["N"] // 2 * (w["N"].bit_length() - 1),
        coeff_bytes=runs * w["N"] * 8, table_payload_bytes=w["L"] * w["N"] * 8,
        build=command, sources=hashes, executable_sha256=hashlib.sha256(binary.read_bytes()).hexdigest(),
    ))
    dump(out / "workload.json", w)
    dump(out / "model-config.json", g)


def main():
    args = parse()
    w = settings.workload(args)
    g = settings.hardware(args.hardware, w, args.cycles)
    if args.trace is None:
        args.trace = 2**63 - 1 if w["B"] * w["C"] * w["L"] == 1 else 0
    settings.bounded("trace", args.trace, 0, 2**63 - 1)
    print("Montgomery DIT", *(f"{k}={w[k]}" for k in "NLCB"),
          f"hardware={g['name']} cycles={args.cycles}", flush=True)
    log = w["N"].bit_length() - 1
    binary = ROOT / f"build/harness/ntt-{log}"
    command = subprocess.check_output(["make", "-B", f"LOG_N={log}"], cwd=ROOT, text=True)
    params = settings.parameters(w, g, args.cycles, args.trace)
    subprocess.run([binary, "check"], input=params, text=True, check=True)
    if args.check:
        return

    suffix = "hbm_vrf" if args.cycles == "off" else "cycles-" + args.cycles
    out = ROOT / "results" / (datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ-") + suffix)
    out.mkdir(parents=True)
    print(out, flush=True)
    snapshot(out, args, w, g, binary, command)
    with (out / "stages.csv").open("w") as f:
        subprocess.run([binary, "replay"], cwd=out, input=params, text=True, stdout=f, check=True)
    summarize(out, w, g, args.cycles, args.trace)
    (out / "COMPLETE").touch()


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, subprocess.CalledProcessError) as exc:
        raise SystemExit(f"NTT benchmark: {exc}")
