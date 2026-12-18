"""Report explicit memory statistics independently of the C++ executable."""

from .trace import trace_view


def cycle_report(c, stages):
    print(f"simulated {c['mode']} total={c['total_cycles']:,} cycles "
          f"load_wait={c['memory_stall_cycles']:,} cycles "
          f"compute_busy={c['compute_utilization']:.2%} HBM_bus_busy={c['hbm_utilization']:.2%}")
    lines = [
        "",
        "## 模拟周期",
        "",
        f"模式 `{c['mode']}`，假设频率 {c['clock_frequency_mhz']} MHz。"
        f"共 **{c['total_cycles']:,} cycles**，折合 {c['simulated_ns'] / 1000:,.3f} µs。"
        "结果来自硬件配置和调度假设，不代表实测性能。",
        "",
        f"Prologue {c['prologue_cycles']:,}，Mainloop {c['mainloop_cycles']:,}，Epilogue {c['epilogue_cycles']:,} cycles。"
        "每层等待写回完成，最后一层的排空时间单列为 Epilogue。",
        f"等待 Load 共 {c['memory_stall_cycles']:,} cycles，峰值在途请求 {c['peak_outstanding']} 个。"
        f"计算流水线占用 {c['compute_utilization']:.2%}，发射组内有效 lane 比例 {c['lane_utilization']:.2%}，"
        f"HBM 总线占用 {c['hbm_utilization']:.2%}。",
        f"计算与 VRF 端口重叠 {c['vrf_compute_overlap_cycles']:,} cycles，"
        f"与 HBM 总线重叠 {c['overlap_cycles']:,} cycles，与 HBM 请求在途重叠 {c['inflight_overlap_cycles']:,} cycles。",
        "",
        "### 第一次 NTT 的周期明细",
        "",
        "| Stage | 总周期 | 等待 Load | 等待 Store | 读端口额外周期 | 计算占用 | HBM 总线占用 | 有效 lane |",
        "|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for r in stages:
        if r["ntt"]:
            break
        lines.append(f"| {r['stage']} | {r['total_cycles']:,} | {r['memory_stall_cycles']:,} | "
                     f"{r['store_wait_cycles']:,} | {r['read_port_stall_cycles']:,} | "
                     f"{r['compute_busy_cycles']:,} | {r['hbm_busy_cycles']:,} | {r['lane_utilization']:.1%} |")
    lines += ["", "[周期汇总](cycle_summary.csv) · [各层周期](stage_cycles.csv) · "
              "[硬件参数](model-config.json) · [指标定义](source/src/timing/README.md)"]
    return lines


def explicit_report(out, rows, w, totals, cycle_stages=None):
    log = w["N"].bit_length() - 1
    count = totals["ntt_count"]
    vector_bytes = totals["vector_bytes"]
    width = vector_bytes // 8
    temp = totals["temporary_vr"]
    peak = totals["peak_vr"]
    capacity = totals["register_count"]
    total_bytes = totals["hbm_total_B"]
    lines = [
        "# DIT NTT · HBM + VRF",
        "",
        f"N={w['N']}，模乘 {w['modmul']}，布局 {w['layout']}，共 {count:,} 次 NTT，已按自然序逐项校验 HBM 输出。",
        f"每个向量 {width} 个 64 位元素，搬运粒度 {vector_bytes} B。无 Cache 和自动溢写。提前加载 {totals['prefetch_issued']:,} 个向量。",
        f"VRF 峰值 {peak}/{capacity} 个寄存器，含固定预留的 {temp} 个临时寄存器。",
        f"共 {totals['events']:,} 个逻辑事件，详细记录前 {totals['traced_events']:,} 个。所有汇总始终覆盖完整执行。",
        "",
        "| 数据路径 | 读 B | 写 B | 总计 B |",
        "|---|---:|---:|---:|",
        f"| HBM | {totals['hbm_read_B']:,} | {totals['hbm_write_B']:,} | {total_bytes:,} |",
        f"| 计算单元访问 VRF 有效元素 | {totals['vrf_read_B']:,} | {totals['vrf_write_B']:,} | {totals['vrf_read_B'] + totals['vrf_write_B']:,} |",
    ]
    if cycle_stages:
        lines += cycle_report(totals["cycles"], cycle_stages)
        if totals["traced_events"]:
            lines.append("[逐事件模拟时间线](memory_timeline.csv) · [每组蝶形流水线](group_timeline.csv)")
    lines += [
        "",
        "## 第一次 NTT 的分层统计",
        "",
        "packed 跨层复用常数向量，resident 在本层保留常数，stream 按 block 分段加载。LOAD 和 STORE 均按整向量计。",
        ("Montgomery 单表搬运计入 Root LOAD。模数与模逆按共享标量处理，不计入向量流量。"
         if w["modmul"] == "montgomery" else
         "AoS 整对搬运计入 Twiddle LOAD，单独搬运的字段计入 Root 或 Shoup LOAD。"),
        "",
        "| Stage | half | blocks | 策略 | Coeff LOAD | Root LOAD | Shoup LOAD | Twiddle LOAD | Coeff STORE | VR 峰值 |",
        "|---:|---:|---:|---|---:|---:|---:|---:|---:|---:|",
    ]
    for row in rows[:log]:
        lines.append(
            "| "
            + " | ".join(
                row[k]
                for k in (
                    "stage",
                    "half",
                    "blocks",
                    "twiddle_policy",
                    "coeff_loads",
                    "root_loads",
                    "shoup_loads",
                    "twiddle_loads",
                    "coeff_stores",
                    "peak_vr",
                )
            )
            + " |"
        )
    lines += [
        "",
        "[分层明细](stages.csv) · [寄存器生命周期](vrf_lifetime.csv) · [向量复用](reuse.csv)",
    ]
    if totals["traced_events"]:
        trace_view(out, rows[:log], totals)
        lines.append(
            "[第一组 NTT 交互查看器](trace.html) · [访存事件](events.csv) · [逐事件占用](vrf_occupancy.csv)"
        )
    (out / "report.md").write_text("\n".join(lines) + "\n")
    print(f"verified {count} x {w['N']} HBM outputs against twist + DIF")
    print(
        f"HBM read={totals['hbm_read_B']} B write={totals['hbm_write_B']} B "
        f"total={total_bytes / 2**20:.6f} MiB peak_vr={peak}/{capacity} "
        f"traced_events={totals['traced_events']}/{totals['events']}"
    )
