# NTT Memory Benchmark

## 快速运行

需要 Python 3.9+、Make 和支持 C++17 的 GCC 或 Clang。无需安装第三方 Python 包。

```sh
git clone https://github.com/corearc/ntt-memory-bench.git
cd ntt-memory-bench
python3 run.py
```

脚本会自动编译、校验结果，并用通用 CPU 缓存模型运行一次 65,536 点 NTT。

## 其他常用命令

```sh
# 测量本机 CPU 执行时间
python3 run.py --native

# 模拟 HBM + 512 MiB VRF，关闭预取
python3 run.py --hardware hbm_vrf_512mb --trace 0

# 在同一模型上比较全局预取与基线，记录前 1,000 个事件
python3 run.py --hardware hbm_vrf_512mb --schedule global_prefetch --trace 1000
```

每次运行后，打开终端输出的 `results/...` 目录，先看 `report.md`。更多选项见 `python3 run.py --help`。
