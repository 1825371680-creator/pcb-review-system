# API 契约变更记录

> 架构书当前版本仍为 **v1.0（契约冻结版）**。C 实现未改名字段、未增删端点、未更改成功/错误状态码；
> 因此没有需要四人确认的破坏性变更，也不需要把架构书升版到 v1.1。
> 本文记录任务书 C 已明确的澄清，以及架构书未写死、由实现按“保守、可测、不臆造”确定并写入
> `docs/API.md` / `docs/QUESTIONS.md` 的细节。日期：2026-12-18。

| 编号 | 类型 | 涉及章节 | 现状/问题 | 本实现采用 | 影响模块 | 需全员确认 |
|---|---|---|---|---|---|---|
| CH-C001 | 集成版统一修订号 | 架构 6.5、7.7 | 保存提案本身会递增修订号 | 保存后的任务与提案共享同一修订号，应用时检查相等。旧 C 包产生的未应用提案可重新生成 | A、C、D | 2026-12-19 完成联调 |
| CH-C002 | 实现选择 | 架构 6.5 #8、任务书 C 3.1/3.5 | 非法枚举返回 422 还是 400 二选一；仅改类型在 pending 时的处理 | `review.status` 用 Literal → 非法 422 `INVALID_REQUEST`；`defect_type` 为 str 由业务校验 → 400 `REVIEW_INVALID`；note/reviewer 超长为 400；status 省略时仅 confirmed 候选允许改类型且不更新 `reviewed_at`，其他状态忽略 `defect_type` | D 的错误处理与表单；C | D 知悉即可；与 Q-012 建议一致 |
| CH-C003 | 澄清（任务书 C 已明确） | 架构 6.5 #11 vs 8.2；任务书 C 3.6 | 前端 regfail/error 隐藏导出按钮；后端是否禁止导出 | `GET export.csv` 对任何任务状态都返回 200；空候选时仅表头；只含 active。仍不修改 revision | C、D | 无字段变化；D 保持隐藏按钮即可 |
| CH-C004 | 文案冲突裁决 | 架构 6.5 #3、8.2 vs 任务书 C 3.4 表 | `error` 的 `status_detail.message`：架构/任务书 C 步骤 4 为“检测过程发生内部错误”，任务书 C 表多出“，请查看服务端日志或重新创建任务。” | 按唯一权威架构书取短句 `检测过程发生内部错误`；`reason_code` 均为 `DETECTION_ERROR` | D 文案若做精确匹配需知悉；C | 已记入 Q-C01，待组内确认是否统一扩写 |
| CH-C005 | 实现细节（格式不变） | 架构 3 全局约定 4、6.4、任务书 C C5 | 时间戳只到秒，同一秒内连续修改 `updated_at` 字符串可能不变，与“C5 updated_at 变化”验收冲突 | 真实时钟不晚于上次 `updated_at` 时，从上一次时间戳顺延 1 秒；仍为带时区秒精度 ISO 8601；`created_at` 不参与回拨；事件写操作使用新时间。已知极端情况下可能略领先墙上时钟，换取修订顺序在审计中可辨 | C、D（只展示）、测试 | 不需字段变更；如组内反对可在 M4 改为允许相同秒 |
| CH-C006 | 实现细节（不增字段） | 架构 6.4 `images`、任务书 C 3.2 `original_path` | 6.4 示例无 `ext` 字段，但存储层需定位 `original/<which><ext>`；加字段会破坏严格键集合契约 | 不向 `images` 写额外 `ext`；落盘使用校验后的小写扩展名，`TaskStore.original_path` 从 `task.json` 的 `images.<which>.filename` 取后缀（并兼容可选显式 `ext`）。用户文件名仍只用于显示 | C | 无响应结构变化 |
| CH-C007 | 实现选择 | 架构 6.5、6.7；任务书 C 3.9 | 未写 `WEB_NOT_BUILT` 的结构；统一错误体 details 结构；未知 `/api` | 缺 `web/` 时 `GET /` → 503 `{"error":{"code":"WEB_NOT_BUILT",...}}`；校验错误 details 统一 `{errors:[{field,message,type}]}`；未知 `/api/*` JSON 404 `NOT_FOUND`；405 `METHOD_NOT_ALLOWED`；框架级 multipart 解析 400 归并为 422 `INVALID_REQUEST` | D、C | 仅补充前端错误提示；不改变已有错误码语义 |
| CH-C008 | 实现选择 | 架构 6.4 事件、任务书 C 3.5 | `events.jsonl` 仅规定外壳与事件类型，未规定 `data` 内部字段 | 采用 API.md 第 4 节所列 data；其中 `candidate_deleted.data` 直接是被删候选完整快照，其余为小型摘要对象 | C、审计/测试 | 不影响 HTTP/前端 |
| CH-C009 | 集成事实（范围） | 架构 5、13.3；任务书 C 可修改文件 | 当前用户只提供已完成的 A 与 C 任务书；B、D 工作物未随 A.zip 提供 | C 不伪造 B/D 文件；`/api/samples` 无索引空列表、`/` 503，D 提交 `web/` 后自动挂载；测试用可控 fake 与 A 真实算法，不依赖数据集/网络 | 全组 | 集成时由 B 放样例、D 放前端后联调即可 |

## 未发生的事项

- 没有新增/修改/重命名任何架构书 6.4–6.7 字段、错误码或端点。
- 没有修改 A 的任何源码、配置或测试；`pcbvision/` 与 `config/default.toml` 与 `A.zip` 内 P0/P1 实现一致。
- 没有引入 `requirements.txt` 之外的直接依赖；`requirements.lock.txt` 中其余条目是 FastAPI/Starlette/pytest 的传递依赖。
