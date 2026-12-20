# DeepPCB 离线评测结果（split=dev，正式结果）

- 配置哈希：`50ef4f4ddab39bf6`
- 划分来源：`official`
- 创建时间：`2026-12-19T10:50:29+08:00`
- 环境：Python `3.11.16`，OpenCV `4.14.0`，NumPy `2.4.6`，平台 `Windows-10-10.0.26300-SP0`
- 数据根目录（运行时）：`C:\Users\35121\AppData\Local\Temp\pcb-assembly-c31fbfa4bc9745bebcd55442601d1c45\DeepPCB`
- 命令：`python.exe evaluate.py --split dev --gate-negatives --shift-set --out data/eval/dev_full.json`

## 主结果

| τ | 图像数 | Recall | Precision | F1 | 误报每图 | 方向归因准确率 | 中位耗时(ms) | p95(ms) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| 0.5 | 1000 | 0.0349 | 0.0037 | 0.0067 | 64.8410 | 0.7167 | 120.4 | 145.4 |
| 0.33 | 1000 | 0.1761 | 0.0186 | 0.0336 | 63.8710 | 0.7545 | 120.4 | 145.4 |

> 方向归因准确率的计算口径：匹配候选中 `candidate.polarity == POLARITY_GROUP[gt.type_name]` 的比例；`mixed`/`unknown` 不计为正确。

## 分类型召回

### τ=0.5

| 类型 | GT | TP | Recall |
| --- | --- | --- | --- |
| open | 1283 | 68 | 0.0530 |
| short | 1028 | 68 | 0.0661 |
| mousebite | 1379 | 33 | 0.0239 |
| spur | 1142 | 27 | 0.0236 |
| copper | 1010 | 17 | 0.0168 |
| pin_hole | 1031 | 27 | 0.0262 |

### τ=0.33

| 类型 | GT | TP | Recall |
| --- | --- | --- | --- |
| open | 1283 | 263 | 0.2050 |
| short | 1028 | 220 | 0.2140 |
| mousebite | 1379 | 214 | 0.1552 |
| spur | 1142 | 139 | 0.1217 |
| copper | 1010 | 206 | 0.2040 |
| pin_hole | 1031 | 168 | 0.1629 |

## 状态统计与配准失败原因

主 τ=0.5：`ok` 964，`no_candidate` 0，`registration_failed` 36。

| reason_code | 图像数 |
| --- | --- |
| LOW_SHIFT_OVERFLOW | 28 |
| LOW_SCORE | 8 |

## 门控集（负样本）

- 错配 100 对，漏放 0；80px 偏移 30 对，漏放 0；门控正确率 1.0000。

## 合成偏移集

- 图像数：100；偏移规则：`(2,-1)/(3,2)`。
| τ | Recall | 误报每图 | 状态统计 | 中位耗时(ms) | p95(ms) |
| --- | --- | --- | --- | --- | --- |
| 0.5 | 0.0285 | 66.4600 | {"ok": 97, "no_candidate": 0, "registration_failed": 3} | 116.7 | 132.2 |
| 0.33 | 0.1755 | 65.4300 | {"ok": 97, "no_candidate": 0, "registration_failed": 3} | 116.7 | 132.2 |

---

本结果由 evaluate.py 自动生成，未做人工修改。
