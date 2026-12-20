import hashlib
import json
import subprocess

import settings
from support import Benchmark, read, rows


class NttTests(Benchmark):
    def test_original_harness(self):
        harness = self.root / "workload/workload.hpp"
        self.assertEqual(
            hashlib.sha256(harness.read_bytes()).hexdigest(),
            "87214be871f3fbff08932572ab82542ec80b8f2e1fd9ba980d711dd90bf3a48c",
        )

    def dense(self, out):
        w = read(out / "workload.json")
        g = read(out / "model-config.json")
        exe = self.root / "build/harness" / f"ntt-{w['N'].bit_length() - 1}"
        return subprocess.check_output([exe, "dense"], cwd=self.root,
                                       input=settings.parameters(w, g, "off", 0).encode())

    def test_default_output(self):
        out = self.run_bench("--trace", "0")
        self.assertEqual(read(out / "summary.json")["cycles"]["mode"], "pipeline")
        self.assertEqual(hashlib.sha256(self.dense(out)).hexdigest(),
                         "36e6fae89e6bf0dd0b4ca238ed4098378d75a34cb7fd2e2a40e52f31f804bcb7")

    def test_small_direct_polynomial(self):
        (self.root / "tiny.json").write_text('{"N":8,"L":2,"moduli":[17,97],"seed":1}')
        out = self.run_bench("--workload", "tiny.json", "--trace")
        w = read(out / "workload.json")
        expected = bytearray()
        for q, psi in zip(w["moduli"], w["roots"]):
            a = []
            state = 1
            for _ in range(8):
                state ^= (state << 13) % (2**64)
                state ^= state >> 7
                state ^= (state << 17) % (2**64)
                a.append(state % q)
            a[:2] = [0, q - 1]
            for k in range(8):
                x = pow(psi, 2 * k + 1, q)
                value = sum(v * x**j for j, v in enumerate(a)) % q
                expected.extend(value.to_bytes(8, "little"))
        self.assertEqual(self.dense(out), expected)

    def test_dit_step_stream(self):
        g = read(self.root / "configs/hardware/hbm_vrf_64kb.json")
        g["vrf"]["vector_length"] = 1
        g["hbm"] = {k: 8 for k in g["hbm"]}
        (self.root / "scalar.json").write_text(json.dumps(g))
        out = self.named("scalar.json", "--N", "8", "--trace")
        reads = [e for e in rows(out / "events.csv") if e["op"] == "VRF_READ"]
        roots = [r for r in reads if r["object"] == "root"]
        self.assertEqual([int(r["index"]) for r in roots], [1, 1, 1, 1, 2, 3, 2, 3, 4, 5, 6, 7])
        self.assertEqual([int(r["step"]) for r in roots], [0, 1, 2, 3, 4, 4, 5, 5, 6, 6, 6, 6])
        c = [int(e["index"]) for e in reads if e["object"] == "coeff"]
        self.assertEqual(list(zip(c[::2], c[1::2])), [
            (0, 1), (2, 3), (4, 5), (6, 7),
            (0, 2), (1, 3), (4, 6), (5, 7),
            (0, 4), (1, 5), (2, 6), (3, 7),
        ])

    def test_invalid_workload(self):
        self.run_bench("--N", "7", error="power of two")
        self.run_bench("--L", "0", error="integer")
        self.run_bench("--trace", "-1", error="integer")
        for spec, error in [({"N": 8, "moduli": [33]}, "distinct primes"),
                            ({"N": 8, "moduli": [17], "roots": [1]}, "primitive"),
                            ({"layout": "aos"}, "Montgomery")]:
            (self.root / "invalid.json").write_text(json.dumps(spec))
            self.run_bench("--workload", "invalid.json", error=error)
