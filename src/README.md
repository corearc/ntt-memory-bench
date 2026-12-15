# 研究版入口

在仓库根目录运行。独立版的编译和计时命令见 [workload/README.md](../workload/README.md)。

```sh
python3 run.py --schedule baseline --hardware generic_cpu
python3 run.py --schedule global_prefetch --hardware hbm_vrf_512mb --trace 1000
python3 run.py --workload rns_ntt_n1024_l4 --schedule global_prefetch --native --stage-profile
make test
```

- `experiment.cpp` 选择验证、计时或访存回放。`rns.hpp` 按 batch、component、limb 遍历，每个变换调用一次原始 `Workload::run_one`。`reference.hpp` 中的 DIF 只做数值校验。
- [ntt_kernel.hpp](../workload/ntt_kernel.hpp) 定义 StepStream、全局预取、蝶形计算和计数器。`schedule/` 提供基线访问、可选的分层预取和 VRF 驻留策略。
- `memory/` 负责 CPU 直接访存、缓存模拟、HBM 搬运和 VRF 管理。`statistics/` 记录事件。调度记录按 block 和向量组计数，CPU 回放按标量记录，HBM 按向量传输。调度层号从 1 开始，访存层号从 0 开始。

独立版保留 x86 的 `rdtsc`。研究版在非 x86 平台构建时，仅在 `build/` 中替换不兼容的时钟函数，原始 Harness 文件保持不变。研究版 `--native` 按整批计时，`--stage-profile` 在层边界计时，两者都报告纳秒。回放事件按程序顺序编号，不提供硬件完成周期。
