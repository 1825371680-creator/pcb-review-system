# DeepPCB 离线评测结果（split=test，正式结果）

- 配置哈希：`50ef4f4ddab39bf6`
- 划分来源：`official`
- 创建时间：`2026-12-19T10:34:31+08:00`
- 环境：Python `3.11.16`，OpenCV `4.14.0`，NumPy `2.4.6`，平台 `Windows-10-10.0.26300-SP0`
- 数据根目录（运行时）：`C:\Users\35121\AppData\Local\Temp\pcb-assembly-c31fbfa4bc9745bebcd55442601d1c45\DeepPCB`
- 命令：`python.exe evaluate.py --split test --out data/eval/test_full.json`

## 主结果

| τ | 图像数 | Recall | Precision | F1 | 误报每图 | 方向归因准确率 | 中位耗时(ms) | p95(ms) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| 0.5 | 500 | 0.0334 | 0.0029 | 0.0054 | 72.0120 | 0.7905 | 80.7 | 95.2 |
| 0.33 | 500 | 0.1662 | 0.0145 | 0.0266 | 71.1780 | 0.7510 | 80.7 | 95.2 |

> 方向归因准确率的计算口径：匹配候选中 `candidate.polarity == POLARITY_GROUP[gt.type_name]` 的比例；`mixed`/`unknown` 不计为正确。

## 分类型召回

### τ=0.5

| 类型 | GT | TP | Recall |
| --- | --- | --- | --- |
| open | 659 | 41 | 0.0622 |
| short | 478 | 29 | 0.0607 |
| mousebite | 586 | 12 | 0.0205 |
| spur | 483 | 10 | 0.0207 |
| copper | 464 | 7 | 0.0151 |
| pin_hole | 470 | 6 | 0.0128 |

### τ=0.33

| 类型 | GT | TP | Recall |
| --- | --- | --- | --- |
| open | 659 | 134 | 0.2033 |
| short | 478 | 85 | 0.1778 |
| mousebite | 586 | 90 | 0.1536 |
| spur | 483 | 61 | 0.1263 |
| copper | 464 | 100 | 0.2155 |
| pin_hole | 470 | 52 | 0.1106 |

## 状态统计与配准失败原因

主 τ=0.5：`ok` 491，`no_candidate` 0，`registration_failed` 9。

| reason_code | 图像数 |
| --- | --- |
| LOW_SCORE | 5 |
| LOW_SHIFT_OVERFLOW | 4 |

---

本结果由 evaluate.py 自动生成，未做人工修改。
