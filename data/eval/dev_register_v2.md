# DeepPCB 离线评测结果（split=dev，正式结果）

- 配置哈希：`37e154ddf662f07f`
- 划分来源：`official`
- 创建时间：`2026-12-20T17:03:02+08:00`
- 环境：Python `3.11.16`，OpenCV `4.14.0`，NumPy `2.4.6`，平台 `Windows-10-10.0.26300-SP0`
- 数据根目录（运行时）：`C:\Users\35121\AppData\Local\Temp\pcb-assembly-c31fbfa4bc9745bebcd55442601d1c45\DeepPCB`
- 命令：`python.exe evaluate.py --split dev --out data/eval/dev_register_v2.json --gate-negatives --shift-set --clean-set`

## 主结果

| τ | 图像数 | Recall | Precision | F1 | 误报每图 | 方向归因准确率 | 中位耗时(ms) | p95(ms) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| 0.5 | 1000 | 0.9277 | 0.9173 | 0.9225 | 0.5750 | 1.0000 | 70.8 | 92.7 |
| 0.33 | 1000 | 0.9463 | 0.9357 | 0.9410 | 0.4470 | 1.0000 | 70.8 | 92.7 |

> 方向归因准确率的计算口径：匹配候选中 `candidate.polarity == POLARITY_GROUP[gt.type_name]` 的比例；`mixed`/`unknown` 不计为正确。

按证据核心外接框的中心落入标注、一对一匹配，覆盖 6506/6873 个标注。此指标独立于复核框尺寸。

## 分类型召回

### τ=0.5

| 类型 | GT | TP | Recall |
| --- | --- | --- | --- |
| open | 1283 | 1192 | 0.9291 |
| short | 1028 | 996 | 0.9689 |
| mousebite | 1379 | 1180 | 0.8557 |
| spur | 1142 | 1073 | 0.9396 |
| copper | 1010 | 956 | 0.9465 |
| pin_hole | 1031 | 979 | 0.9496 |

### τ=0.33

| 类型 | GT | TP | Recall |
| --- | --- | --- | --- |
| open | 1283 | 1212 | 0.9447 |
| short | 1028 | 1001 | 0.9737 |
| mousebite | 1379 | 1204 | 0.8731 |
| spur | 1142 | 1097 | 0.9606 |
| copper | 1010 | 979 | 0.9693 |
| pin_hole | 1031 | 1011 | 0.9806 |

## 状态统计与配准失败原因

主 τ=0.5：`ok` 969，`no_candidate` 0，`registration_failed` 31。

| reason_code | 图像数 |
| --- | --- |
| LOW_SHIFT_OVERFLOW | 23 |
| LOW_SCORE | 8 |

## 门控集（负样本）

负例取自 dev 划分。

- 错配 100 对，漏放 0；80px 偏移 30 对，漏放 0；门控正确率 1.0000。

## 合成去缺陷对照

在 dev 划分的原图上，以模板对应区域替换标注框内部后重新检测。残余未标注差异、取景偏差和拼接边缘均可能产生候选。
共 1000 对，115 对产生了候选，共 514 个。每图 0.5140 个，按通过门控的图对计为 0.5192 个。
状态统计：{'no_candidate': 875, 'ok': 115, 'registration_failed': 10}。

## 合成偏移集

原图取自 dev 划分。

- 图像数：100；偏移规则：`(2,-1)/(3,2)`。
| τ | Recall | 误报每图 | 状态统计 | 中位耗时(ms) | p95(ms) |
| --- | --- | --- | --- | --- | --- |
| 0.5 | 0.9244 | 0.5500 | {"ok": 98, "no_candidate": 0, "registration_failed": 2} | 102.7 | 117.9 |
| 0.33 | 0.9444 | 0.4100 | {"ok": 98, "no_candidate": 0, "registration_failed": 2} | 102.7 | 117.9 |

---

本结果由 evaluate.py 自动生成，未做人工修改。
