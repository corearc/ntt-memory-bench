"""End-to-end tests run with no Git checkout, previous binary, or external data."""

import csv
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

import settings

ROOT = Path(__file__).resolve().parents[1]


def read(file):
    return json.loads(file.read_text())


def rows(file):
    with file.open() as f:
        return list(csv.DictReader(f))


class BenchTests(unittest.TestCase):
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

    def bench(self, *args):
        run = subprocess.run(
            [sys.executable, "run.py", "prefetch_v1", *args],
            cwd=self.root,
            text=True,
            capture_output=True,
        )
        self.assertEqual(run.returncode, 0, run.stderr)
        out = sorted((self.root / "results").iterdir())[-1]
        self.assertTrue((out / "COMPLETE").is_file())
        return out

    def dense(self, out):
        w = read(out / "workload.json")
        suffix = "" if w["layout"] == "single" else "-" + w["layout"]
        binary = self.root / "build/harness" / f"ntt-{w['N'].bit_length() - 1}{suffix}"
        params = settings.parameters(w, read(out / "prefetch.json"))
        return subprocess.check_output([binary, "dense"], input=params.encode())

    def test_default_regression(self):
        out = self.bench("--model", "configs/generic_cpu.json",
                         "--prefetch", "configs/prefetch/stage15.json")
        meta = read(out / "metadata.json")
        self.assertEqual((meta["modmul"], meta["layout"]), ("montgomery", "single"))
        self.assertEqual(meta["table_payload_bytes"], 65536 * 8)
        self.assertEqual(meta["coefficient_domain"], "ordinary")
        self.assertEqual(meta["twiddle_domain"], "montgomery")
        model = read(out / "model.json")
        self.assertEqual(model["A"]["logical_read_B"], 12 * 2**20)
        self.assertEqual(model["A"]["logical_write_B"], 8 * 2**20)
        self.assertEqual(model["B1"]["prefetch_issued"], 4096)
        self.assertEqual({r["object"] for r in rows(out / "B1/stages.csv")}, {"coeff", "root"})
        self.assertEqual(
            hashlib.sha256(self.dense(out)).hexdigest(),
            "36e6fae89e6bf0dd0b4ca238ed4098378d75a34cb7fd2e2a40e52f31f804bcb7",
        )

    def test_shoup_regression(self):
        out = self.bench(
            "--modmul", "shoup",
            "--model", "configs/generic_cpu.json", "--prefetch", "configs/prefetch/stage15.json"
        )
        self.assertEqual(
            hashlib.sha256(self.dense(out)).hexdigest(),
            "36e6fae89e6bf0dd0b4ca238ed4098378d75a34cb7fd2e2a40e52f31f804bcb7",
        )
        # Reindex natural frequencies into the original 081fbfb output layout.
        data = self.dense(out)
        order = (int(f"{i:016b}"[::-1], 2) for i in range(65536))
        self.assertEqual(
            hashlib.sha256(b"".join(data[k * 8 : k * 8 + 8] for k in order)).hexdigest(),
            "9aa981120970990ab07703186578c07d551a4b5b3c26f29a1558c4fc3f06a4bc",
        )
        self.assertEqual((out / "A/stages.csv").read_bytes(), (out / "B0/stages.csv").read_bytes())
        data = read(out / "model.json")
        a = data["A"]
        for key, expected in dict(
            logical_read_B=16777216,
            logical_write_B=8388608,
            model_L1_fills=172544,
            model_L2_fills=26624,
            model_memory_read_B=1703936,
            model_memory_write_B=131072,
        ).items():
            self.assertEqual(a[key], expected, key)
        self.assertEqual(data["B1"]["prefetch_issued"], 8192)
        self.assertEqual(data["B1"]["model_L1_sw_unused_evicted"], 8192)
        self.assertEqual(data["B1"]["model_L1_demand_misses"], 172544)
        for r in rows(out / "A/stages.csv"):
            size = 524288 if r["object"] == "coeff" else 262144
            self.assertEqual(int(r["logical_read_B"]), size)

    def test_twiddle_layout_addresses(self):
        args = ["--N", "16", "--L", "2", "--C", "2", "--trace", "--V", "4",
                "--model", "configs/generic_cpu.json", "--prefetch-target", "twiddle",
                "--native", "--pairs", "2"]
        single = self.bench(*args, "--modmul", "montgomery")
        soa = self.bench(*args, "--layout", "soa")
        aos = self.bench(*args, "--layout", "aos")
        self.assertEqual(self.dense(single), self.dense(soa))
        self.assertEqual(self.dense(soa), self.dense(aos))
        for layout, out in (("single", single), ("soa", soa), ("aos", aos)):
            self.assertEqual(read(out / "metadata.json")["layout"], layout)
            self.assertEqual(rows(out / "comparison.csv")[0]["layout"], layout)
            trace = rows(out / "B1/events.csv")
            self.assertTrue(any(e["op"] == "PF" for e in trace))
            for e in trace:
                i, k = int(e["ntt"]), int(e["index"])
                if e["object"] == "coeff":
                    addr = (i * 16 + k) * 8
                elif layout == "single":
                    self.assertEqual(e["object"], "root")
                    addr = (64 + (i % 2) * 16 + k) * 8
                else:
                    s = int(e["object"] == "shoup")
                    offset = k + 16 * s if layout == "soa" else 2 * k + s
                    addr = (64 + (i % 2) * 32 + offset) * 8
                self.assertEqual(int(e["address_B"]), addr)
            first = rows(out / "A/events.csv")[:2]
            self.assertEqual(first[1]["model_source"], "L1" if layout == "aos" else "memory")

    def test_small_direct_polynomial(self):
        (self.root / "tiny.json").write_text('{"N":8,"L":2,"moduli":[17,97],"seed":1}')
        out = self.bench(
            "--workload",
            "tiny.json",
            "--logical",
            "--trace",
            "--prefetch-stages",
            "1",
            "2",
            "--prefetch-distance",
            "2",
            "--prefetch-target",
            "root",
            "--no-cross-stage",
            "--V",
            "1",
        )
        w = read(out / "workload.json")
        a = []
        state = 1
        for _ in range(8):
            state ^= (state << 13) % (2**64)
            state ^= state >> 7
            state ^= (state << 17) % (2**64)
            a.append(state % 17)
        a[:2] = [0, 16]
        expected = []
        for k in range(8):
            x = pow(w["roots"][0], 2 * k + 1, 17)
            expected.append(sum(v * x**j for j, v in enumerate(a)) % 17)
        self.assertEqual(self.dense(out), b"".join(v.to_bytes(8, "little") for v in expected))
        pf = [r for r in rows(out / "B1/events.csv") if r["op"] == "PF"]
        self.assertTrue(all(r["stage"] == r["target_stage"] and r["object"] == "root" for r in pf))
        self.assertEqual([int(r["index"]) for r in pf], list(range(2, 8)) * 2)

    def test_cross_stage_and_sweep(self):
        out = self.bench(
            "--modmul", "shoup",
            "--N",
            "8",
            "--prefetch-stages",
            "0",
            "2",
            "--cross-stage",
            "--trace",
            "--prefetch-sweep",
            "0",
            "2",
            "8",
            "--model",
            "configs/generic_cpu.json",
        )
        for d in (0, 2, 8):
            dest = out / f"d{d}"

            def events(v):
                return rows(dest / v / "events.csv")

            def demand(v):
                return [
                    [r[k] for k in ("step", "op", "object", "address_B")]
                    for r in events(v)
                    if r["op"] != "PF"
                ]

            self.assertEqual(demand("A"), demand("B1"))
            self.assertEqual(events("A"), events("B0"))
            hints = [r for r in events("B1") if r["op"] == "PF"]
            expected = []
            if d:
                for i, (lo, hi) in enumerate(
                    [(0, 1), (2, 3), (4, 5), (6, 7), (0, 2), (4, 6), (0, 4)]
                ):
                    for index in (lo, hi):
                        expected.append((max(0, i - d), i, "coeff", index))
                    if lo == 0:
                        for obj in ("root", "shoup"):
                            expected.append((max(0, i - d), i, obj, hi))
            self.assertEqual(
                [
                    (int(r["step"]), int(r["target_step"]), r["object"], int(r["index"]))
                    for r in hints
                ],
                expected,
            )
            if d:
                self.assertTrue(any(r["stage"] != r["target_stage"] for r in hints))
                completed = [0, 1, 2, 3, 4, 6, 8]
                for r in hints:
                    self.assertEqual(
                        int(r["lead_butterflies"]),
                        completed[int(r["target_step"])] - completed[int(r["step"])],
                    )

    def test_dit_step_stream(self):
        out = self.bench("--N", "8", "--V", "2", "--logical", "--trace", "--prefetch-distance", "2")
        trace = rows(out / "B1/events.csv")
        loads = [r for r in trace if r["op"] == "LD" and r["object"] == "root"]
        self.assertEqual([int(r["index"]) for r in loads], [1, 1, 1, 1, 2, 3, 2, 3, 4, 5, 6, 7])
        self.assertEqual([int(r["step"]) for r in loads], [0, 1, 2, 3, 4, 4, 5, 5, 6, 6, 6, 6])
        self.assertEqual(
            [int(r["index"]) for r in trace if r["op"] == "PF" and r["object"] == "root"],
            [1, 2, 4, 6],
        )
        pairs = [int(r["index"]) for r in trace if r["op"] == "LD" and r["object"] == "coeff"]
        self.assertEqual(
            list(zip(pairs[1::2], pairs[::2])),
            [
                (0, 1),
                (2, 3),
                (4, 5),
                (6, 7),
                (0, 2),
                (1, 3),
                (4, 6),
                (5, 7),
                (0, 4),
                (1, 5),
                (2, 6),
                (3, 7),
            ],
        )
        self.assertEqual(read(out / "logical.json")["B1"]["data_loads"], 24)

    def test_cache_lifetime_and_batch(self):
        args = (
            "--modmul", "shoup",
            "--N",
            "4096",
            "--L",
            "3",
            "--C",
            "2",
            "--B",
            "2",
            "--model",
            "configs/generic_cpu.json",
        )
        for scope, expected in (("workload", 589824), ("ntt", 1179648)):
            out = self.bench(*args, "--cache-scope", scope)
            self.assertEqual(read(out / "model.json")["A"]["model_memory_read_B"], expected)
            records = rows(out / "B1/ntts.csv")
            self.assertEqual(len(records), 12)
            self.assertEqual([int(r["limb"]) for r in records], [0, 1, 2] * 4)

    def test_cache_accounting(self):
        (self.root / "cache.json").write_text(
            json.dumps(
                dict(
                    levels=[
                        dict(capacity=128, line_size=64, ways=1, prefetch="next_line"),
                        dict(capacity=256, line_size=32, ways=2),
                    ]
                )
            )
        )
        out = self.bench(
            "--N", "64", "--model", "cache.json", "--prefetch-interval", "3", "--trace", "20"
        )
        t = read(out / "model.json")["B1"]
        self.assertEqual(len(rows(out / "B1/events.csv")), 20)
        self.assertGreater(t["model_memory_write_B"], 0)
        # Steps 0,3,...,60 each prefetch two operands. Among these,
        # steps 0,48,60 also start a stage and request a Montgomery root.
        self.assertEqual(t["prefetch_issued"], 21 * 2 + 3)
        for level in ("L1", "L2"):
            for kind in ("sw", "next"):
                key = f"model_{level}_{kind}_"
                self.assertGreater(t[key + "requests"], 0)
                self.assertEqual(
                    t[key + "requests"],
                    sum(
                        t[key + k]
                        for k in ("useful", "redundant", "unused_evicted", "unused_resident")
                    ),
                )

    def test_timing(self):
        out = self.bench(
            "--N",
            "256",
            "--native",
            "--stage-profile",
            "--modes",
            "warm",
            "sweep",
            "first",
            "--pairs",
            "2",
            "--sweep-mib",
            "1",
        )
        for mode in ("warm", "sweep", "first"):
            self.assertEqual(len(rows(out / f"{mode}-time-samples.csv")), 8)
            self.assertEqual(len(rows(out / f"{mode}-stage-samples.csv")), 64)
            self.assertEqual(
                set(read(out / f"{mode}-timing.json")["comparisons"]),
                {"A_vs_AA", "A_vs_B0", "A_vs_B1", "B0_vs_B1"},
            )

    def test_invalid_settings(self):
        for options in (
            ["--layout", "aos", "--modmul", "montgomery"],
            ["--layout", "single", "--modmul", "shoup"],
            ["--prefetch-target", "shoup"],
            ["--N", "7"],
            ["--V", "3"],
            ["--prefetch-stages", "16"],
            ["--prefetch-interval", "0"],
            ["--prefetch-distance", "-1"],
            ["--L", "0"],
            ["--prefetch-sweep", "8", "8"],
        ):
            run = subprocess.run(
                [sys.executable, "run.py", "prefetch_v1", *options],
                capture_output=True,
                cwd=self.root,
                text=True,
            )
            self.assertNotEqual(run.returncode, 0)
            self.assertIn("NTT benchmark:", run.stderr)
