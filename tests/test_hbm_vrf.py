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
        out = self.bench("--trace", "12")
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
        # half=8, V=4 needs four TW registers plus two coefficient and two scratch.
        for R, loads in [(7, 4), (8, 2)]:
            out = self.bench("--N", "32", "--trace", "0", width=4, registers=R)
            self.assertEqual(int(rows(out / "stages.csv")[3]["root_loads"]), loads)
            self.assertFalse((out / "events.csv").exists())
            self.assertGreater(read(out / "summary.json")["events"], 0)

    def test_padding_and_rns(self):
        out = self.bench("--N", "8", "--L", "3", "--B", "2", "--C", "2", width=64, registers=5)
        t = read(out / "summary.json")
        self.assertEqual(t["verified_coefficients"], 96)
        self.assertEqual(t["hbm_total_B"], 12 * (3 * 2 + 2) * 512)
        self.assertEqual(t["peak_vr"], 5)
        self.assertEqual(t["traced_events"], 0)
        r = rows(out / "stages.csv")
        self.assertEqual([int(x["limb"]) for x in r if x["stage"] == "0"], [0, 1, 2] * 4)
        roots = [int(x["address_B"]) for x in rows(out / "reuse.csv") if x["object"] == "root"]
        self.assertEqual(roots, [12 * 512, 14 * 512, 16 * 512] * 4)

    def test_bad_load_granularity(self):
        import settings

        g = read(self.root / "configs/hbm_vrf.json")
        g["hbm"]["load_bytes"] = 64
        profile = self.root / "mismatch.json"
        profile.write_text(json.dumps(g))
        with self.assertRaisesRegex(ValueError, "load_bytes"):
            settings.geometry(profile, dict(N=65536, L=1, C=1, B=1))

    def test_invalid_hardware(self):
        self.bench(registers=5, error="VRF overflow")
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
        profile["vrf"].update(register_count=6, vector_length=1)
        profile["hbm"] = {k: 8 for k in profile["hbm"]}
        profile["name"] = "small"
        (self.root / "small.json").write_text(json.dumps(profile))
        out = self.named("small.json", "--N", "16", "--trace", "0", schedule="prefetch")
        b = read(out / "model.json")["B1"]
        self.assertEqual(b["peak_vr"], 6)
        self.assertEqual(b["prefetch_issued"], 0)
        self.assertEqual(b["model"], "small")
