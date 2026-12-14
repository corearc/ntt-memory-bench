"""Optional Apple CPU Counters adapter. Only keep samples fully inside the marker."""

from collections import Counter
import os
from pathlib import Path
import statistics
import subprocess
import xml.etree.ElementTree as ET

from measurements import dump, table

EVENTS = (
    "cycle",
    "l1d_miss_ld_spec",
    "ld_uop_spec",
    "l1d_miss_st_spec",
    "st_uop_spec",
    "l1d_writeback",
)


def intervals(xml, count, rounds):
    data = ET.parse(xml)
    ids = {e.get("id"): e for e in data.iter() if "id" in e.attrib}

    def resolve(e):
        return ids[e.get("ref")] if "ref" in e.attrib else e

    def value(e):
        return resolve(e).text

    def thread(e):
        t = resolve(e).find("tid")
        return value(t) if t is not None else None

    marks = []
    samples = []
    for node in data.findall("node"):
        for row in node.findall("row"):
            if len(row) > 10 and row[3].tag == "signpost-name" and value(row[5]) == "ntt.harness":
                tid = thread(row[9])
                if not tid or thread(row[10]) != tid:
                    raise ValueError("invalid signpost thread")
                marks.append((int(value(row[0])), int(value(row[1])), tid, value(row[3])))
            elif (
                len(row) > 8
                and row[2].tag == "thread"
                and row[4].tag == "non-zero-uint64"
                and value(row[6]) in EVENTS
            ):
                samples.append(
                    (
                        int(value(row[0])),
                        int(value(row[1])),
                        thread(row[2]),
                        value(row[6]),
                        int(value(row[4])),
                        value(row[8]),
                    )
                )
    if Counter(m[3] for m in marks) != {"NTT_A": rounds, "NTT_B": rounds}:
        raise ValueError("missing Apple signposts")
    rows = []
    for start, duration, tid, name in sorted(marks):
        counts = Counter()
        covered = Counter()
        performance = 0
        for ts, dt, owner, event, v, core in samples:
            if owner == tid and start <= ts and ts + dt <= start + duration:
                counts[event] += v
                covered[event] += dt
                if event == "cycle" and core == "Performance":
                    performance += dt
        if not covered["cycle"] or not covered["l1d_miss_ld_spec"]:
            raise ValueError("missing cycles or L1D samples, check Xcode CPU Counters permissions")
        row = dict(
            slot=name[-1],
            start_ns=start,
            duration_ns=duration,
            ntts=count,
            performance_fraction=performance / covered["cycle"],
        )
        for event in EVENTS:
            coverage = covered[event] / duration
            row[event + "_coverage"] = coverage
            row[event + "_raw"] = counts.get(event)
            row[event + "_est_per_ntt"] = counts[event] / coverage / count if coverage else None
        rows.append(row)
    return rows


def capture(out, binary, params, w):
    developer = os.getenv("DEVELOPER_DIR", "/Applications/Xcode.app/Contents/Developer")
    xc = Path(developer) / "usr/bin/xctrace"
    options = Path(__file__).resolve().parent / "configs/apple_l1d.json"
    count = w["L"] * w["C"] * w["B"]
    butterflies = count * w["N"] // 2 * (w["N"].bit_length() - 1)
    reps = max(1, 128 * 524288 // butterflies)
    rounds = 6
    summary = {}
    for tag, mask in (("aa", 3), ("ab", 15)):
        payload = out / (tag + ".txt")
        payload.write_text(params + f"0 {reps} {rounds} {mask} -1\n")
        trace = out / (tag + ".trace")
        xml = out / (tag + ".xml")
        log = out / (tag + ".log")
        subprocess.run(
            [
                xc,
                "record",
                "--template",
                "CPU Counters",
                "--recording-options",
                options,
                "--output",
                trace,
                "--target-stdout",
                log,
                "--time-limit",
                "30s",
                "--launch",
                "--",
                binary,
                "profile",
                payload,
            ],
            check=True,
        )
        if "profile verified" not in log.read_text():
            raise ValueError("incomplete hardware experiment")
        subprocess.run(
            [
                xc,
                "export",
                "--input",
                trace,
                "--xpath",
                '/trace-toc/run[1]/data/table[@schema="OSSignpostIntervals" or @schema="MetricTableForThread"]',
                "--output",
                xml,
            ],
            check=True,
        )
        rows = intervals(xml, count * reps, rounds)
        table(out / f"pmu-{tag}.csv", rows)
        summary[tag] = {}
        for slot in ("A", "B"):
            block = [r for r in rows if r["slot"] == slot]
            summary[tag][slot] = {
                k: statistics.mean(r[k] for r in block)
                for k in block[0]
                if k.endswith(("_coverage", "_fraction", "_est_per_ntt"))
                and all(r[k] is not None for r in block)
            }
    dump(out / "pmu.json", summary)
    return summary
