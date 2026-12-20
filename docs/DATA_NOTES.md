# DeepPCB 数据集实测笔记
> 本文件是项目内关于数据集的唯一事实来源。任何代码不得依赖本文件之外的“记忆”。

## 1. 来源与许可

- 下载来源：<https://github.com/tangsanli5201/DeepPCB>（`PCBData/` 目录）。
- 获取方式与日期：2026-12-18 用 git clone（浅克隆）获取，提交 `08e98c4db5922613fb97176eb3d6497d48260cb1`（2018-12-19 “update readme”）。未使用压缩包。
- 数据集不提交到本仓库；`data/samples/` 只保留少量演示样例并逐条注明来源。
- 许可：仓库根目录 `LICENSE` 为 MIT License（Copyright (c) 2018 tangsanli5201）；数据集 README 明确写有 “You can only use this dataset for research purpose.”。本项目仅按课程研究用途使用，不用于商业用途。
- 本次实测在 Windows 上通过 `scripts/inspect_dataset.py` 完成；所有数字均可在 `docs/DATA_NOTES.md` 第 3–8 节与对应控制台输出中追溯。

## 2. 原始说明摘录

以下为 README 原文摘录（英文原文，编号为摘录顺序；不是转述内容）：

1. “DeepPCB: a dataset contains 1,500 image pairs, each of which consists of a defect-free template image and an aligned tested image with annotations including positions of 6 most common types of PCB defects: open, short, mousebite, spur, pin hole and spurious copper.”
2. “All the images in this dataset are obtained from a linear scan CCD in resolution around 48 pixels per 1 millimetre.”
3. “The original size of the template and tested image is around 16k x 16k pixels. Then they are cropped into many sub-images with size of 640 x 640 and aligned through template matching techniques.”
4. “We separate 1,000 images as training set and the remains as test set.”
5. “Each annotated image owns an annotation file with the same filename, e.g. 00041000_test.jpg, 00041000_temp.jpg and 00041000.txt are the tested image, template image and the corresponding annotation file. Each defect on the tested image are annotated as the format: x1,y1,x2,y2,type, where (x1,y1) and (x2,y2) is the top left and the bottom right corner of the bounding box of the defect. type is an integer ID that follows the matches: 0-background (not used), 1-open, 2-short, 3-mousebite, 4-spur, 5-copper, 6-pin-hole.”
6. “This work is contributed by the paper On-line PCB Defect Detector On A New PCB Defect Dataset. You can only use this dataset for research purpose.”

补充（转述，不是 README 原文）：README 示例中的 `00041000.txt` 与 `00041000_temp.jpg` / `00041000_test.jpg` 同号；实测所有标注文件名为 `<编号>.txt`，但图像位于 `<group>/<id>/`、标注位于同级的 `<group>/<id>_not/` 目录。标注文件里的实际分隔符是空格，而不是 README 示例写法里的逗号。

<!-- AUTO:BEGIN -->
## 3. 目录布局（实测）

数据集根目录：`DeepPCB/`（由 `inspect_dataset.py` 读取，文档不记录本机绝对路径）。

```text
DeepPCB/
├── PCBData/
│   ├── group00041/
│   ├── group12000/
│   ├── group12100/
│   ├── group12300/
│   ├── group13000/
│   └── …（其余 8 项省略）
├── evaluation/
│   ├── gt.zip
│   ├── readme.txt
│   ├── rrc_evaluation_funcs.py
│   └── script.py
├── fig/
│   ├── result/
│   │   └── …（其余 3 项省略）
│   ├── tools/
│   ├── CountPCB.png
│   ├── template.jpg
│   └── test.jpg
├── tools/
│   ├── PCBAnnotationTool/
│   │   └── …（其余 12 项省略）
│   ├── examples/
│   └── README.md
├── LICENSE
└── …（其余 1 项省略）
```

- 整个根目录文件计数：`.jpg` 3017，`.jpeg` 0，`.png` 4，`.txt` 1504。
- `PCBData/` 内文件计数：`.jpg` 3001，`.jpeg` 0，`.png` 0，`.txt` 1502。
- 模板图 1501 张、待检图 1500 张、标注 1500 个；完整图对 **1500** 对。少量异常计数：只有模板 1、只有待检 0、仅有标注 0、图对缺标注 0。

## 4. 图像属性（实测）

- 模板图全量 1500 张的尺寸分布：640×640: 1500 张。
- 全量图像（3001 张）尺寸分布：640×640: 3001 张；解码失败 0 张。
- 全量通道数：`{'1': 2939, '3': 62}`（“1” 为 2D 灰度，“3” 为 3 通道）；dtype：`{'uint8': 3001}`。3 通道图中 **61 张三通道完全相同、1 张通道有差异**。
- 均匀抽样 50 对：模板/待检尺寸一致 50/50；抽样视图（2D 记 1 通道）通道数 `{'1': 98, '3': 2}`。
- 抽样模板尺寸：640×640: 50 张。

## 5. 标注格式（实测）

- 标注文件 1500 个，空文件 0 个；每文件行数 min/median/max/mean = 1/7.0/15/6.68。
- 分隔符判定（逐行计数）：`{'whitespace': 10013}`；列数分布：`{5: 10013}`。
- 每行列数应为 5；坐标与类别均为整数（非整数计数 0）。
- x1<x2 比例 10013/10013；y1<y2 比例 10013/10013；负坐标 0；越界 0；坏行/列数错误 0。
- 原始 type_id 集合：`[1, 2, 3, 4, 5, 6]`；类别名映射依据：仓库 `README.md` 原文 “0-background (not used), 1-open, 2-short, 3-mousebite, 4-spur, 5-copper, 6-pin-hole”；标注工具 `tools/PCBAnnotationTool/mainwindow.cpp` 按整数 `type_` 写入。
- 首 3 行原文：

```text
466 441 493 470 3
454 300 493 396 2
331 248 364 283 4
```

- 坐标语义：实测标注的 `x2`/`y2` 为**闭区间**右下角（标注工具把坐标截断到 `width-1`）；`pcbdata.GTBox` 已统一 `x2+1, y2+1` 转为半开区间。

## 6. 统计（实测）

- 列表内完整图对数量：1500。
- 类别直方图：`{'mousebite': 1965, 'short': 1506, 'spur': 1625, 'copper': 1474, 'pin_hole': 1501, 'open': 1942}`。
- 每图缺陷数：min=1，median=7.0，max=15，mean=6.68。
- 空标注文件数量：0。

## 7. 划分（实测）

- 官方列表存在：是；来源：`official`；`is_official=True`。
- `trainval.txt`：1000 行。前 3 行：

```text
group20085/20085/20085000.jpg group20085/20085_not/20085000.txt
group20085/20085/20085001.jpg group20085/20085_not/20085001.txt
group20085/20085/20085002.jpg group20085/20085_not/20085002.txt
```

- `test.txt`：500 行。前 3 行：

```text
group20085/20085/20085291.jpg group20085/20085_not/20085291.txt
group20085/20085/20085292.jpg group20085/20085_not/20085292.txt
group20085/20085/20085293.jpg group20085/20085_not/20085293.txt
```

- 划分计数：`{'dev': 1000, 'test': 500}`（官方列表存在且可解析时以列表为准）。

## 8. 极性映射验证（实测）

- 开发集 GT 框 6873 个，有效计算 6873 个，跳过 0 个。

| 类型 | 极性组 | 框数 | mean>+5 | mean<-5 | neutral | 铜亮假设下的预期符号 | 与铜亮假设一致率 |
|---|---|---:|---:|---:|---:|---|---:|
| open | missing | 1283 | 99.1% | 0.0% | 0.9% | negative | 0.0% |
| short | extra | 1028 | 0.2% | 98.7% | 1.1% | positive | 0.2% |
| mousebite | missing | 1379 | 90.7% | 2.0% | 7.3% | negative | 2.0% |
| spur | extra | 1142 | 1.2% | 94.7% | 4.0% | positive | 1.2% |
| copper | extra | 1010 | 0.1% | 99.7% | 0.2% | positive | 0.1% |
| pin_hole | missing | 1031 | 98.4% | 0.5% | 1.2% | negative | 0.5% |

- `copper_is_bright` 建议：`False`（missing 类框内 mean(test-template) 多数为正，extra 类多数为负）。
- 计数核对：missing 类负向 33 / 正向 3536；extra 类正向 17 / 负向 3104。
- 结论：按架构书 9.2 的极性组映射、但采用 `copper_is_bright=true` 时，实测符号方向整体相反；因此**极性组映射保持不变**，而 `copper_is_bright` 应为 `false`（DeepPCB 中铜呈暗色）。集成版的默认配置已采用该方向。
<!-- AUTO:END -->

## 9. 与架构书假设的差异

以下逐条为“架构书/任务书假设 → 实测 → 处理方式”：

1. **标注文件名与位置**：假设 `<id>_test.txt` 与图同目录 → 实测为 `<id>.txt`，位于同级 `<id>_not/` 目录（例如 `group00041/00041_not/00041000.txt`） → `pcbdata.deeppcb` 递归收集 `<id>.txt` 并按 base 名与图对关联，不写死 `_not`；README 示例同号也支持这一发现。
2. **标注分隔符**：README 示例写作逗号分隔 → 实测 1500 个文件、10013 行全部为空白分隔的 5 列 → 解析器兼容空白与逗号，`inspect_dataset.py` 实测结论记录为 whitespace。
3. **坐标端点语义**：任务书要求 GTBox 为半开区间，架构书未明确 DeepPCB 原标注是开还是闭 → 实测 `tools/PCBAnnotationTool/drawwidget.cpp` 把右/下坐标截断到 `width - 1` / `height - 1`，`mainwindow.cpp` 原样写出整数，故原标注 `x2,y2` 是**闭区间右下角像素** → 适配器统一 `x2 + 1, y2 + 1` 转半开区间；`inspect_dataset.py` 的越界检查按此语义，0 条越界。若按半开直接使用会系统性少 1 px。
4. **类别名称写法**：README 写 “pin hole” / “pin-hole”，内部枚举用 `pin_hole` → 类别编号 1–6 与 README 原文一致，映射为 `open/short/mousebite/spur/copper/pin_hole`；未改 `DEFECT_TYPES` 的编号顺序。
5. **图像通道数**：架构书称图像为单通道灰度 → 实测 3001 张图全部 640×640、uint8，但 2939 张为 2D 单通道，**62 张为 3 通道**；其中 61 张三通道内容完全相同，1 张（`44000020_test.jpg`）通道间有差异 → 解析器不假设 dtype 的 ndim；`pcbvision.load_image` 按契约用 `IMREAD_GRAYSCALE` 读取（把 3 通道转灰度）。这张通道有差异的测试图在灰度化后的影响未单独评估，见评测报告局限性。
6. **铜的明暗方向**：架构书 6.2 的初始值 `copper_is_bright = true` → 在开发集 6873 个实测 GT 框上，missing 类（open/mousebite/pin_hole）的 `mean(test - template)` 明显为正、extra 类（short/spur/copper）明显为负，即在 DeepPCB 中铜呈**暗色** → `copper_is_bright` 应为 `false`。`config/default.toml` 与 `pcbvision/config.py` 的默认值已按此修正；极性组映射本身（open/mousebite/pin_hole → missing，short/spur/copper → extra）不变。复测结果见第 8 节。
7. **图对数量与异常**：架构书按 1500 对使用 → 实测 `PCBData/` 有 1501 张模板、1500 张待检、1500 个标注；只有 1 个孤立模板 `90100034_temp.jpg` 没有对应待检/标注，完整可用图对仍为 **1500** → 适配器发出 `MISSING_TEST` 告警并跳过该孤立模板，不伪造图对。
8. **每图缺陷数**：README 称约 3–12 个 → 实测每图 1–15 个，中位数 7，均值 6.68，共 10013 个 GT 框；README 是近似描述 → 报告中以实测分布为准。
9. **官方划分列表的路径写法**：架构书只假设“存在官方列表” → 实测 `PCBData/trainval.txt`（1000 行）与 `PCBData/test.txt`（500 行）存在，每行两个路径；第一列待检图路径写成 `<base>.jpg`，实际磁盘文件是 `<base>_test.jpg`，第二列标注路径可正常找到 → 划分按文件名的 base id 关联（优先用标注路径的 stem），`is_official=True`，不使用回退划分。
10. **标注是否含坏行/越界**：实测 1500 个文件均非空，10013 行全部 5 列、整数、`x1<x2`、`y1<y2`、无负坐标、无越界，`type_id` 只在 1–6 内 → 解析器仍保留坏行/未知类型的告警计数（见 `inspect_dataset.py`），本次数据无这类问题。
11. **数据集根目录内容**：仓库根目录还有 `evaluation/`、`fig/`、`tools/`（含 4 个 PNG、4 个额外 JPG 等），因此根目录文件计数（3017 JPG/4 PNG/1504 TXT）不同于 `PCBData/` 内计数（3001 JPG/1502 TXT）；正式图对与统计只取 `PCBData/`。
12. **与官方评估脚本的差异**：DeepPCB 官方 README 说明 benchmark 使用 IoU 大于 0.33 的 F-score；本项目按架构书同时报告 τ=0.5（主口径）与 τ=0.33，并不复用官方 `evaluation/script.py`（避免引入其依赖与类别字符串格式差异）。

## 10. 演示样例来源清单

所有样例由 `scripts/build_demo_set.py` 从 **dev 集**（官方 trainval）生成，生成后逐个用 `pcbvision.detect_pair` 在磁盘文件上复核过预期状态；`data/samples/index.json` 保存了 `expected_status` / `expected_reason`。样例只保留在本仓库的 `data/samples/` 下，不使用 test 集；仅用于课程研究，不用于商业用途。

| sample_id | category | 来源 pair_id | 说明 |
|---|---|---|---|
| s01 | defect | 00041012 | 含 open（断路，缺铜） |
| s02 | defect | 00041008 | 含 short（短路，多余铜） |
| s03 | defect | 00041044 | 含 pin_hole（针孔，缺铜） |
| s04 | defect | 00041011 | 含 spur（毛刺，多余铜） |
| s05 | defect | 00041036 | 含 8 个 GT 缺陷，用于多候选演示 |
| s06 | defect | 00041008 | GT 同时含缺铜类与多余铜类 |
| s07 | zero | 00041000 | 模板图自比对，期望 `no_candidate` |
| s08 | regfail | 20085176 模板 + 13000169 待检 | 错配图对，期望 `registration_failed` |
| s09 | regfail | 00041000 | 待检图水平平移 80 px，期望 `registration_failed` |
| s10 | defect | 00041008 | 有已知未被算法框出的 pin_hole GT，用于演示人工补框 |

> `s10` 是可选样例（来自 dev 集中实际检测到的人工补框场景）；`s01`–`s09` 为必需样例。所有 `attribution` 字段均以此表为准写入 `data/samples/index.json`。
