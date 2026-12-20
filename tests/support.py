"""Check transport, lifetime and numerical invariants independently of the scheduler."""

import csv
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


class Benchmark(unittest.TestCase):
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
        for name in ("Makefile", "run.py", "settings.py", "README.md"):
            shutil.copy(ROOT / name, cls.root / name)

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def run_bench(self, *args, error=None):
        r = subprocess.run([sys.executable, "run.py", *args], cwd=self.root,
                           capture_output=True, text=True)
        if error:
            self.assertNotEqual(r.returncode, 0)
            self.assertIn(error, r.stderr)
            return
        self.assertEqual(r.returncode, 0, r.stderr)
        out = sorted((self.root / "results").iterdir())[-1]
        self.assertTrue((out / "COMPLETE").is_file())
        return out

    def named(self, hardware, *args):
        return self.run_bench("--hardware", hardware, *args)
