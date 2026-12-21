# DeepPCB 离线评测结果（split=test，正式结果）

- 配置哈希：`968cbac97d0c4fa4`
- 划分来源：`official`
- 创建时间：`2026-12-20T15:37:49+08:00`
- 环境：Python `3.11.16`，OpenCV `4.14.0`，NumPy `2.4.6`，平台 `Windows-10-10.0.26300-SP0`
- 数据根目录（运行时）：`C:\Users\35121\AppData\Local\Temp\pcb-assembly-c31fbfa4bc9745bebcd55442601d1c45\DeepPCB`
- 命令：`python.exe evaluate.py --split test --gate-negatives --out data/eval/test_topology.json`

## 主结果

| τ | 图像数 | Recall | Precision | F1 | 误报每图 | 方向归因准确率 | 中位耗时(ms) | p95(ms) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| 0.5 | 500 | 0.9334 | 0.9269 | 0.9302 | 0.4620 | 1.0000 | 180.1 | 464.4 |
| 0.33 | 500 | 0.9395 | 0.9330 | 0.9362 | 0.4240 | 1.0000 | 180.1 | 464.4 |

> 方向归因准确率的计算口径：匹配候选中 `candidate.polarity == POLARITY_GROUP[gt.type_name]` 的比例；`mixed`/`unknown` 不计为正确。

按证据核心外接框的中心落入标注、一对一匹配，覆盖 2950/3140 个标注。此指标独立于复核框尺寸。

## 分类型召回

### τ=0.5

| 类型 | GT | TP | Recall |
| --- | --- | --- | --- |
| open | 659 | 590 | 0.8953 |
| short | 478 | 432 | 0.9038 |
| mousebite | 586 | 540 | 0.9215 |
| spur | 483 | 462 | 0.9565 |
| copper | 464 | 451 | 0.9720 |
| pin_hole | 470 | 456 | 0.9702 |

### τ=0.33

| 类型 | GT | TP | Recall |
| --- | --- | --- | --- |
| open | 659 | 592 | 0.8983 |
| short | 478 | 435 | 0.9100 |
| mousebite | 586 | 547 | 0.9334 |
| spur | 483 | 464 | 0.9607 |
| copper | 464 | 453 | 0.9763 |
| pin_hole | 470 | 459 | 0.9766 |

## 状态统计与配准失败原因

主 τ=0.5：`ok` 491，`no_candidate` 0，`registration_failed` 9。

| reason_code | 图像数 |
| --- | --- |
| LOW_SCORE | 5 |
| LOW_SHIFT_OVERFLOW | 4 |

## 门控集（负样本）

- 错配 100 对，漏放 0；80px 偏移 30 对，漏放 0；门控正确率 1.0000。

---

本结果由 evaluate.py 自动生成，未做人工修改。
