# DeepPCB 离线评测结果（split=test，正式结果）

- 配置哈希：`37e154ddf662f07f`
- 划分来源：`official`
- 创建时间：`2026-12-20T17:04:50+08:00`
- 环境：Python `3.11.16`，OpenCV `4.14.0`，NumPy `2.4.6`，平台 `Windows-10-10.0.26300-SP0`
- 数据根目录（运行时）：`C:\Users\35121\AppData\Local\Temp\pcb-assembly-c31fbfa4bc9745bebcd55442601d1c45\DeepPCB`
- 命令：`python.exe evaluate.py --split test --gate-negatives --shift-set --clean-set --out data/eval/test_register_v2.json`

## 主结果

| τ | 图像数 | Recall | Precision | F1 | 误报每图 | 方向归因准确率 | 中位耗时(ms) | p95(ms) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| 0.5 | 500 | 0.9334 | 0.9325 | 0.9330 | 0.4240 | 1.0000 | 93.8 | 127.1 |
| 0.33 | 500 | 0.9395 | 0.9386 | 0.9390 | 0.3860 | 1.0000 | 93.8 | 127.1 |

> 方向归因准确率的计算口径：匹配候选中 `candidate.polarity == POLARITY_GROUP[gt.type_name]` 的比例；`mixed`/`unknown` 不计为正确。

按证据核心外接框的中心落入标注、一对一匹配，覆盖 2950/3140 个标注。此指标独立于复核框尺寸。

## 分类型召回

### τ=0.5

| 类型 | GT | TP | Recall |
| --- | --- | --- | --- |
| open | 659 | 590 | 0.8953 |
| short | 478 | 432 | 0.9038 |
| mousebite | 586 | 539 | 0.9198 |
| spur | 483 | 463 | 0.9586 |
| copper | 464 | 451 | 0.9720 |
| pin_hole | 470 | 456 | 0.9702 |

### τ=0.33

| 类型 | GT | TP | Recall |
| --- | --- | --- | --- |
| open | 659 | 592 | 0.8983 |
| short | 478 | 435 | 0.9100 |
| mousebite | 586 | 546 | 0.9317 |
| spur | 483 | 465 | 0.9627 |
| copper | 464 | 453 | 0.9763 |
| pin_hole | 470 | 459 | 0.9766 |

## 状态统计与配准失败原因

主 τ=0.5：`ok` 491，`no_candidate` 0，`registration_failed` 9。

| reason_code | 图像数 |
| --- | --- |
| LOW_SCORE | 5 |
| LOW_SHIFT_OVERFLOW | 4 |

## 门控集（负样本）

负例取自 test 划分。

- 错配 100 对，漏放 0；80px 偏移 30 对，漏放 0；门控正确率 1.0000。

## 合成去缺陷对照

在 test 划分的原图上，以模板对应区域替换标注框内部后重新检测。残余未标注差异、取景偏差和拼接边缘均可能产生候选。
共 500 对，47 对产生了候选，共 203 个。每图 0.4060 个，按通过门控的图对计为 0.4076 个。
状态统计：{'no_candidate': 451, 'ok': 47, 'registration_failed': 2}。

## 合成偏移集

原图取自 test 划分。

- 图像数：100；偏移规则：`(2,-1)/(3,2)`。
| τ | Recall | 误报每图 | 状态统计 | 中位耗时(ms) | p95(ms) |
| --- | --- | --- | --- | --- | --- |
| 0.5 | 0.9425 | 0.7400 | {"ok": 99, "no_candidate": 0, "registration_failed": 1} | 92.8 | 102.6 |
| 0.33 | 0.9472 | 0.7100 | {"ok": 99, "no_candidate": 0, "registration_failed": 1} | 92.8 | 102.6 |

---

本结果由 evaluate.py 自动生成，未做人工修改。
