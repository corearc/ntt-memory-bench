"""Compare both memory backends against the document's global block stream."""

import csv
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


def read(file):
    return json.loads(file.read_text())


def rows(file):
    with file.open() as f:
        return list(csv.DictReader(f))


class GlobalPrefetchTests(unittest.TestCase):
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

    def run_global_prefetch(self, *args, invalid=False):
        result = subprocess.run(
            [sys.executable, "run.py", "--schedule", "global_prefetch", *args],
            cwd=self.root,
            capture_output=True,
            text=True,
        )
        if invalid:
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("global_prefetch requires", result.stderr)
            return
        self.assertEqual(result.returncode, 0, result.stderr)
        out = sorted((self.root / "results").iterdir())[-1]
        self.assertTrue((out / "COMPLETE").is_file())
        self.assertEqual(read(out / "schedule.json")["name"], "global_prefetch")
        self.assertTrue(read(out / "schedule.json")["policies"][0]["global_prefetch"])
        return out

    def test_original_harness(self):
        harness = self.root / "workload/workload.hpp"
        self.assertEqual(
            hashlib.sha256(harness.read_bytes()).hexdigest(),
            "87214be871f3fbff08932572ab82542ec80b8f2e1fd9ba980d711dd90bf3a48c",
        )

    def test_reference_counts(self):
        args = ("--workload", "rns_ntt_n1024_l4", "--trace", "3200")
        cpu = self.run_global_prefetch(*args, "--hardware", "generic_cpu")
        vrf = self.run_global_prefetch(*args, "--hardware", "hbm_vrf_512mb")
        host = self.root / "build/harness/host_workload.hpp"
        if host.exists():
            original = (ROOT / "workload/workload.hpp").read_bytes()
            start = b"// ---- Progress / summary sink"
            self.assertEqual(host.read_bytes().split(start)[1], original.split(start)[1])
        for file in ["schedule_stages.csv", "schedule_events.csv", "schedule_report.json"]:
            self.assertEqual((cpu / "B1" / file).read_bytes(), (vrf / "B1" / file).read_bytes())
        counters = read(cpu / "B1/schedule_report.json")
        for path in (cpu, vrf):
            for header in ("workload.hpp", "ntt_kernel.hpp", "memory_primitives.hpp", "Makefile"):
                rel = Path("workload") / header
                self.assertEqual((path / "source" / rel).read_bytes(), (ROOT / rel).read_bytes())
            self.assertEqual(read(path / "model.json")["B1"]["schedule_report"], counters)
            self.assertEqual(
                read(path / "summary.json")["4"]["traffic"]["B1"]["schedule_report"], counters
            )
        expected = dict(
            steps=1023,
            prefetch_issued=1023,
            prologue_issued=4,
            cross_stage_issued=31,
            ready_checks=1023,
            prefetch_stage_twiddle=7,
            prefetch_stalls=0,
            data_loads=2046,
            data_stores=2046,
            butterflies=1040,
            tw_loads=0,
            tw_loads_hit_buf=24,
        )
        self.assertEqual(counters, dict(ntt_count=4, **{k: 4 * v for k, v in expected.items()}))
        self.assertEqual(read(cpu / "model.json")["B1"]["prefetch_issued"], 4 * (2 * 1023 + 7))
        self.assertEqual(read(vrf / "model.json")["B1"]["shoup_loads"], 0)
        self.assertEqual(read(vrf / "model.json")["B1"]["butterflies"], 4 * 5120)
        self.assertEqual(len(rows(vrf / "B1/schedule_events.csv")), 3200)
        self.assertEqual(len(rows(vrf / "B1/schedule_stages.csv")), 40)

    def test_global_stream(self):
        out = self.run_global_prefetch(
            "--N",
            "8",
            "--V",
            "2",
            "--prefetch-sweep",
            "0",
            "2",
            "16",
            "--logical",
            "--trace",
            "--reps",
            "2",
            "--native",
            "--pairs",
            "1",
        )
        stream = [(1, 0), (1, 1), (1, 2), (1, 3), (2, 0), (2, 1), (3, 0)]
        for d in (0, 2, 16):
            path = out / f"d{d}"
            self.assertEqual(read(path / "logical.json")["B0"]["prefetch_issued"], 0)
            self.assertEqual(
                {r["workload_reps"] for r in rows(path / "warm-time-samples.csv")}, {"2"}
            )
            events = rows(path / "B1/schedule_events.csv")
            expected = [("PROLOGUE", 0, 0, 0)]
            expected += [("ISSUE", 0, t, 1) for t in range(min(d, 7))]
            for i in range(7):
                if i + d < 7:
                    expected.append(("ISSUE", i, i + d, 0))
                expected.extend([("READY", i, i, 0), ("EXEC", i, i, 0)])
            expected.append(("EPILOGUE", 6, 6, 0))
            for ntt in ("0", "1"):
                self.assertEqual(
                    [
                        (e["op"], int(e["step"]), int(e["target_step"]), int(e["in_prologue"]))
                        for e in events
                        if e["ntt"] == ntt
                    ],
                    expected,
                )
            for e in events:
                t = int(e["target_step"])
                self.assertEqual((int(e["target_stage"]), int(e["target_block"])), stream[t])
                self.assertEqual(e["target_phase"], "A" if t < 6 else "B")
                self.assertEqual(
                    int(e["prefetch_stage_twiddle"]), int(e["op"] == "ISSUE" and t in (0, 4))
                )
            hints = [e for e in rows(path / "B1/events.csv") if e["op"] == "PF" and e["ntt"] == "0"]
            self.assertEqual(len(hints), 16)
            self.assertFalse(any(e["object"] == "shoup" for e in hints))
            self.assertFalse(any(e["target_step"] == "6" and e["object"] != "coeff" for e in hints))

    def test_cross_stage_dependencies(self):
        g = read(self.root / "configs/hbm_vrf.json")
        g["vrf"]["vector_length"] = 2
        g["hbm"] = {key: 16 for key in g["hbm"]}
        profile = self.root / "small.json"
        profile.write_text(json.dumps(g))
        args = ("--N", "8", "--hardware", str(profile), "--prefetch-distance", "2")
        out = self.run_global_prefetch(*args, "--trace")
        events = rows(out / "B1/events.csv")
        # Step 2 issues for step 4. Both vectors have been written back.
        # Step 3 issues for step 5. Its own output is still pending.
        pf = [
            (int(e["step"]), int(e["vector"]))
            for e in events
            if e["op"] == "PREFETCH" and e["object"] == "coeff"
        ]
        self.assertIn((2, 0), pf)
        self.assertIn((2, 1), pf)
        self.assertIn((3, 2), pf)
        self.assertNotIn((3, 3), pf)
        self.assertFalse(any(step == 4 for step, _ in pf))
        g["vrf"]["register_count"] = 5
        profile.write_text(json.dumps(g))
        tight = self.run_global_prefetch(*args, "--trace", "0")
        self.assertFalse((tight / "B1/schedule_events.csv").exists())
        self.assertEqual(
            read(tight / "B1/schedule_report.json"), read(out / "B1/schedule_report.json")
        )
        stats = read(tight / "model.json")
        self.assertLess(stats["B1"]["prefetch_issued"], len(pf))
        self.assertEqual(stats["B1"]["hbm_read_B"], stats["A"]["hbm_read_B"])
        self.assertLessEqual(stats["B1"]["peak_vr"], 5)

    def test_invalid_overrides(self):
        for args in [
            ("--no-cross-stage",),
            ("--prefetch-target", "root"),
            ("--prefetch-interval", "2"),
            ("--prefetch-stages", "1"),
        ]:
            self.run_global_prefetch(*args, invalid=True)
