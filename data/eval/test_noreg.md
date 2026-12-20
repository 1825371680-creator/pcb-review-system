# DeepPCB 离线评测结果（split=test，正式结果）

- 配置哈希：`534458c3d0f85f1c`
- 划分来源：`official`
- 创建时间：`2026-12-19T10:34:53+08:00`
- 环境：Python `3.11.16`，OpenCV `4.14.0`，NumPy `2.4.6`，平台 `Windows-10-10.0.26300-SP0`
- 数据根目录（运行时）：`C:\Users\35121\AppData\Local\Temp\pcb-assembly-c31fbfa4bc9745bebcd55442601d1c45\DeepPCB`
- 命令：`python.exe evaluate.py --split test --no-register --out data/eval/test_noreg.json`

## 主结果

| τ | 图像数 | Recall | Precision | F1 | 误报每图 | 方向归因准确率 | 中位耗时(ms) | p95(ms) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| 0.5 | 500 | 0.0363 | 0.0028 | 0.0052 | 80.8120 | 0.7193 | 8.6 | 12.9 |
| 0.33 | 500 | 0.1885 | 0.0146 | 0.0271 | 79.8560 | 0.6909 | 8.6 | 12.9 |

> 方向归因准确率的计算口径：匹配候选中 `candidate.polarity == POLARITY_GROUP[gt.type_name]` 的比例；`mixed`/`unknown` 不计为正确。

## 分类型召回

### τ=0.5

| 类型 | GT | TP | Recall |
| --- | --- | --- | --- |
| open | 659 | 42 | 0.0637 |
| short | 478 | 30 | 0.0628 |
| mousebite | 586 | 12 | 0.0205 |
| spur | 483 | 12 | 0.0248 |
| copper | 464 | 8 | 0.0172 |
| pin_hole | 470 | 10 | 0.0213 |

### τ=0.33

| 类型 | GT | TP | Recall |
| --- | --- | --- | --- |
| open | 659 | 152 | 0.2307 |
| short | 478 | 98 | 0.2050 |
| mousebite | 586 | 109 | 0.1860 |
| spur | 483 | 67 | 0.1387 |
| copper | 464 | 108 | 0.2328 |
| pin_hole | 470 | 58 | 0.1234 |

## 状态统计与配准失败原因

主 τ=0.5：`ok` 500，`no_candidate` 0，`registration_failed` 0。

---

本结果由 evaluate.py 自动生成，未做人工修改。
