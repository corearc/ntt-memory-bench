"""A/B experiments. Keep output from separate model, stage and native runs distinct."""

from collections import Counter
import csv
import json
import math
import random
import statistics as st
import subprocess

from settings import cache_input, timing_input, twiddle_words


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
        or totals["vrf_read_B"] != totals["butterflies"] * (2 + twiddle_words(w)) * 8
        or (twiddle_words(w) == 1 and (totals["shoup_loads"] or totals["twiddle_loads"]))
        or totals["allocations"] != totals["releases"]
        or peak > capacity
        or int(rows[-1]["end_vr"]) != temp
        or totals["hbm_read_B"] != totals["allocations"] * vector_bytes
        or sum(totals[k] for k in ("coeff_loads", "root_loads", "shoup_loads", "twiddle_loads"))
        != totals["allocations"]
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
        prefetch_issued=sum(int(r.get("prefetch_issued", 0)) for r in rows),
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


def replay(binary, params, out, variants, w, g, args):
    explicit = "vrf" in g
    if explicit:
        v = g["vrf"]
        payload = params + f"{v['register_count']} {v['temporary_registers']} {args.trace}\n"
        payload += timing_input(g, args.cycles)
    else:
        payload = params + cache_input(g, args.cache_scope, args.trace)
    totals = {}
    count = w["L"] * w["C"] * w["B"] * (args.reps or 1)
    n = w["N"]
    log = n.bit_length() - 1
    for v in variants:
        dest = out if explicit and len(variants) == 1 else out / v
        dest.mkdir(exist_ok=True)
        cmd = [binary, "replay", v]
        if explicit:
            cmd.append("explicit")
        with (dest / "stages.csv").open("w") as f:
            subprocess.run(cmd, cwd=dest, input=payload, text=True, stdout=f, check=True)
        with (dest / "stages.csv").open() as f:
            rows = list(csv.DictReader(f))
        if explicit:
            from visualization.report import explicit_report

            totals[v] = explicit_totals(rows, w, g, args.trace, count)
            stages = None
            if args.cycles:
                totals[v]["cycles"], stages = cycle_totals(dest, rows, g, args.cycles)
            dump(dest / "summary.json", totals[v])
            explicit_report(dest, rows, w, totals[v], stages)
            continue
        if len(rows) != (1 + twiddle_words(w)) * log:
            raise ValueError("incomplete replay")
        t = {k: sum(int(r[k]) for r in rows) for k in list(rows[0])[2:]}
        t["layout"] = w["layout"]
        t["modmul"] = w["modmul"]
        if (
            t["logical_read_B"] != count * (2 + twiddle_words(w)) * 8 * (n // 2) * log
            or t["logical_write_B"] != count * 8 * n * log
        ):
            raise ValueError("unexpected demand traffic")
        # The report counts individual 64-bit words, including Shoup constants.
        data = [r for r in rows if r["object"] == "coeff"]
        t["data_loads"] = sum(int(r["logical_read_B"]) for r in data) // 8
        t["data_stores"] = sum(int(r["logical_write_B"]) for r in data) // 8
        t["tw_loads"] = t["logical_read_B"] // 8 - t["data_loads"]
        t["butterflies"] = t["data_stores"] // 2
        if g["levels"]:
            t["memory_B_per_ntt"] = (t["model_memory_read_B"] + t["model_memory_write_B"]) / count
            t["memory_amplification"] = t["memory_B_per_ntt"] / (16 * n)
            issued = t["prefetch_issued"]
            if issued != t["model_L1_sw_requests"]:
                raise ValueError("software request mismatch")
            t["sw_accuracy"] = t["model_L1_sw_useful"] / issued if issued else None
            base = (totals.get("B0") or t)["model_L1_demand_misses"]
            t["demand_miss_reduction_vs_B0"] = (
                1 - t["model_L1_demand_misses"] / base if base else None
            )
        totals[v] = t
    if args.kernel == "global_prefetch":
        dest = out / "B1"
        counters = Counter()
        with (dest / "schedule_stages.csv").open() as f:
            reader = csv.DictReader(f)
            for row in reader:
                counters.update({key: int(row[key]) for key in reader.fieldnames[3:]})
        if counters["steps"] != count * (n - 1) or counters["prefetch_issued"] != counters["steps"]:
            raise ValueError("incomplete StepStream")
        schedule_report = dict(ntt_count=count, **counters)
        dump(dest / "schedule_report.json", schedule_report)
        totals["B1"]["schedule_report"] = schedule_report
        print("B1 global_prefetch", " ".join(f"{k}={v}" for k, v in schedule_report.items()))
    dump(out / ("model.json" if explicit or g["levels"] else "logical.json"), totals)
    return totals


def paired(x, y):
    delta = [b - a for a, b in zip(x, y)]
    result = dict(
        mean_delta_ns=st.mean(delta), speedup=st.mean(x) / st.mean(y) if st.mean(y) > 0 else None
    )
    if len(delta) >= 100:
        blocks = [st.mean(delta[i : i + 10]) for i in range(0, len(delta) - 9, 10)]
        rng = random.Random(42)
        sample = sorted(sum(rng.choices(blocks, k=len(blocks))) / len(blocks) for _ in range(2000))
        result["block_bootstrap95_delta_ns"] = [sample[50], sample[1949]]
        result["complete_blocks"] = len(blocks)
    return result


def stats(samples):
    ordered = sorted(samples)
    return dict(
        mean=st.mean(samples),
        median=st.median(samples),
        p95=ordered[math.ceil(0.95 * len(samples)) - 1],
        minimum=ordered[0],
        sd=st.pstdev(samples),
    )


def timing(binary, params, out, variants, w, args, mode, action):
    count = w["L"] * w["C"] * w["B"]
    log = w["N"].bit_length() - 1
    bf = count * (w["N"] // 2) * log
    reps = args.reps or max(1, math.ceil(4096 / bf))
    slots = ["A", "AA", *variants[1:]]
    mask = (1 << len(slots)) - 1
    sweep = 0 if mode == "warm" else args.sweep_mib

    def invoke(rounds, slot):
        payload = params + f"{sweep} {reps} {rounds} {mask} {slot}\n"
        result = subprocess.check_output([binary, action], input=payload, text=True)
        return list(csv.reader(result.splitlines()))

    if mode == "first":
        raw = []
        for i in range(args.pairs):
            for j in range(len(slots)) if i % 2 == 0 else reversed(range(len(slots))):
                (row,) = invoke(1, j)
                row[0] = str(i)
                raw.append(row)
    else:
        raw = invoke(args.pairs, -1)
    columns = ["total"] if action == "time" else list(range(log))
    samples = {v: {s: [] for s in columns} for v in slots}
    rows = []
    for rnd, v, r, *values in raw:
        if len(values) != len(columns) or int(r) != reps or int(rnd) != len(samples[v][columns[0]]):
            raise ValueError("corrupt timing sample")
        for s, val in zip(columns, values):
            normalized = int(val) / (reps * count)
            samples[v][s].append(normalized)
            rows.append(
                dict(
                    pair=int(rnd),
                    version=v,
                    stage=s,
                    elapsed_ns=int(val),
                    workload_reps=reps,
                    ns_per_ntt=normalized,
                )
            )
    if any(len(a[columns[0]]) != args.pairs for a in samples.values()):
        raise ValueError("incomplete samples")
    table(out / f"{mode}-{action}-samples.csv", rows)
    summary = {v: {s: stats(sample[s]) for s in columns} for v, sample in samples.items()}
    table(
        out / f"{mode}-{action}-summary.csv",
        [dict(version=v, stage=s, **summary[v][s]) for v in slots for s in columns],
    )
    if action == "stage":
        return summary
    values = {v: data["total"] for v, data in samples.items()}
    if any(t <= 0 for group in values.values() for t in group):
        raise ValueError("clock resolution too low for this workload")
    comparisons = [("A", "AA")]
    if "B0" in variants:
        comparisons.extend([("A", "B0"), ("B0", "B1"), ("A", "B1")])
    result = dict(
        ns_per_ntt={v: summary[v]["total"] for v in slots},
        comparisons={f"{a}_vs_{b}": paired(values[a], values[b]) for a, b in comparisons},
    )
    for v in slots:
        mean = result["ns_per_ntt"][v]["mean"]
        result["ns_per_ntt"][v].update(
            ntt_per_second=1e9 / mean, ns_per_butterfly=mean * count / bf
        )
    dump(out / f"{mode}-timing.json", result)
    return result


def report(out, summary, rows):
    table(out / "comparison.csv", rows)
    dump(out / "summary.json", summary)
    fields = list(rows[0])
    lines = [
        "# NTT prefetch experiment",
        "",
        "A 为直接执行，AA 为 A 的重复采样，B0 关闭预取，B1 使用所选预取策略。",
        "时间单位为 ns，每次 NTT 取平均。模型计数按整个工作负载累加。空项表示该模式未采集。",
        "",
        "| " + " | ".join(fields) + " |",
        "|" + "---|" * len(fields),
    ]
    if "pmu_ab_cycle_est_per_ntt" in fields:
        lines[4:4] = [
            "PMU ab 对应 A 与 B1，计数按采样覆盖率估算。pmu.json 中的 aa 对照两次运行 A。"
        ]
    for row in rows:
        lines.append(
            "| "
            + " | ".join(f"{v:.4f}" if isinstance(v, float) else str(v) for v in row.values())
            + " |"
        )
    for distance, result in summary.items():
        schedule_report = result.get("traffic", {}).get("B1", {}).get("schedule_report")
        if schedule_report:
            lines.extend(
                [
                    "",
                    f"## B1 全局预取调度计数 D={distance}",
                    "",
                    "下表按目标 block 和向量组计数。上表 prefetch_issued 按 CPU 地址提示或 VRF 提前搬入的向量计数。ready 和 tw_cached 恒为真。",
                    "",
                    "| 指标 | 总计 | 每次 NTT |",
                    "|---|---:|---:|",
                ]
            )
            for key, value in schedule_report.items():
                if key != "ntt_count":
                    lines.append(f"| {key} | {value} | {value // schedule_report['ntt_count']} |")
    (out / "report.md").write_text("\n".join(lines) + "\n")
