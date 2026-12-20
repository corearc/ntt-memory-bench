"""Write the two-section plain-text report and optional trace viewer."""

from .trace import trace_view


def size(n):
    if n >= 2**20:
        return f"{n / 2**20:,.2f} MiB"
    if n >= 1024:
        return f"{n // 1024:,} KiB" if n % 1024 == 0 else f"{n / 1024:,.2f} KiB"
    return f"{n:,} B"


def duration(ns):
    if ns >= 1_000_000:
        return f"{ns / 1_000_000:,.3f} ms"
    if ns >= 1000:
        return f"{ns / 1000:,.3f} us"
    return f"{ns:,.3f} ns"


def summary(totals):
    c = totals.get("cycles")
    butterflies = totals["butterflies"]
    yield "Verified Outputs", f"{totals['verified_coefficients']:,} coefficients (PASS)"
    yield "Total Butterflies", f"{butterflies:,}"
    if c:
        cycles = c["total_cycles"]
        yield "Total Cycles", f"{cycles:,}"
        yield "Simulated Time", duration(c["simulated_ns"])
        yield "Cycles / Butterfly", f"{cycles / butterflies:,.2f}"
    yield "HBM Traffic", size(totals["hbm_total_B"])
    yield "VRF Traffic", size(totals["vrf_read_B"] + totals["vrf_write_B"])
    yield "Peak VRF Usage", size(totals["peak_occupancy_B"])
    if c:
        yield "Compute Utilization", f"{c['compute_utilization']:.2%}"
        yield "Memory Stall Ratio", f"{c['memory_stall_cycles'] / cycles:.2%}"


def configuration(w, g, totals):
    c = totals.get("cycles")
    yield "Algorithm", f"Radix-2 DIT NTT, {w['modmul'].title()} multiplication"
    yield "Cycle Model", c["mode"].title() if c else "Off (memory only)"
    yield "Prefetch", "On" if totals["prefetch_issued"] else "Off"
    yield "Workload", "  ".join(f"{key}={w[key]:,}" for key in "NLCB")
    yield "Stages per NTT", w["N"].bit_length() - 1
    yield "Total Steps", f"{totals['steps']:,}"
    yield "Element Width", f"{g['element_bits']} bits"
    yield "HBM Transfer Size", size(totals["vector_bytes"])
    yield "VRF Capacity", size(totals["capacity_B"])
    yield "Vector Length", f"{g['vrf']['vector_length']:,} elements"
    if not c:
        return

    timing = g["timing"]
    h, v, unit = timing["hbm"], timing["vrf"], timing["compute"]
    yield "Clock Frequency", f"{c['clock_frequency_mhz']:,} MHz"
    yield "HBM Bandwidth", f"{h['shared_bandwidth_bytes_per_cycle']:,} B/cycle (shared)"
    yield "HBM Max Outstanding", h["max_outstanding"]
    yield "HBM Latency (cycles)", f"Load {h['load_latency_cycles']}, store {h['store_latency_cycles']}"
    yield "VRF Ports", f"{v['read_ports']} read, {v['write_ports']} write, {v['port_width_bytes']} B/port"
    yield "VRF Latency (cycles)", f"Read {v['read_latency_cycles']}, write {v['write_latency_cycles']}"
    yield "VRF II (cycles)", f"Read {v['read_ii_cycles']}, write {v['write_ii_cycles']}"
    mul = unit["montgomery_mul_latency_cycles"]
    add = unit["modular_add_latency_cycles"]
    sub = unit["modular_sub_latency_cycles"]
    yield "Compute Lanes", unit["lanes"]
    yield "Operation Latency (cycles)", f"Multiply {mul}, add {add}, subtract {sub}"
    yield "Butterfly (cycles)", f"Latency {mul + max(add, sub)}, II {unit['butterfly_ii_cycles']}"


def explicit_report(out, rows, w, g, totals):
    lines = ["Summary"]
    lines.extend(f"  {key:<28}{value}" for key, value in summary(totals))
    lines.extend(["", "Configuration"])
    lines.extend(f"  {key:<28}{value}" for key, value in configuration(w, g, totals))
    (out / "report.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")

    if totals["traced_events"]:
        trace_view(out, rows[:w["N"].bit_length() - 1], totals)
    if "cycles" in totals:
        c = totals["cycles"]
        print(f"simulated {c['mode']} total={c['total_cycles']:,} cycles "
              f"load_wait={c['memory_stall_cycles']:,} cycles "
              f"compute_busy={c['compute_utilization']:.2%} HBM_bus_busy={c['hbm_utilization']:.2%}")
    print(f"verified {totals['ntt_count']} x {w['N']} HBM outputs against twist + DIF")
    print(
        f"HBM read={totals['hbm_read_B']} B write={totals['hbm_write_B']} B "
        f"total={totals['hbm_total_B'] / 2**20:.6f} MiB peak_vr={totals['peak_vr']}/{totals['register_count']} "
        f"traced_events={totals['traced_events']}/{totals['events']}"
    )
