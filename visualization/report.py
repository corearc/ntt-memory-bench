"""Report explicit memory statistics independently of the C++ executable."""

from .trace import trace_view


def explicit_report(out, rows, w, totals):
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
        f"N={w['N']}，共 {count:,} 次 NTT，已按自然序逐项校验 HBM 输出。",
        f"每个向量 {width} 个 64 位元素，搬运粒度 {vector_bytes} B。无 Cache、自动溢写和周期模型。提前加载 {totals['prefetch_issued']:,} 个向量。",
        f"VRF 峰值 {peak}/{capacity} 个寄存器，含固定预留的 {temp} 个临时寄存器。",
        f"共 {totals['events']:,} 个逻辑事件，详细记录前 {totals['traced_events']:,} 个。所有汇总始终覆盖完整执行。",
        "",
        "| 数据路径 | 读 B | 写 B | 总计 B |",
        "|---|---:|---:|---:|",
        f"| HBM | {totals['hbm_read_B']:,} | {totals['hbm_write_B']:,} | {total_bytes:,} |",
        f"| 计算单元访问 VRF 有效元素 | {totals['vrf_read_B']:,} | {totals['vrf_write_B']:,} | {totals['vrf_read_B'] + totals['vrf_write_B']:,} |",
        "",
        "## 第一次 NTT 的分层统计",
        "",
        "packed 复用首对常数向量，resident 在本层保留常数，stream 按 block 分段加载。LOAD 和 STORE 均按整向量计。",
        "",
        "| Stage | half | blocks | 策略 | Coeff LOAD | Root LOAD | Shoup LOAD | Coeff STORE | VR 峰值 |",
        "|---:|---:|---:|---|---:|---:|---:|---:|---:|",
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
