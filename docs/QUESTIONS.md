# 分包问题与决策记录

下列条目保留分包开发时的记录。本次集成采用 A 的视觉实现与开发集实测的暗铜配置，完整交付 B 的数据和 D 的界面。Q-C02 的现行约定为提案保存后的修订号与任务修订号相等。集成结果见根目录《修改日志》和《项目构建日志》。

> 按架构书 12.4 模板追加。每条写明提出的模块、日期、选项、建议、当前处理与状态。

### Q-001 [模块 B → A] 2026-12-18
- 问题：架构书 6.2 的 `copper_is_bright` 初始值为 `true`，但 DeepPCB 实测的极性方向相反。
- 实测：300 个 GT 框中，missing 类（open/mousebite/pin_hole）框内 `mean(test - template)` 多数为正，extra 类（short/spur/copper）多数为负；detail 见 `docs/DATA_NOTES.md` 第 8 节。
- 选项：A. 保持 `true`（与实测不符）；B. 改为 `false` 并通知 A 复核。
- 建议：B。
- 当前处理（未决期间按此执行）：`config/default.toml` 与 `pcbvision/config.py` 的默认值均改为 `copper_is_bright = false`，`config_hash` 随配置变化；未改极性组映射。
- 状态：待成员 A 确认（当前按实测值执行）。

### Q-002 [模块 B] 2026-12-18
- 问题：DeepPCB 的实际标注格式与任务书/README 的文字描述不完全一致，解析器应如何对齐？
- 实测：标注是 `<base>.txt`（位于同级 `<base>_not/`）、空格分隔的 5 列、`x2/y2` 为闭区间右下角；官方列表里的待检图路径省略 `_test` 后缀；3001 张图中 62 张为 3 通道。
- 选项：A. 按 README/架构书假设写死格式；B. 以实测为准并做兼容解析。
- 建议：B。
- 当前处理：`pcbdata.deeppcb` 按文件名 base 关联、兼容空白/逗号、把闭区间转半开；`splits.py` 按 base 关联官方列表；`inspect_dataset.py` 显式统计异常。详见 `docs/DATA_NOTES.md` 第 5、7、9 节。
- 状态：已确认（实测结论）。

### Q-003 [模块 B / A] 2026-12-18
- 问题：仓库初始状态没有成员 A 的 `pcbvision/`，而任务书 B 的 `evaluate.py`、样例生成和真实评测必须调用 `pcbvision.detect_pair`。
- 选项：A. 不运行真实评测，只交付 B 的代码和单测；B. 按架构书 6.1/7 节补一个兼容实现用于跑通 B 评测；C. 等待 A 交付。
- 建议：B（仅作为当前会话的集成支撑；A 后续可评审或替换）。
- 当前处理：为完成 B 的 DoD（真实 DeepPCB 评测、样例检测验证），本会话按架构书契约在仓库内补齐了 `pcbvision/` 与 `config/default.toml`。B 的指标全部来自该实现，**不代表成员 A 的最终算法版本**；所有 `config_hash` 与结果 JSON 都已归档，A 替换实现后需重新评测。
- 状态：待 A 评审；不影响 B 模块本身的接口与测试。

### Q-004 [模块 B] 2026-12-18
- 问题：`config/default.toml`、`pcbvision/` 属于成员 A 文件，B 的调参建议应如何落地？
- 当前处理：本会话同时承担了补齐 A 依赖的工作，因此当前 `config/default.toml` 是“架构书初始值 + `copper_is_bright=false` 实测修正”，尚未进行 dev 网格定参替换；若后续有 A 的定稿配置，应以 A 的版本为准并重跑 test。调参建议与基线数字见 `docs/评测报告.md`。
- 状态：待 A 确认最终配置。

### Q-005 [模块 B] 2026-12-18
- 问题：`evaluate.py` 的 `registration_failed_reasons` 在 `register.enabled=false` 且候选数超限时 `reason_code` 实际为 `null`，指标字典用哪个键表示？
- 当前处理：用字符串 `"UNKNOWN"` 归并这一 Null 原因（仅用于统计），不修改 `Per-image`/任务 JSON 中的 `reason_code=null`；正式评测中 `register.enabled=true`，该分支暂未触发。
- 状态：待 C/A 确认是否需要改为其他标签。

### Q-006 [模块 B] 2026-12-18
- 问题：任务书 B 6.4 写 `cand.polarity == POLARITY_GROUP[gt.type_name]`，但 `POLARITY_GROUP` 的取值是 `missing` / `extra`，而 `Candidate.polarity` 的取值是 `missing_copper` / `extra_copper`；直接按字面比较永远为 False。
- 选项：A. 按字面比较（准确率恒为 0，没有信息量）；B. 比较前把 `missing`/`extra` 归一化为 `missing_copper`/`extra_copper`，`mixed`/`unknown` 计错。
- 建议：B；并在契约文档里把口径写清楚（这里的“极性”指同一方向的两个命名）。
- 当前处理：`evaluate.py` 的 `evaluate_detection` 采用 B，并有单元测试 `test_polarity_group_vs_candidate_polarity_normalization` 覆盖；本报告的方向归因准确率使用该口径。
- 状态：待 A/C/D 确认；评测数值可能与他人理解相差一个命名层。

### Q-007 [模块 B → A] 2026-12-18
- 问题：当前实现/默认配置下，DeepPCB **正样本** 上有 37/1000（dev）和 9/500（test）被判 `registration_failed`。这是严重问题，任务书要求高亮。
- 观察：dev 中 LOW_SHIFT_OVERFLOW 28 个、LOW_SCORE 9 个；test 中 LOW_SHIFT_OVERFLOW 4 个、LOW_SCORE 5 个。部分 `LOW_SHIFT_OVERFLOW` 的相位相关 response 很低（如 0.02–0.28），但 `register.py` 仍按位移绝对值先行溢出，没有利用 response 做可靠性判断。
- 当前处理：B **没有**修改 A 的配准逻辑来“让数字好看”；评测中按契约保留失败并在指标中计入 FN。建议 A 检查是否应对低 response 的估计降级为恒等/ECC，以及 `max_shift_px=16` 的正样本影响。
- 状态：待 A 复核；这是当前算法最主要的已知风险之一。

### Q-008 [模块 B] 2026-12-18
- 问题：DeepPCB 的 GT 框比实际差异区域明显更大（标注工具在缺陷周围留有 margin），而架构书要求候选 bbox 只用差异像素的最小外接矩形。这导致阈值法候选与 GT 的 IoU 偏低，是主指标 Recall 偏低的重要原因之一。
- 选项：A. 严格按架构书，不扩框；B. 由 A 决定在候选后加 bbox 扩展/合并策略并写进契约。
- 当前处理：B 严格按契约使用紧凑 bbox，不为了 IoU 扩大候选；在报告“局限性”中记录。建议 A 用合成与 dev 定量评估任何扩框策略，并走第 12 节契约变更流程。
- 状态：待 A 决定。

### Q-009 [模块 B] 2026-12-18
- 问题：任务书要求最终 test 评测使用 A 定稿配置，但当前仓库没有 A 的独立实现与定稿调参；B 会话为了跑通真实评测补齐了兼容实现，使用了“架构书初始值 + `copper_is_bright=false` 实测修正”。
- 当前处理：`data/eval/test_full.json` 是当前 `config_hash=50ef4f4ddab39bf6` 下**只跑一次**的正式记录；A 替换实现或修改 `default.toml` 后必须重新跑 test 并更新 `docs/评测报告.md` 与哈希。
- 状态：待 A 确认。

---

# 问题与决策记录（C 部分追加）

> 架构书 12 节要求不确定处写入本文件，不擅自改契约。以下按 Q-Cxx 编号；C 实现期间已解决的问题也保留依据，
> 便于组内评审与 M4 交付说明。原 A 部分未提供此文件，本文件由 C 新建。

### Q-C01 [模块 C] 2026-12-18
- 问题：任务书 C 3.4 的表格中 `error` 文案为“检测过程发生内部错误，请查看服务端日志或重新创建任务。”，而架构书 6.5 第 3 条及任务书 C 3.4 步骤 4 均为“检测过程发生内部错误”。应返回哪一条？
- 选项：A. 短句（架构 6.5 原文）；B. 表格扩写句。
- 建议：A，架构书为唯一权威且步骤 4 也使用短句。
- 当前处理（未决期间按此执行）：A，`status_detail={"reason_code":"DETECTION_ERROR","message":"检测过程发生内部错误"}`。
- 状态：已按架构书执行，待 D/指导教师知悉；若要求统一为扩写句，只需改 `pcbapp/tasks.py` 常量与相关测试文案，不影响错误码。

### Q-C02 [模块 C] 2026-12-18
- 问题：架构 7.7 写 `proposal.base_revision == 当前 revision`，但 propose 请求成功后 `revision` 已加 1，刚生成的提案永远不满足；应用时正确的新鲜度条件是什么？
- 选项：A. `base_revision == 当前 revision - 1`（提案是最后一次修改）；B. 修改 propose 不增加 revision（违反 6.5 #12 与任务书 C）。
- 建议：A。
- 当前处理（未决期间按此执行）：A，详见 `CHANGELOG-API.md` CH-C001；`tests/test_api_calibration.py` 覆盖“先 PATCH 后 rescreen 过期”与“重新 propose 后新提案可应用”。
- 状态：已确认（任务书 C 3.7 在架构书之后显式纠正；建议架构书下一版同步文字）。

### Q-C03 [模块 C] 2026-12-18
- 问题：PATCH 复核时若 status 省略但 defect_type 改变，是否允许？
- 选项：A. 仅当候选当前已 confirmed 时允许只改类型；其他状态忽略；B. 一律拒绝；C. 一律允许。
- 建议：A（与架构书 12 节示例 Q-012 的建议一致）。
- 当前处理：A。confirmed 状态下非法类型返回 400 `REVIEW_INVALID`；非 confirmed 时忽略 `defect_type`（不改、不校验）；合法只改类型不刷新 `reviewed_at`，但刷新 `updated_at/revision`。
- 状态：已确认（任务书 C 3.5 明确）。

### Q-C04 [模块 C] 2026-12-18
- 问题：非法枚举与超长文本到底返回 422 还是 400？
- 实现：`review.status` 使用 `Literal` → 422 `INVALID_REQUEST`；`defect_type` / note / reviewer 由业务层校验 → 400 `REVIEW_INVALID`。已写入 `docs/API.md` 1.1、CH-C002。
- 状态：已确认（任务书 C 3.1 允许二选一，要求文档写清）。

### Q-C05 [模块 C] 2026-12-18
- 问题：时间戳精确到秒，自动化测试/快速操作在同一秒内要求 `updated_at` 变化，如何同时满足？
- 实现：正常情况下写真实本地时间；若新时间不大于旧 `updated_at`，从旧时间戳顺延一秒（仍带原时区、秒精度）。它只影响写操作/审计时间，不改变排序字段 `created_at`，也不会回拨。详见 CH-C005。
- 状态：已决策并写入 API.md；已知极端高频操作可能略领先墙上时钟，M4 如全组更重视真实时钟可改为允许同秒相等，不影响 API 字段。

### Q-C06 [模块 C] 2026-12-18
- 问题：任务书 C 3.2 说 `original_path` 用 `task.json` 记录的 `ext`，但架构 6.4 的 `images` 没有 `ext` 字段；是否应新增字段？
- 实现：不加字段，保持严格键集合；保存时扩展名小写，读取时从 `images.<which>.filename` 的后缀得到同一 ext（并兼容未来显式 `ext`）。详见 CH-C006。
- 状态：已决策，测试 C17 严格断言 `images` 键集合、重启恢复可读取原始图。

### Q-C07 [模块 C] 2026-12-18
- 问题：任务书 C 3.10 要求 FakeDetector 在可导入时返回 `pcbvision.DetectConfig`，但交付物表又说 Mock 不导入 A 的 `detect.py`；两者如何兼容？
- 实现：`scripts/mock_server.py` 仅在 `FakeDetector.load_config/config_from_dict/config_hash` 中尝试导入 `pcbvision` 的配置能力；**从不调用** A 的 `detect_pair`/候选生成/校准算法，候选与提案全部由 Mock 自己确定性生成。若导入失败（A 缺失）自动使用内置 `_FallbackConfig`，已用 `sys.modules["pcbvision"]=None` 的测试验证可完整运行上传→提案→复筛→导出。`pcbapp.api` 导入本身不加载 `pcbvision`。
- 状态：已决策。若验收要求严格到“即使 A 存在也绝不 import pcbvision”，可把 FakeDetector 配置路径改为始终使用 `_FallbackConfig`，不影响 API/前端联调。

### Q-C08 [模块 C] 2026-12-18
- 问题：B 的样例、D 的前端未随 A.zip 提供，C 的交付是否应自行补写占位页面/假样例？
- 决策：不补写、不伪造。`GET /api/samples` 无索引返回空列表，`/` 返回 503 `WEB_NOT_BUILT`；D 将文件放入 `web/` 后静态挂载自动生效（已有临时 `web/index.html` 的 C15 测试）；B 按任务书写入 `data/samples/index.json` 后 `/api/samples` 与 `from-sample` 自动可用（已有 C11 测试）。
- 状态：集成待办，不阻塞 C 验收；最终答辩演示需 B/D 工作物到位。

### Q-C09 [模块 C] 2026-12-18
- 问题：`events.jsonl` 的 `data` 细项、`WEB_NOT_BUILT`/框架级错误 details、multipart 解析错误映射由谁定？
- 决策：按保守可测原则固定为 API.md 第 4 节与 CH-C007/C008，不改变任何已有字段语义；如前端 D 需要额外事件字段可按只增不改原则追加。
- 状态：已记录，待 D 联调确认无需调整。

### Q-C10 [模块 C] 2026-12-18
- 问题：任务书 C 要求用 `requirements.lock.txt` 记录 `pip freeze`，但架构目标 Python 为 3.11/3.12，本机实际只有 3.14.6，是否伪造成 3.11 的锁定？
- 决策：不伪造。`requirements.txt` 保持任务书范围；`requirements.lock.txt` 是本次实际验证环境（Python 3.14.6）的真实 `pip freeze`，README 已明确注明。所有代码只用 3.11+ 标准库/第三方 API，未用 3.14 专属特性；如指导教师要求必须在 3.11/3.12 复验，请在具备该解释器的新环境重新 `pip install -r requirements.txt` 并重新 `pip freeze`。
- 状态：已披露的环境差异，不涉及接口契约。
