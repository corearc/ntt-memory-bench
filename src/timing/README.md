# HBM + VRF 模拟周期

```sh
python3 run.py --cycles serial --N 2 --trace
python3 run.py --cycles pipeline --N 128 --trace
python3 run.py --cycles pipeline --trace 0
```

仅支持 Montgomery DIT 的 baseline。默认参数在 [hbm_vrf_512mb.json](../../configs/hardware/hbm_vrf_512mb.json) 的 `timing` 中。复制配置后用 `--hardware 路径.json` 切换。默认运行 `pipeline`。使用 `--cycles off` 仅回放访存。

## 周期从哪里来

[VRF::event](../memory/vrf.hpp) 在截断明细前把原始事件交给 [CycleModel](cycle_model.hpp)。数值计算仍然由原始 Harness 驱动，并逐项对比 DIF 参考输出。计时器独立于本机时钟。结果是给定假设下的模拟值，不包括构表、输入置换、正确性检查和文件写入。

- 所有区间为左闭右开。第 0 周期发出、延迟 200 的请求可以在第 200 周期被消费。一个 NTT 从第一个请求开始，最后一个 Store 完成时结束。多个 NTT 按原顺序串行，时间戳跨层、跨 NTT 连续。
- 每层按当前 StepStream 执行。大 block 按向量分块，每块拆成最多 `lanes` 个蝶形一组，小 block 不合并。一个寄存器保存 64 个元素，并不意味着每周期能执行 64 个蝶形。
- `serial` 逐次等待 HBM 传输、每组的三次读、一次计算、两次写。一次计算使用配置的蝶形延迟，组内仍允许多 lane，模加与模减并行。
- `pipeline` 按序发射。当前块需要的 HBM Load 可以同时在途。三个输入全部就绪后发起 VRF 读，上一组最后一个读端口请求发出后的下一周期允许派发下一组。读、计算和写之间假设有足够的队列容量。
- 计算依赖该组的全部读取，写回依赖该组计算。每个寄存器按分配编号跟踪，系数依赖按元素跟踪。同一向量中不同元素可以并行，整向量 Store 必须等待所有写入。Store 发出时独立写缓冲区接管数据，流水线模式允许复用 VR。下一块的 HBM 请求不能越过当前块的 Store 发射。层末等待所有 Store 完成，避免跨层读旧数据。小层共享的 Root 向量可以继续驻留。
- 无预取、Cache、Bank 冲突或 DRAM 行调度。假设 HBM 搬运与计算端口独立。分配和释放不额外计费。保留原模型的静态临时寄存器及共享模数常量。

## 资源参数

| 资源 | 默认假设 | 计时规则 |
|---|---|---|
| HBM | 读写各 200 周期，共享 128 B/cycle，最多 64 个在途请求 | 每次传输占用请求总线 ceil(向量字节数 / 带宽) 周期。总线占用从发射开始，包含在延迟中。达到并发上限后等最早完成的请求 |
| VRF | 3 读 2 写，每端口每拍 64 B，读延迟 2、写延迟 1 | 同组各操作数按顺序分配最早可用端口。超出端口宽度的操作数分拍，同一操作数每周期最多一拍。端口按各自的 II 再次可用 |
| Compute | 8 lanes，模乘 6、模加 2、模减 2，II 为 1 | 每组延迟为模乘加上模加和模减的最大值。II 控制相邻组最短发射间隔 |
| Clock | 1000 MHz | 只用于换算时间，模拟纳秒数等于总周期乘以 1000 再除以 MHz |

## 输出和计数口径

- `summary.json` 的 `cycles` 和 `cycle_summary.csv` 汇总所有 NTT。`stage_cycles.csv` 按 NTT 和层号列出起止周期。无预取时 Prologue 为 0。每个 NTT 的最后一个 Store 发出后到完成的时间计为 Epilogue，其余为 Mainloop。各层的 `drain_cycles` 已包含在该层总周期中。
- `memory_timeline.csv` 与 `events.csv` 按 event 编号对应。每行从该操作首次发出到最后一组完成。LOAD 的 `first_use_cycle` 是第一次实际 VRF 读取时间。完整向量还没全部算完时，前几组可以已经开始写回。
- `group_timeline.csv` 按 `compute_event` 关联每次计算，展示每组的读、计算、写起止点。`j` 是组在 block 内的偏移。`--trace K` 只输出前 K 个逻辑事件和这些事件中的计算组，0 关闭两份时间线。周期汇总始终覆盖全程。
- `memory_stall_cycles` 是派发时等待输入就绪的周期。`store_wait_cycles` 包含等待此前计算和写入、等总线和请求槽位以发出 Store 的时间。串行模式还包含非末次 Store 的完成等待。`read_port_stall_cycles` 是流水线每组发起全部读比理想单拍多出的周期。
- `compute_queue_cycles` 和 `write_queue_cycles` 是逐组累计的计算等待和额外写回时间，包含端口竞争或分拍。多个组可同时等待，不能直接加到总周期上。
- `compute_busy_cycles` 统计至少有一组计算在执行的周期，`vrf_busy_cycles` 统计至少一个读写端口发出请求的周期，`hbm_busy_cycles` 统计总线服务周期，`hbm_inflight_cycles` 统计至少一个请求尚未完成的周期。各资源单独取区间并集，占用率用并集长度除以总周期。`lane_utilization` 是有效蝶形数除以发射组数与 lanes 的乘积。
- `overlap_cycles`、`inflight_overlap_cycles`、`vrf_compute_overlap_cycles` 分别统计计算与 HBM 总线、HBM 请求在途、VRF 端口的交集。当前按序、无预取调度可能出现总线和计算重叠为零，但多个请求同时在途。

## 手算校验

N=2 时 X 和 Y 在同一个 VR。串行需要 3 × 200 + 3 × 2 + 8 + 2 × 1 = 616 周期。流水线的两个 Load 在 0 和 4 发出，204 开始读，206 开始算，215 发出 Store，415 完成。

N=128 时第 6 层仅有一个完整向量块。以该层起点为 0，三个 Load 在 0、4、8 发出。八组依次于 208 到 215 开始读，最后一组在 226 写完 VRF。两次 Store 在 226 和 230 发射，该层共 430 周期。
