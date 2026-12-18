"""Check transport, lifetime and numerical invariants independently of the scheduler."""

import base64
import csv
import gzip
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


def read(path):
    return json.loads(path.read_text())


def rows(path):
    with path.open() as f:
        return list(csv.DictReader(f))


class VRFTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.temp.name)
        for name in ("configs", "src", "workload", "visualization"):
            shutil.copytree(
                ROOT / name,
                cls.root / name,
                ignore=shutil.ignore_patterns("study", "study-*", "test-*", "*.zip", "__pycache__"),
            )
        for name in ("Makefile", "run.py", "settings.py", "measurements.py", "apple.py"):
            shutil.copy(ROOT / name, cls.root / name)

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def bench(self, *args, width=64, registers=128, error=None):
        g = read(self.root / "configs/hbm_vrf.json")
        g["vrf"].update(vector_length=width, register_count=registers)
        g["hbm"] = {k: 8 * width for k in g["hbm"]}
        (self.root / "profile.json").write_text(json.dumps(g))
        r = subprocess.run(
            [sys.executable, "run.py", "baseline", "--model", "profile.json", *args],
            cwd=self.root,
            capture_output=True,
            text=True,
        )
        if error:
            self.assertNotEqual(r.returncode, 0)
            self.assertIn(error, r.stderr)
            return
        self.assertEqual(r.returncode, 0, r.stderr)
        out = sorted((self.root / "results").glob("*-hbm_vrf"))[-1]
        self.assertTrue((out / "COMPLETE").is_file())
        return out

    def test_default_dit(self):
        out = self.named("hbm_vrf_512mb", "--trace", "100")
        t = read(out / "summary.json")
        self.assertEqual(t["modmul"], "montgomery")
        self.assertEqual(t["verified_coefficients"], 65536)
        self.assertEqual(t["vrf_read_B"], 12 * 2**20)
        self.assertEqual(t["vrf_write_B"], 8 * 2**20)
        self.assertEqual(t["root_loads"], 1024)
        self.assertEqual(t["shoup_loads"] + t["twiddle_loads"], 0)
        self.assertEqual(t["hbm_total_B"], 17301504)
        self.assertEqual(t["peak_vr"], 516)
        self.assertEqual({r["object"] for r in rows(out / "reuse.csv")}, {"coeff", "root"})
        self.assertEqual([int(r["root_loads"]) for r in rows(out / "stages.csv")],
                         [1] + [0] * 5 + [1 << i for i in range(10)])

    def test_shoup_dit(self):
        out = self.bench("--modmul", "shoup", "--trace", "12")
        t = read(out / "summary.json")
        self.assertEqual(t["verified_coefficients"], 65536)
        self.assertEqual(t["butterflies"], 524288)
        self.assertEqual(t["vrf_read_B"], 16 * 2**20)
        self.assertEqual(t["vrf_write_B"], 8 * 2**20)
        self.assertEqual(t["coeff_loads"], 16384)
        self.assertEqual(t["coeff_stores"], 16384)
        self.assertEqual(t["root_loads"], 64 + 4 * 512)
        self.assertEqual(t["shoup_loads"], t["root_loads"])
        self.assertEqual(t["hbm_total_B"], 18939904)
        self.assertEqual(t["peak_vr"], 68)
        self.assertEqual(len(rows(out / "events.csv")), 12)
        # A truncated trace must not fabricate data for later stages in the viewer.
        js = (out / "trace.html").read_text().split("const stages = ", 1)[1]
        pages, _ = json.JSONDecoder().raw_decode(js)
        self.assertTrue(all(not page["data"] for page in pages[1:]))
        self.assertEqual(
            gzip.decompress(base64.b64decode(pages[0]["data"])),
            (out / "events.csv").read_bytes().split(b"\n", 1)[1],
        )
        self.assertEqual(len(rows(out / "vrf_occupancy.csv")), 12)
        stages = rows(out / "stages.csv")
        self.assertEqual(
            [int(r["root_loads"]) for r in stages],
            [1, 0, 0, 0, 0, 0, 1, 2, 4, 8, 16, 32, 512, 512, 512, 512],
        )
        self.assertEqual([int(r["end_vr"]) for r in stages], [4] * 5 + [2] * 11)
        reuse = rows(out / "reuse.csv")
        root0 = next(r for r in reuse if r["object"] == "root" and r["vector"] == "0")
        self.assertEqual(int(root0["loads"]), 1)
        self.assertEqual(int(root0["words_read"]), 6 * 32768)

    def test_aos_physical_vectors(self):
        out = self.bench("--layout", "aos", "--N", "32", "--trace", width=4, registers=5)
        t = read(out / "summary.json")
        self.assertEqual(t["layout"], "aos")
        self.assertEqual(t["root_loads"] + t["shoup_loads"], 0)
        self.assertEqual(t["peak_vr"], 5)
        self.assertEqual(t["coeff_loads"], 5 * 8)
        self.assertEqual(t["vrf_read_B"], 5 * 32 * 16)
        events = rows(out / "events.csv")
        loads = [e for e in events if e["op"] == "LOAD" and e["object"] == "twiddle"]
        self.assertEqual(len(loads), t["twiddle_loads"])
        self.assertEqual(t["hbm_interleaved_read_B"], len(loads) * 32)
        for e in loads:
            self.assertEqual(int(e["address_B"]), 32 * 8 + 32 * int(e["vector"]))
        pairs = [e for e in events if e["op"] == "VRF_READ" and e["object"] == "twiddle"]
        self.assertEqual(sum(int(e["bytes"]) for e in pairs), 5 * 16 * 16)
        for e in pairs:
            k = (1 << int(e["stage"])) + int(e["j"])
            self.assertEqual(int(e["address_B"]), 32 * 8 + 16 * k)
            self.assertIn(int(e["bytes"]), (16, 32))

    def test_aos_global_prefetch(self):
        out = self.named("hbm_vrf_512mb", "--layout", "aos", "--N", "1024", "--trace",
                         schedule="global_prefetch")
        stats = read(out / "model.json")
        events = rows(out / "B1/events.csv")
        ahead = [e for e in events if e["op"] == "PREFETCH"]
        self.assertEqual(len(ahead), stats["B1"]["prefetch_issued"])
        self.assertTrue(any(e["object"] == "twiddle" for e in ahead))
        self.assertEqual(stats["A"]["hbm_total_B"], stats["B1"]["hbm_total_B"])
        self.assertEqual(stats["B1"]["twiddle_loads"], 32)
        self.assertEqual(stats["B1"]["hbm_read_B"],
                         sum(int(e["bytes"]) for e in events if e["op"] in ("PREFETCH", "LOAD")))

    def test_aos_padding_and_scalar(self):
        for width in (1, 32):
            out = self.bench("--layout", "aos", "--N", "8", "--L", "2", "--trace", width=width)
            for i in (0, 1):
                loads = [e for e in rows(out / "events.csv") if e["op"] == "LOAD"
                         and e["object"] != "coeff" and int(e["ntt"]) == i]
                if width == 1:
                    self.assertEqual([int(e["address_B"]) for e in loads[:2]],
                                     [144 + 128 * i, 152 + 128 * i])
                else:
                    self.assertEqual([int(e["address_B"]) for e in loads], [512 + 256 * i])

    def test_trace_state_machine(self):
        out = self.bench("--N", "32", "--trace", width=4, registers=6)
        events = rows(out / "events.csv")
        occupancy = rows(out / "vrf_occupancy.csv")
        t = read(out / "summary.json")
        self.assertEqual(len(events), t["events"])
        self.assertEqual(len(events), len(occupancy))
        live, dirty, loaded = set(), set(), set()
        for i, (e, o) in enumerate(zip(events, occupancy)):
            self.assertEqual(int(e["event"]), i)
            self.assertEqual(e["event"], o["event"])
            op, r = e["op"], e["vr"]
            if op == "ALLOC":
                self.assertNotIn(r, live)
                self.assertTrue(2 <= int(r) < 6)
                live.add(r)
            elif op == "RELEASE":
                self.assertNotIn(r, dirty)
                live.remove(r)
                loaded.remove(r)
            elif op == "LOAD":
                self.assertIn(r, live)
                self.assertNotIn(r, loaded)
                loaded.add(r)
            elif op == "STORE":
                dirty.remove(r)
            elif op == "VRF_WRITE":
                self.assertIn(r, loaded)
                self.assertEqual(e["object"], "coeff")
                dirty.add(r)
            elif op == "VRF_READ":
                self.assertIn(r, loaded)
            else:
                self.assertEqual(op, "COMPUTE")
                self.assertGreater(int(e["butterflies"]), 0)
            if op in ("LOAD", "STORE"):
                self.assertEqual(int(e["bytes"]), 32)
                self.assertEqual(int(e["address_B"]) % 32, 0)
            self.assertEqual(int(e["occupied_vr"]), len(live) + 2)
            self.assertEqual(int(o["free_vr"]), 4 - len(live))
        self.assertFalse(live or dirty or loaded)
        for row in rows(out / "vrf_lifetime.csv"):
            ids = [
                int(row[k])
                for k in (
                    "allocation",
                    "load_event",
                    "first_use_event",
                    "last_use_event",
                    "store_event",
                    "release_event",
                )
                if row[k]
            ]
            self.assertEqual(ids, sorted(ids))
            self.assertTrue(all(events[i]["allocation"] == row["allocation"] for i in ids))
            self.assertEqual(bool(row["store_event"]), row["object"] == "coeff")
        self.assertEqual(sum(int(e["butterflies"]) for e in events), 80)

    def test_register_threshold(self):
        # half=8, V=4 needs two Montgomery roots plus two coefficient and two scratch.
        for R, loads in [(5, 4), (6, 2)]:
            out = self.bench("--N", "32", "--trace", "0", width=4, registers=R)
            self.assertEqual(int(rows(out / "stages.csv")[3]["root_loads"]), loads)
            self.assertFalse((out / "events.csv").exists())
            self.assertGreater(read(out / "summary.json")["events"], 0)

    def test_padding_and_rns(self):
        out = self.bench("--N", "8", "--L", "3", "--B", "2", "--C", "2", width=64, registers=5)
        t = read(out / "summary.json")
        self.assertEqual(t["verified_coefficients"], 96)
        self.assertEqual(t["hbm_total_B"], 12 * (3 * 2 + 1) * 512)
        self.assertEqual(t["peak_vr"], 4)
        self.assertEqual(t["traced_events"], 0)
        r = rows(out / "stages.csv")
        self.assertEqual([int(x["limb"]) for x in r if x["stage"] == "0"], [0, 1, 2] * 4)
        roots = [int(x["address_B"]) for x in rows(out / "reuse.csv") if x["object"] == "root"]
        self.assertEqual(roots, [12 * 512, 13 * 512, 14 * 512] * 4)

    def test_bad_load_granularity(self):
        import settings

        g = read(self.root / "configs/hbm_vrf.json")
        g["hbm"]["load_bytes"] = 64
        profile = self.root / "mismatch.json"
        profile.write_text(json.dumps(g))
        with self.assertRaisesRegex(ValueError, "load_bytes"):
            settings.geometry(profile, dict(N=65536, L=1, C=1, B=1))

    def test_invalid_hardware(self):
        self.bench(registers=4, error="VRF overflow")
        self.bench("--modmul", "shoup", registers=5, error="VRF overflow")
        self.bench(width=7, error="power of two")
        self.bench("--native", error="without CPU timing")
        self.bench("--V", "32", error="must match")

    def named(self, hardware, *args, schedule="baseline"):
        r = subprocess.run(
            [
                sys.executable,
                "run.py",
                "--workload",
                "single_ntt",
                "--hardware",
                hardware,
                "--schedule",
                schedule,
                *args,
            ],
            cwd=self.root,
            text=True,
            capture_output=True,
        )
        self.assertEqual(r.returncode, 0, r.stderr)
        return sorted((self.root / "results").iterdir())[-1]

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
        out = self.named("hbm_vrf_512mb", "--cycles", "pipeline", "--trace", "10")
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

    def test_cycle_invalid_options(self):
        import settings

        for options, message in [
            (["--schedule", "global_prefetch"], "without prefetch"),
            (["--hardware", "generic_cpu"], "HBM/VRF Montgomery"),
            (["--layout", "aos"], "HBM/VRF Montgomery"),
            (["--model", "configs/hbm_vrf.json"], "timing section"),
        ]:
            result = subprocess.run([sys.executable, "run.py", "--cycles", "pipeline", *options],
                                    cwd=self.root, text=True, capture_output=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(message, result.stderr)
        for unit, field, value in [("vrf", "port_width_bytes", 7), ("hbm", "load_latency_cycles", 2),
                                   ("compute", "lanes", 0), ("hbm", "max_outstanding", True)]:
            g = read(self.root / "configs/hardware/hbm_vrf_512mb.json")
            g["timing"][unit][field] = value
            with self.assertRaises(ValueError):
                settings.validate_timing(g["timing"], 512)

    def test_same_kernel_and_workload(self):
        args = ["--N", "128", "--C", "2", "--B", "2", "--L", "2", "--trace"]
        cpu = self.named("generic_cpu", *args)
        vrf = self.named("hbm_vrf_512mb", *args)
        self.assertEqual(read(cpu / "workload.json"), read(vrf / "workload.json"))
        self.assertEqual(read(cpu / "metadata.json")["build"], read(vrf / "metadata.json")["build"])
        self.assertEqual(read(vrf / "summary.json")["capacity_B"], 512 * 2**20)
        self.assertEqual(rows(vrf / "vrf_occupancy.csv")[0]["free_vr"], str(1048576 - 3))
        a = read(cpu / "model.json")["A"]
        b = read(vrf / "model.json")["A"]
        for key in ("logical_read_B", "logical_write_B", "butterflies"):
            self.assertEqual(a[key], b[key])

        # Expand vector reads and compare the actual logical traversal of all transforms.
        def indices(path, op):
            return [
                (r["ntt"], r["stage"], r["step"], int(r["index"]) + offset)
                for r in rows(path)
                if r["object"] == "root" and r["op"] == op
                for offset in range(int(r.get("bytes", 8)) // 8)
            ]

        self.assertEqual(
            indices(cpu / "A/events.csv", "LD"), indices(vrf / "events.csv", "VRF_READ")
        )

    def test_prefetch_is_an_early_transfer(self):
        out = self.named("hbm_vrf_64kb", "--N", "1024", "--trace", schedule="prefetch")
        models = read(out / "model.json")
        self.assertEqual(models["A"], models["B0"])
        self.assertEqual((out / "A/events.csv").read_bytes(), (out / "B0/events.csv").read_bytes())
        self.assertEqual(models["A"]["hbm_total_B"], models["B1"]["hbm_total_B"])
        events = rows(out / "B1/events.csv")
        prefetched = [e for e in events if e["op"] == "PREFETCH"]
        self.assertTrue(prefetched)
        self.assertEqual(len(prefetched), models["B1"]["prefetch_issued"])
        used = {}
        for e in events:
            if e["op"] == "VRF_READ":
                used.setdefault(e["allocation"], int(e["step"]))
        for e in prefetched:
            self.assertLess(int(e["step"]), used[e["allocation"]])
        self.assertEqual(
            sum(int(e["bytes"]) for e in events if e["op"] in ("PREFETCH", "LOAD")),
            models["B1"]["hbm_read_B"],
        )
        # Recreate the standalone HTML using only saved artifacts.
        view = out / "B1/trace.html"
        original = view.read_bytes()
        view.unlink()
        subprocess.run(
            [sys.executable, "visualization/trace.py", out / "B1"],
            cwd=self.root,
            check=True,
            capture_output=True,
        )
        self.assertEqual(original, view.read_bytes())

    def test_prefetch_with_no_spare_registers(self):
        profile = read(self.root / "configs/hbm_vrf.json")
        profile["vrf"].update(register_count=5, vector_length=1)
        profile["hbm"] = {k: 8 for k in profile["hbm"]}
        profile["name"] = "small"
        (self.root / "small.json").write_text(json.dumps(profile))
        out = self.named("small.json", "--N", "16", "--trace", "0", schedule="prefetch")
        b = read(out / "model.json")["B1"]
        self.assertEqual(b["peak_vr"], 5)
        self.assertEqual(b["prefetch_issued"], 0)
        self.assertEqual(b["model"], "small")
