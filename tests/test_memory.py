import json
import settings
from support import Benchmark, read, rows


class MemoryTests(Benchmark):
    def bench(self, *args, width=64, registers=128, error=None):
        g = read(self.root / "configs/hardware/hbm_vrf_64kb.json")
        g["vrf"].update(vector_length=width, register_count=registers)
        g["hbm"] = {k: 8 * width for k in g["hbm"]}
        # A memory-only profile is valid without timing fields.
        del g["timing"]
        (self.root / "profile.json").write_text(json.dumps(g))
        return self.run_bench("--hardware", "profile.json", "--cycles", "off", *args, error=error)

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

    def test_memory_only_report(self):
        out = self.bench("--N", "2", "--trace", "0", width=4)
        report = (out / "report.txt").read_text()
        self.assertIn("Off (memory only)", report)
        self.assertIn("4 elements", report)
        self.assertNotIn("Simulated Time", report)
        self.assertNotIn("Total Cycles", report)
        self.assertNotIn("Clock Frequency", report)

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
        g = read(self.root / "configs/hardware/hbm_vrf_64kb.json")
        g["hbm"]["load_bytes"] = 64
        profile = self.root / "mismatch.json"
        profile.write_text(json.dumps(g))
        with self.assertRaisesRegex(ValueError, "load_bytes"):
            settings.hardware(profile, dict(N=65536), "off")

    def test_invalid_hardware(self):
        self.bench(registers=4, error="VRF overflow")
        self.bench(width=7, error="power of two")

    def test_timing_does_not_change_traffic(self):
        args = ("--N", "128", "--C", "2", "--B", "2", "--L", "2", "--trace")
        off = self.run_bench(*args, "--cycles", "off")
        self.assertNotIn("cycles", read(off / "summary.json"))
        self.assertFalse((off / "stage_cycles.csv").exists())
        for mode in ("serial", "pipeline"):
            timed = self.run_bench(*args, "--cycles", mode)
            for path in off.glob("*.csv"):
                self.assertEqual(path.read_bytes(), (timed / path.name).read_bytes(), path.name)

    def test_constrained_vrf(self):
        out = self.named("hbm_vrf_64kb", "--trace", "0")
        t = read(out / "summary.json")
        # Stages 0..12 retain 128 vectors in total. Only stages 13..15 stream.
        self.assertEqual((t["peak_vr"], t["root_loads"]), (68, 128 + 3 * 512))
        self.assertEqual([r["twiddle_policy"] for r in rows(out / "stages.csv")][12:],
                         ["resident", "stream", "stream", "stream"])
        self.assertEqual(t["hbm_total_B"], 17629184)
        self.assertEqual(t["cycles"]["mode"], "pipeline")
