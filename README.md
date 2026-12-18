# NTT Memory Benchmark

## 快速运行

需要 Python 3.9+、Make 和支持 C++17 的 GCC 或 Clang。无需安装第三方 Python 包。

```sh
git clone https://github.com/corearc/ntt-memory-bench.git
cd ntt-memory-bench
python3 run.py
```

脚本会自动编译、校验结果，并用通用 CPU 缓存模型运行一次 65,536 点 DIT NTT。默认使用 Montgomery 模乘和单张旋转因子表，输入输出保持普通整数表示。

## 其他常用命令

```sh
# 测量本机 CPU 执行时间
python3 run.py --native

# 模拟 HBM + 512 MiB VRF，关闭预取，记录前 1,000 个事件
python3 run.py --hardware hbm_vrf_512mb --trace 1000

# 在同一硬件配置上分别模拟串行和流水线周期，默认关闭预取
python3 run.py --cycles serial --trace 1000
python3 run.py --cycles pipeline --trace 1000

# 在同一模型上复现 Shoup 分表（SoA）和交错（AoS）实验
python3 run.py --modmul shoup --layout soa --hardware hbm_vrf_512mb --trace 1000
python3 run.py --modmul shoup --layout aos --hardware hbm_vrf_512mb --trace 1000

# 用同一布局比较关闭预取与预取旋转因子，目标也可选 operand_pair 或 all
python3 run.py --schedule prefetch --prefetch-target twiddle --prefetch-distance 4

# 在同一模型上比较全局预取与基线，记录前 1,000 个事件
python3 run.py --hardware hbm_vrf_512mb --schedule global_prefetch --trace 1000
```

每次运行后，打开终端输出的 `results/...` 目录，先看 `report.md`。更多选项见 `python3 run.py --help`。

周期模拟默认读取 [硬件配置](configs/hardware/hbm_vrf_512mb.json) 的 `timing`。按层查看 `stage_cycles.csv`，按事件查看 `memory_timeline.csv`。省略 `--trace` 的数值可记录全部事件。[周期指标说明](src/timing/README.md)
