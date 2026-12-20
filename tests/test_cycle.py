import base64
import gzip
import hashlib
import json
import settings
from support import Benchmark, read, rows


class CycleTests(Benchmark):
    def test_cycle_serial_and_pipeline(self):
        # N=2 shares a single coefficient vector. Two 512 B reads and one store.
        for mode, expected in [("serial", 3 * 200 + 3 * 2 + 8 + 2), ("pipeline", 415)]:
            out = self.named("hbm_vrf_512mb", "--cycles", mode, "--N", "2")
            t = read(out / "summary.json")["cycles"]
            self.assertEqual(t["total_cycles"], expected)
            self.assertEqual(t["epilogue_cycles"], 200)
            self.assertEqual(t["prologue_cycles"] + t["mainloop_cycles"], expected - 200)
            self.assertEqual(t["hbm_busy_cycles"], 12)
            self.assertEqual(t["peak_outstanding"], 1 if mode == "serial" else 2)
            events = rows(out / "memory_timeline.csv")
            self.assertEqual(len(events), 13)
            if mode == "pipeline":
                self.assertEqual([(e["issue_cycle"], e["ready_cycle"], e["first_use_cycle"])
                                  for e in events if e["op"] == "LOAD"],
                                 [("0", "200", "204"), ("4", "204", "204")])
                self.assertEqual(events[7]["issue_cycle"], "206")
                self.assertEqual(events[10]["issue_cycle"], "215")

    def test_stage_and_event_timelines(self):
        # N=128, full traces generated from 245015a before backend removal.
        expected = {
            "serial": "181dfabbf00aa12220d5aa2ec30e489afd0c22a32d4cc1d8c2285b28edcdadee",
            "pipeline": "b0cfd16b348f4235ee9864de29309c56540ea0f647870861286083c2cbaaac0c",
        }
        for mode, digest in expected.items():
            out = self.run_bench("--cycles", mode, "--N", "128", "--trace")
            files = ("stage_cycles.csv", "memory_timeline.csv", "group_timeline.csv")
            data = b"".join((out / name).read_bytes() for name in files)
            self.assertEqual(hashlib.sha256(data).hexdigest(), digest)

    def test_cycle_full_vector(self):
        # Stage 6 is one full cold step: 3 reads, 8 groups, 2 buffered stores.
        out = self.named("hbm_vrf_512mb", "--cycles", "pipeline", "--N", "128")
        stages = rows(out / "stage_cycles.csv")
        self.assertEqual(int(stages[0]["groups"]), 64)
        self.assertEqual(int(stages[-1]["total_cycles"]), 430)
        self.assertEqual(int(stages[-1]["compute_busy_cycles"]), 15)
        self.assertEqual(int(stages[-1]["peak_outstanding"]), 3)
        js = (out / "trace.html").read_text().split("const stages = ", 1)[1]
        pages, _ = json.JSONDecoder().raw_decode(js)
        self.assertEqual(pages[-1]["cycles"]["total_cycles"], "430")
        data = gzip.decompress(base64.b64decode(pages[0]["data"]))
        self.assertEqual(data.splitlines()[1].split(b",")[-3:], [b"0", b"200", b"204"])
        start = int(stages[-1]["start_cycle"])
        group = [r for r in rows(out / "group_timeline.csv") if r["stage"] == "6"]
        self.assertEqual(len(group), 8)
        for i, row in enumerate(group):
            for key, base in zip(("read_issue", "read_ready", "compute_issue", "compute_ready",
                                  "write_issue", "write_ready"), (208, 210, 210, 218, 218, 219)):
                self.assertEqual(int(row[key]), start + i + base)
        times = rows(out / "memory_timeline.csv")
        events = rows(out / "events.csv")
        self.assertEqual(len(times), len(events))
        available = {}
        for row, event in zip(times, events):
            for key in ("event", "ntt", "stage", "step", "op", "vr", "allocation", "address_B"):
                self.assertEqual(row[key], event[key])
            issue, ready = int(row["issue_cycle"]), int(row["ready_cycle"])
            self.assertTrue(int(stages[int(row["stage"])]["start_cycle"]) <= issue <= ready
                            <= int(stages[int(row["stage"])]["end_cycle"]))
            if row["op"] == "LOAD":
                self.assertGreaterEqual(int(row["first_use_cycle"]), ready)
                available[row["allocation"]] = ready
            if row["op"] == "VRF_READ":
                self.assertGreaterEqual(issue, available[row["allocation"]])
        self.assertEqual([int(e["issue_cycle"]) - start for e in times
                          if e["stage"] == "6" and e["op"] == "STORE"], [226, 230])

    def test_cycle_profile_and_rns(self):
        g = read(self.root / "configs/hardware/hbm_vrf_512mb.json")
        t = g["timing"]
        t["clock_frequency_mhz"] = 500
        t["hbm"].update(max_outstanding=1, store_latency_cycles=300)
        t["vrf"].update(read_ports=1, write_ports=1)
        t["compute"].update(lanes=4, butterfly_ii_cycles=5)
        custom = self.root / "custom.json"
        custom.write_text(json.dumps(g))
        args = ("--N", "16", "--L", "2", "--cycles", "pipeline")
        out = self.named(str(custom), *args, "--trace", "0")
        self.assertFalse((out / "memory_timeline.csv").exists())
        self.assertFalse((out / "group_timeline.csv").exists())
        report = (out / "report.txt").read_text()
        self.assertIn("500 MHz", report)
        self.assertIn("Load 200, store 300", report)
        self.assertIn("N=16  L=2  C=1  B=1", report)
        self.assertIn("Latency 8, II 5", report)
        stats = read(out / "summary.json")["cycles"]
        self.assertEqual(stats["epilogue_cycles"], 600)
        self.assertEqual(stats["peak_outstanding"], 1)
        self.assertEqual(stats["simulated_ns"], 2 * stats["total_cycles"])
        self.assertGreater(stats["compute_queue_cycles"], 0)
        self.assertGreater(stats["read_port_stall_cycles"], 0)
        self.assertGreater(stats["write_queue_cycles"], 0)
        clipped = self.named(str(custom), *args, "--trace", "2")
        self.assertEqual(read(clipped / "summary.json")["cycles"], stats)
        timeline = rows(clipped / "memory_timeline.csv")
        self.assertEqual(len(timeline), 2)
        self.assertEqual(timeline[1]["first_use_cycle"], "400")

    def test_cycle_baseline_regression(self):
        out = self.run_bench("--trace", "10")
        self.assertFalse((out / "report.md").exists())
        lines = (out / "report.txt").read_text().splitlines()
        self.assertEqual([s for s in lines if s and not s.startswith("  ")], ["Summary", "Configuration"])
        fields = [" ".join(line.split()) for line in lines]
        self.assertIn("Total Cycles 2,569,280", fields)
        self.assertIn("HBM Traffic 16.50 MiB", fields)
        self.assertIn("Memory Stall Ratio 90.39%", fields)
        t = read(out / "summary.json")
        self.assertEqual(t["hbm_total_B"], 17301504)
        self.assertEqual(t["events"], 486400)
        self.assertEqual(t["prefetch_issued"], 0)
        c = t["cycles"]
        self.assertEqual(c["groups"], 110592)
        self.assertEqual(c["total_cycles"], 2569280)
        self.assertEqual(c["hbm_busy_cycles"], t["hbm_total_B"] // 128)
        self.assertEqual(c["vrf_compute_overlap_cycles"], 158720)
        self.assertEqual(c["overlap_cycles"], 0)

    def test_cycle_buffered_store_overlap(self):
        # A long buffered store remains in flight during the next vector.
        g = read(self.root / "configs/hardware/hbm_vrf_512mb.json")
        g["timing"]["hbm"].update(store_latency_cycles=400)
        custom = self.root / "slow-store.json"
        custom.write_text(json.dumps(g))
        out = self.named(str(custom), "--N", "128", "--cycles", "pipeline", "--trace", "0")
        first = rows(out / "stage_cycles.csv")[0]
        self.assertEqual(int(first["inflight_overlap_cycles"]), 32 + 8 - 1)
        self.assertEqual(int(first["overlap_cycles"]), 0)

    def test_serial_baseline_regression(self):
        out = self.run_bench("--cycles", "serial", "--trace", "0")
        t = read(out / "summary.json")
        self.assertEqual(t["cycles"]["total_cycles"], 8527872)
        self.assertEqual(t["cycles"]["groups"], 110592)
        self.assertEqual(t["hbm_total_B"], 17301504)
        self.assertEqual(t["peak_vr"], 516)
        self.assertEqual(t["events"], 486400)

    def test_invalid_timing(self):
        g = read(self.root / "configs/hardware/hbm_vrf_512mb.json")
        del g["timing"]
        (self.root / "profile.json").write_text(json.dumps(g))
        self.run_bench("--hardware", "profile.json", error="timing section")
        for unit, field, value in [("vrf", "port_width_bytes", 7), ("hbm", "load_latency_cycles", 2),
                                   ("compute", "lanes", 0), ("hbm", "max_outstanding", True)]:
            g = read(self.root / "configs/hardware/hbm_vrf_512mb.json")
            g["timing"][unit][field] = value
            with self.assertRaises(ValueError):
                settings.validate_timing(g["timing"], 512)
