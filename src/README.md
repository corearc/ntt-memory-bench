# HBM + VRF 执行路径

从仓库根目录运行 `python3 run.py --N 128 --trace`。同一个 DIT 算法和驻留策略用于 `off`、`serial` 和 `pipeline` 三种模式。

1. [main.cpp](main.cpp) 读取参数。[rns.hpp](rns.hpp) 按 batch、component、limb 遍历，每次通过原始 [Workload::run_one](../workload/workload.hpp) 执行单个 NTT。[reference.hpp](reference.hpp) 用独立 DIF 校验每个输出系数。
2. [ntt_kernel.hpp](../workload/ntt_kernel.hpp) 的 StepStream 按层遍历 block。[baseline.hpp](schedule/baseline.hpp) 安排每个向量块的读、蝶形计算与写回。[residency.hpp](schedule/residency.hpp) 决定何时从 HBM 加载和释放向量。
3. [vrf.hpp](memory/vrf.hpp) 产生完整的访存事件。[周期模型](timing/README.md) 在截断 CSV 明细之前消费这些事件。独立 Harness 的宿主计时不参与周期模拟。
4. [metrics.py](../visualization/metrics.py) 核对访存与周期统计，生成汇总并调用报告程序。为便于与旧版逐项比较，CSV 和 JSON 保留旧双表及预取字段，其值固定为零。

独立版保留原始 Harness 的全局预取调度和计数器。研究版只执行无预取的 HBM + VRF 基线。非 x86 主机使用构建目录中的时钟适配文件，原始 Harness 源码保持不变。
