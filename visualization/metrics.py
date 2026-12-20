"""Check functional and cycle counters and serialize the baseline reports."""

import csv
import json

from .report import explicit_report


def dump(path, data):
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n")


def table(path, rows):
    with path.open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def explicit_totals(rows, w, g, limit, count):
    v = g["vrf"]
    width = v["vector_length"]
    capacity = v["register_count"]
    temp = v["temporary_registers"]
    vector_bytes = width * 8
    log = w["N"].bit_length() - 1
    if len(rows) != count * log:
        raise ValueError("incomplete VRF stage report")
    # Retain the original zero-valued table fields for CSV/JSON comparisons.
    fields = (
        "butterflies",
        "coeff_loads",
        "root_loads",
        "shoup_loads",
        "twiddle_loads",
        "coeff_stores",
        "hbm_read_B",
        "hbm_write_B",
        "vrf_read_B",
        "vrf_write_B",
        "allocations",
        "releases",
        "events",
    )
    totals = {k: sum(int(row[k]) for row in rows) for k in fields}
    peak = max(int(row["peak_vr"]) for row in rows)
    total_bytes = totals["hbm_read_B"] + totals["hbm_write_B"]
    if (
        totals["butterflies"] != count * log * w["N"] // 2
        or totals["vrf_read_B"] != totals["butterflies"] * 3 * 8
        or totals["shoup_loads"]
        or totals["twiddle_loads"]
        or totals["allocations"] != totals["releases"]
        or peak > capacity
        or int(rows[-1]["end_vr"]) != temp
        or totals["hbm_read_B"] != totals["allocations"] * vector_bytes
        or totals["coeff_loads"] + totals["root_loads"] != totals["allocations"]
        or totals["hbm_write_B"] != totals["coeff_stores"] * vector_bytes
    ):
        raise ValueError("inconsistent VRF counters")
    totals.update(
        model=g["name"],
        modmul=w["modmul"],
        layout=w["layout"],
        ntt_count=count,
        steps=count * (w["N"] - 1),
        vector_bytes=vector_bytes,
        register_count=capacity,
        temporary_vr=temp,
        capacity_B=capacity * vector_bytes,
        peak_vr=peak,
        peak_occupancy_B=peak * vector_bytes,
        logical_read_B=totals["vrf_read_B"],
        logical_write_B=totals["vrf_write_B"],
        hbm_coeff_read_B=totals["coeff_loads"] * vector_bytes,
        hbm_root_read_B=totals["root_loads"] * vector_bytes,
        hbm_shoup_read_B=totals["shoup_loads"] * vector_bytes,
        hbm_interleaved_read_B=totals["twiddle_loads"] * vector_bytes,
        hbm_coeff_write_B=totals["hbm_write_B"],
        hbm_total_B=total_bytes,
        hbm_B_per_ntt=total_bytes / count,
        prefetch_issued=0,
        spills=0,
        traced_events=min(limit, totals["events"]),
        verified_coefficients=count * w["N"],
    )
    return totals


def cycle_totals(out, traffic, g, mode):
    """Validate the model against the independent functional replay."""
    with (out / "stage_cycles.csv").open() as f:
        rows = [{k: int(v) for k, v in row.items()} for row in csv.DictReader(f)]
    if len(rows) != len(traffic):
        raise ValueError("incomplete cycle stage report")
    timing = g["timing"]
    lanes = timing["compute"]["lanes"]
    width = g["vrf"]["vector_length"]
    bandwidth = timing["hbm"]["shared_bandwidth_bytes_per_cycle"]
    service = (8 * width + bandwidth - 1) // bandwidth
    elapsed = 0
    last_drain = 0
    for r, stage in zip(rows, traffic):
        half = int(stage["half"])
        chunk = min(half, width)
        groups = int(stage["blocks"]) * (half // chunk) * ((chunk + lanes - 1) // lanes)
        transfers = int(stage["allocations"]) + int(stage["coeff_stores"])
        if (
            r["start_cycle"] != elapsed
            or r["end_cycle"] != elapsed + r["total_cycles"]
            or any(r[k] != int(stage[k]) for k in ("ntt", "stage", "butterflies"))
            or r["groups"] != groups
            or r["hbm_busy_cycles"] != transfers * service
            or r["peak_outstanding"] > timing["hbm"]["max_outstanding"]
            or r["overlap_cycles"] > min(r["compute_busy_cycles"], r["hbm_busy_cycles"])
            or r["inflight_overlap_cycles"] > min(r["compute_busy_cycles"], r["hbm_inflight_cycles"])
            or r["vrf_compute_overlap_cycles"] > min(r["compute_busy_cycles"], r["vrf_busy_cycles"])
            or max(r["compute_busy_cycles"], r["hbm_inflight_cycles"], r["vrf_busy_cycles"]) > r["total_cycles"]
        ):
            raise ValueError("inconsistent cycle accounting")
        elapsed = r["end_cycle"]
        if int(stage["blocks"]) == 1:
            last_drain += r["drain_cycles"]
        r["lane_utilization"] = r["butterflies"] / (groups * lanes)
    table(out / "stage_cycles.csv", rows)
    t = {k: sum(r[k] for r in rows) for k in rows[0] if k.endswith("_cycles") or k in ("groups", "butterflies")}
    t.update(
        mode=mode,
        clock_frequency_mhz=timing["clock_frequency_mhz"],
        simulated_ns=elapsed * 1000 / timing["clock_frequency_mhz"],
        prologue_cycles=0,
        mainloop_cycles=elapsed - last_drain,
        epilogue_cycles=last_drain,
        peak_outstanding=max(r["peak_outstanding"] for r in rows),
        lane_utilization=t["butterflies"] / (t["groups"] * lanes),
        compute_utilization=t["compute_busy_cycles"] / elapsed,
        hbm_utilization=t["hbm_busy_cycles"] / elapsed,
        vrf_utilization=t["vrf_busy_cycles"] / elapsed,
    )
    table(out / "cycle_summary.csv", [t])
    return t, rows


def summarize(out, w, g, mode, trace):
    with (out / "stages.csv").open() as f:
        rows = list(csv.DictReader(f))
    totals = explicit_totals(rows, w, g, trace, w["L"] * w["C"] * w["B"])
    stages = None
    if mode != "off":
        totals["cycles"], stages = cycle_totals(out, rows, g, mode)
    dump(out / "summary.json", totals)
    dump(out / "model.json", {"A": totals})  # Baseline export for existing analysis scripts.
    explicit_report(out, rows, w, totals, stages)
