# NTT Memory Benchmark

需要 Python 3.9+、Make 和支持 C++17 的 GCC 或 Clang。无需安装第三方 Python 包。

```sh
git clone https://github.com/corearc/ntt-memory-bench.git
cd ntt-memory-bench
python3 run.py
```

默认运行一次 65,536 点 Montgomery DIT NTT，使用 512 MiB VRF 和 HBM，关闭预取，模拟流水线周期。脚本自动编译并用独立 DIF 实现校验输出。

```sh
# 仅校验每个 limb 的四组输入
python3 run.py --check

# 对比同一工作负载的串行和流水线周期
python3 run.py --cycles serial --trace 0
python3 run.py --cycles pipeline --trace 1000

# 只统计访存，使用较小的 VRF
python3 run.py --cycles off --hardware hbm_vrf_64kb --trace 0

# 多 limb、分量和批次
python3 run.py --workload rns_ntt --N 1024 --L 4 --C 2 --B 2

# 运行回归测试
make test
```

在终端输出的结果目录中打开 `report.txt` 查看汇总和配置。有事件明细时可打开 `trace.html` 查看每个 Step。默认单次 NTT 记录全部事件，多次 NTT 只输出统计。使用 `--trace K` 记录前 K 个事件，`--trace` 记录全部，`--trace 0` 关闭事件明细。汇总始终覆盖完整执行。

[硬件参数](configs/hardware/hbm_vrf_512mb.json) 和 [工作负载](configs/workload/single_ntt.json) 可复制后分别用 `--hardware`、`--workload` 指定 JSON 路径。参见[周期示例](docs/hbm-vrf-cycle-baseline.md)和[独立 Harness 的运行方法](workload/README.md)。
