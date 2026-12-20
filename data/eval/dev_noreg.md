# DeepPCB 离线评测结果（split=dev，正式结果）

- 配置哈希：`534458c3d0f85f1c`
- 划分来源：`official`
- 创建时间：`2026-12-19T10:51:03+08:00`
- 环境：Python `3.11.16`，OpenCV `4.14.0`，NumPy `2.4.6`，平台 `Windows-10-10.0.26300-SP0`
- 数据根目录（运行时）：`C:\Users\35121\AppData\Local\Temp\pcb-assembly-c31fbfa4bc9745bebcd55442601d1c45\DeepPCB`
- 命令：`python.exe evaluate.py --split dev --no-register --shift-set --out data/eval/dev_noreg.json`

## 主结果

| τ | 图像数 | Recall | Precision | F1 | 误报每图 | 方向归因准确率 | 中位耗时(ms) | p95(ms) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| 0.5 | 1000 | 0.0455 | 0.0042 | 0.0078 | 73.3890 | 0.6486 | 8.8 | 14.9 |
| 0.33 | 1000 | 0.2025 | 0.0189 | 0.0346 | 72.3100 | 0.7249 | 8.8 | 14.9 |

> 方向归因准确率的计算口径：匹配候选中 `candidate.polarity == POLARITY_GROUP[gt.type_name]` 的比例；`mixed`/`unknown` 不计为正确。

## 分类型召回

### τ=0.5

| 类型 | GT | TP | Recall |
| --- | --- | --- | --- |
| open | 1283 | 89 | 0.0694 |
| short | 1028 | 87 | 0.0846 |
| mousebite | 1379 | 45 | 0.0326 |
| spur | 1142 | 31 | 0.0271 |
| copper | 1010 | 21 | 0.0208 |
| pin_hole | 1031 | 40 | 0.0388 |

### τ=0.33

| 类型 | GT | TP | Recall |
| --- | --- | --- | --- |
| open | 1283 | 305 | 0.2377 |
| short | 1028 | 275 | 0.2675 |
| mousebite | 1379 | 252 | 0.1827 |
| spur | 1142 | 146 | 0.1278 |
| copper | 1010 | 225 | 0.2228 |
| pin_hole | 1031 | 189 | 0.1833 |

## 状态统计与配准失败原因

主 τ=0.5：`ok` 996，`no_candidate` 0，`registration_failed` 4。

| reason_code | 图像数 |
| --- | --- |
| TOO_MANY_CANDIDATES | 4 |

## 合成偏移集

- 图像数：100；偏移规则：`(2,-1)/(3,2)`。
| τ | Recall | 误报每图 | 状态统计 | 中位耗时(ms) | p95(ms) |
| --- | --- | --- | --- | --- | --- |
| 0.5 | 0.0157 | 30.2900 | {"ok": 100, "no_candidate": 0, "registration_failed": 0} | 7.6 | 11.4 |
| 0.33 | 0.0856 | 29.8000 | {"ok": 100, "no_candidate": 0, "registration_failed": 0} | 7.6 | 11.4 |

---

本结果由 evaluate.py 自动生成，未做人工修改。
