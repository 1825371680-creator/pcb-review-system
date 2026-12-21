# 后端接口文档（HTTP API v1.0）

> 权威契约：《00-项目架构书-v1.0》6.4–6.7。本文件是 C 部分的实现速查与示例，不新增或改名任何字段。
> 所有端点同源、无 CORS、请求/响应为 UTF-8 JSON（文件上传为 multipart，图像/CSV 为二进制）。

## 1. 基本约定

- 默认真实服务：`http://127.0.0.1:8000`，API 前缀 `/api`。
- Mock 服务：`http://127.0.0.1:8001`，与真实服务共用全部路由与业务代码，仅检测器为 `FakeDetector`。
- 成功响应除图像、CSV 外均为 JSON；**错误响应统一**：

```json
{
  "error": {
    "code": "SIZE_MISMATCH",
    "message": "模板图与待检图尺寸不一致：模板 640×640，待检 800×600",
    "details": {
      "template": {"width": 640, "height": 640},
      "test": {"width": 800, "height": 600}
    }
  }
}
```

- 时间戳为带时区 ISO 8601、精确到秒：`YYYY-MM-DDTHH:MM:SS+08:00`。
  同一秒内连续修改时，后端将 `updated_at` 顺延至少一秒以保持修订顺序可辨（仍符合秒精度格式）。
- 坐标是模板图像素坐标，整数，半开区间 `[x1,x2)×[y1,y2)`；尺寸 `{width,height}` 对应数组
  `shape=(height,width)`。
- `counts` 不属于落盘模型，每次响应实时计算：
  `{active_total,pending,confirmed,rejected,manual,inactive}`；前五项只统计 `active=true`，`inactive` 统计非 active。
- 未知 JSON 字段被忽略；类型错误、缺必填 JSON 字段、非法查询参数、JSON 语法错误统一
  `422 INVALID_REQUEST`，`details.errors` 为 `[{field,message,type}]`。
- 不存在的路由/静态缺失为 `404 NOT_FOUND`；方法不允许为 `405 METHOD_NOT_ALLOWED`（保留 `Allow` 头）；
  未预期异常为 `500 INTERNAL_ERROR`，不返回堆栈或绝对路径。

### 1.1 枚举与业务校验策略（实现选择）

| 输入 | 非法时返回 |
|---|---|
| `review.status`（`pending/confirmed/rejected`） | Pydantic `Literal` 拦截 → `422 INVALID_REQUEST` |
| `review.defect_type`、人工补框 `defect_type` | 业务层校验 → `400 REVIEW_INVALID` |
| `note` > 500 字符或 `reviewer` > 50 字符 | 业务层校验 → `400 REVIEW_INVALID`（不是 422） |
| 人工框边长 < 3、坐标越界 | `400 BBOX_TOO_SMALL` / `400 BBOX_OUT_OF_BOUNDS` |
| 缺失 multipart 的 `template`/`test` | 路由参数声明为 `File(None)`，业务层 → `400 FILE_MISSING`（不是 422） |

### 1.2 错误码总表

| code | HTTP | 触发场景 / details |
|---|---|---|
| `INVALID_REQUEST` | 422 | JSON/Pydantic/查询参数/multipart 结构错误；`details.errors` |
| `FILE_MISSING` | 400 | 缺 `template` 或 `test`；`details.field` |
| `UNSUPPORTED_FORMAT` | 400 | 扩展名不在 `.png .jpg .jpeg .bmp .tif .tiff`（不区分大小写）；`details.field` |
| `FILE_TOO_LARGE` | 413 | 单文件 > `limits.max_upload_mb`（或测试 Settings 覆盖值）；`details.field` |
| `IMAGE_DECODE_FAILED` | 400 | 0 字节、假 PNG、损坏/非图像；`details.field` |
| `IMAGE_TOO_SMALL` | 400 | 任一边 < `limits.min_image_side`；`details.field` |
| `IMAGE_TOO_LARGE` | 400 | 像素数 > `limits.max_image_pixels`；`details.field` |
| `SIZE_MISMATCH` | 400 | 两图尺寸不一致；`details.template/test={width,height}` |
| `TASK_NOT_FOUND` | 404 | 任务不存在或 task_id 格式非法（含路径穿越尝试） |
| `CANDIDATE_NOT_FOUND` | 404 | 任务内无此候选 id |
| `IMAGE_NOT_FOUND` | 404 | kind 不在白名单、非 ok/no_candidate 任务请求产物、或文件缺失 |
| `SAMPLE_NOT_FOUND` | 404 | sample_id 不存在、索引/文件缺失、索引路径越出 samples 目录 |
| `REVIEW_INVALID` | 400 | 确认缺/错类型、改类型非法、备注/复核人过长、人工框类型非法 |
| `BBOX_TOO_SMALL` | 400 | x1≥x2 或 y1≥y2 或任一边 < 3 px |
| `BBOX_OUT_OF_BOUNDS` | 400 | 坐标越界；`details.image_size={width,height}` |
| `CANNOT_DELETE_ALGORITHM_CANDIDATE` | 409 | 删除算法候选（含已归档旧轮次算法候选） |
| `CANDIDATE_INACTIVE` | 409 | PATCH 已归档（`active=false`）候选 |
| `REVISION_CONFLICT` | 409 | `expected_revision` 与当前不一致；`details.current_revision` |
| `CALIBRATION_INVALID` | 409 | 提案不存在/已应用/状态不可应用/已过期、P1 未启用、复筛参数构造失败、复筛配准失败或异常 |
| `TASK_BUSY` | 409 | 5 秒内未获取到该任务的写锁 |
| `INTERNAL_ERROR` | 500 | 未预期异常；`message="服务器内部错误"`，`details={}` |
| `NOT_FOUND` | 404 | 仅框架级：未知路由（含 `/api/*` 未知路径），非静态 index |
| `METHOD_NOT_ALLOWED` | 405 | 仅框架级：方法不允许 |
| `WEB_NOT_BUILT` | 503 | `web/` 尚未提供时访问 `/`（前端尚未就绪；非 API 错误） |

## 2. 端点总表（13 个）

| # | 方法 路径 | 成功码 | 成功响应 |
|---|---|---|---|
| 1 | `GET /api/health` | 200 | `{status,version,config_hash}` |
| 2 | `GET /api/samples` | 200 | `{samples:[{sample_id,title,category,description,attribution}]}` |
| 3 | `POST /api/tasks` | 201 | 完整任务 + `counts` |
| 4 | `POST /api/tasks/from-sample` | 201 | 完整任务 + `counts` |
| 5 | `GET /api/tasks?limit=20` | 200 | `{tasks:[{task_id,name,status,created_at,updated_at,counts}]}` |
| 6 | `GET /api/tasks/{task_id}` | 200 | 完整任务 + `counts` |
| 7 | `GET /api/tasks/{task_id}/images/{kind}` | 200 | 图像二进制 |
| 8 | `PATCH /api/tasks/{task_id}/candidates/{cid}` | 200 | `{revision,candidate,counts}` |
| 9 | `POST /api/tasks/{task_id}/candidates` | 201 | `{revision,candidate,counts}` |
| 10 | `DELETE /api/tasks/{task_id}/candidates/{cid}?expected_revision=N` | 200 | `{revision,deleted,counts}` |
| 11 | `GET /api/tasks/{task_id}/export.csv` | 200 | CSV（UTF-8 BOM） |
| 12 | `POST /api/tasks/{task_id}/calibration/propose` | 200 | `{revision,proposal}` |
| 13 | `POST /api/tasks/{task_id}/rescreen` | 200 | 完整任务 + `counts` |

所有 `/api` 路由先于静态挂载注册。`web/` 存在时 `StaticFiles(html=True)` 挂载在 `/`；不存在时 `/` 返回 503 JSON。

## 3. 接口细节

### 3.1 `GET /api/health`

每次读取当前配置计算哈希（不包含 `calibration`、`limits`）；配置读取失败不影响存活，返回 `config_hash=""`、`status="ok"`。

```json
{"status":"ok","version":"1.0.0","config_hash":"37e154ddf662f07f"}
```

### 3.2 `GET /api/samples`

读取 `<data_dir>/samples/index.json`；不存在或损坏返回 `{"samples":[]}`。只返回摘要 5 字段，
**不返回** `template`、`test` 相对路径、`expected_status` 等内部/可选字段。

### 3.3 `POST /api/tasks`

`multipart/form-data` 字段：`template` 文件（必填）、`test` 文件（必填）、`name` 文本（可选，≤100 字，超出截断）。

校验顺序（任一步失败都不留下 `<task_id>` 目录或 `.staging-*`）：

1. 缺字段 → `FILE_MISSING`（`details.field`）。
2. 展示文件名取 basename（同时去除 `/`、`\` 路径部分），空则 `"image"`；扩展名小写不在白名单 → `UNSUPPORTED_FORMAT`。
3. 单文件字节数 > 上限 → `413 FILE_TOO_LARGE`；0 字节 → `IMAGE_DECODE_FAILED`。
4. 写入 `tasks/.staging-<random>/original/…` → `detector.load_image(path)` 解码为 uint8 灰度 `(H,W)`；
   无法解码/过小/像素过大按上表错误码返回并带 `field`。
5. 两图 `shape` 不一致 → `SIZE_MISMATCH`，`width=shape[1]`、`height=shape[0]`。
6. 通过后生成任务 ID 并原子改名 staging 为 `tasks/<task_id>/`；每次创建重新读取 TOML 配置。
7. 同步检测；意外异常仍落盘为 `status="error"` 并返回 201。

成功任务顶层键：

```text
schema_version, task_id, name, created_at, updated_at, revision, status,
status_detail, images, registration, detection, next_candidate_seq,
candidates, calibration, counts
```

`images.template/test`：`{filename,width,height,sha256,url}`（sha256 为原始上传字节）。
`images.aligned_test_url/diff_missing_url/diff_extra_url`：仅 `ok/no_candidate` 非 null。

状态与 `status_detail`：

| status | reason_code | message |
|---|---|---|
| `ok` / `no_candidate` | `null` | `""` |
| `registration_failed` | `LOW_SCORE` | 两幅图内容差异过大，配准分数低于阈值，可能不是同一版型或同一区域，请重新核对图对。 |
| `registration_failed` | `LOW_OVERLAP` | 两幅图的有效重叠区域不足，请确认两张图的取景范围一致。 |
| `registration_failed` | `LOW_SHIFT_OVERFLOW` | 检测到过大的整体偏移，超出可配准范围，请重新核对图对。 |
| `registration_failed` | `TOO_MANY_CANDIDATES` 或 `null` | 差异区域数量异常过多，可能是图对不匹配或成像条件差异过大，请重新核对图对。 |
| `error` | `DETECTION_ERROR` | 检测过程发生内部错误 |

> `error` 文案按架构书 6.5 采用短句；任务书 C 表格中的扩写存在差异，见 `QUESTIONS.md` Q-C01。

算法候选初态：`source="algorithm", round=1, active=true, polarity ∈ {missing_copper,extra_copper,mixed}`，
`review={status:"pending",defect_type:null,note:"",reviewer:"",reviewed_at:null}`；
`next_candidate_seq = 1 + len(candidates)`。

`registration_failed` 不写 artifacts、候选为空、`next_candidate_seq=1`，但原图已保存且任务可 GET。
`error` 的 `registration=null`，`detection={"round":1,"config_hash":"","params":{},"timing_ms":{},"warnings":[],"rounds":[{round:1,config_hash:"",params:{},proposal_id:null,changes:{},finished_at,status:"error"}]}`。

`curl` 示例（模板/待检为同尺寸有效 PNG/JPG 等）：

```bash
curl -sS -X POST "http://127.0.0.1:8000/api/tasks" \
  -F "template=@D:/data/001_temp.jpg" \
  -F "test=@D:/data/001_test.jpg" \
  -F "name=样例-01 复核"
```

Windows `curl.exe` 同样使用；路径含中文/空格时加引号。保存响应中的 `task_id` 供下面示例使用：

```bash
curl -sS "http://127.0.0.1:8000/api/tasks/T20261218-153012-a1b2c3"
```

### 3.4 `POST /api/tasks/from-sample`

```json
{"sample_id": "s01"}
```

样例来自 `<data_dir>/samples/index.json`（B 任务书 7.1 格式）。`title` 作为任务名，原始文件名取自索引路径；
相对路径解析后必须仍位于 samples 目录内，越界/绝对路径/缺文件 → `404 SAMPLE_NOT_FOUND`。
随后与上传使用同一校验、暂存、检测落盘流程。

新建样例任务的 JSON 和上传接口的表单均接受可选布尔字段 `micro_hints`。提供时覆盖本次任务的微点开关，省略时使用配置文件。新算法的 `bbox` 为上下文复核框，另存半开像素坐标 `core_bbox` 与实际差异面积 `area_px`。候选的 `flags` 可含 `connectivity`（局部线路连通性变化）或 `micro_hint`（孤立微点）。旧记录及人工补框沿用原字段。

### 3.5 `GET /api/tasks`

可选 `?limit=20`（正整数，`0`/负数/非整数 → 422）。按 `created_at` 字符串降序，截断 `limit`。
单个 `task.json` 损坏时跳过并记录服务端警告，不让整个列表 500。

### 3.6 `GET /api/tasks/{task_id}`

返回完整任务 + 实时 `counts`；不存在或 ID 不匹配 `^T\d{8}-\d{6}-[0-9a-f]{6}$` → `404 TASK_NOT_FOUND`。

### 3.7 `GET /api/tasks/{task_id}/images/{kind}`

| kind | 文件 | Content-Type | 条件 |
|---|---|---|---|
| `template` / `test` | `original/<which><ext>` 原字节 | png→`image/png`、jpg/jpeg→`image/jpeg`、bmp→`image/bmp`、tif/tiff→`image/tiff` | 恒有 |
| `aligned_test` / `diff_missing` / `diff_extra` | `artifacts/<kind>.png` | `image/png` | `status ∈ {ok,no_candidate}` 且文件存在 |

均带 `Cache-Control: no-store`。非法 kind、非正常状态请求产物、文件不存在 → `404 IMAGE_NOT_FOUND`。
掩膜 PNG 是单通道 8 位：`255` 表示对应极性差异像素，`0` 表示其他；`aligned_test.png` 为灰度图。

```bash
curl -sS -o aligned.png "http://127.0.0.1:8000/api/tasks/<task_id>/images/aligned_test"
```

对比窗口另提供两个只读接口。 `GET /api/tasks/{task_id}/comparison/template.png` 返回检测器解码的原分辨率灰度模板。 `GET /api/tasks/{task_id}/comparison/difference.png?min_delta=1&expected_round=1` 返回原分辨率透明 PNG。灰度差绝对值达到门槛的像素按变亮（红）、变暗（蓝）着色，图外填充及其插值边界透明。门槛为 1–255，默认 1。响应头 `X-Changed-Pixels` 和 `X-Compared-Pixels` 分别为达到门槛的像素数和有效比较像素数。可选轮次与当前轮次不一致时返回 409，配准失败或没有配准图时返回 404。

### 3.8 `PATCH /api/tasks/{task_id}/candidates/{cid}`

```json
{
  "expected_revision": 2,
  "review": {
    "status": "confirmed",
    "defect_type": "open",
    "note": "线宽收窄，疑似断路",
    "reviewer": "张三"
  }
}
```

- 公共顺序：任务存在 → `expected_revision`（若提供）→ 候选存在 → `active` → 文本/状态规则。
- `review` 内字段均可选；省略与显式 `null` 都视为“不改该字段”；`note=""`、`reviewer=""` 可清空。
- `status="pending"`：`defect_type=null, reviewed_at=null`。
- `status="rejected"`：`defect_type=null, reviewed_at=now`。
- `status="confirmed"`：有效类型 = 本次 `defect_type`（若非 null）否则已保存类型；必须属于
  `{open,short,mousebite,spur,copper,pin_hole,other}`，否则 `400 REVIEW_INVALID`，
  `message="确认缺陷前必须选择有效的缺陷类型"`；成功后 `reviewed_at=now`。
- **`status` 省略但提供 `defect_type`**：仅当候选当前 `status=="confirmed"` 时允许改类型（不合法→400），
  此时 `reviewed_at` 不变；当前非 confirmed 时忽略该字段（不改、不校验）。
- 仅改备注/复核人：`reviewed_at` 不变；`candidate.updated_at` 与 `task.updated_at` 更新。
- 任意状态可直接切换；每次成功请求（即使无实际字段变化）`revision+1`，写 `review_updated` 事件。
- 非 active → `409 CANDIDATE_INACTIVE`；不可删除也不可改旧轮次。

响应 `200`：

```json
{
  "revision": 3,
  "candidate": {"id": "C0001", "review": {"status": "confirmed", "defect_type": "open", "reviewed_at": "2026-12-18T15:31:40+08:00"}, "...": "其余字段不变"},
  "counts": {"active_total": 5, "pending": 4, "confirmed": 1, "rejected": 0, "manual": 0, "inactive": 0}
}
```

```bash
curl -sS -X PATCH "http://127.0.0.1:8000/api/tasks/<task_id>/candidates/C0001" \
  -H "Content-Type: application/json" \
  -d "{\"expected_revision\":1,\"review\":{\"status\":\"confirmed\",\"defect_type\":\"open\",\"note\":\"确认断路\",\"reviewer\":\"张三\"}}"
```

### 3.9 `POST /api/tasks/{task_id}/candidates`（人工补框）

```json
{"expected_revision": 3, "bbox": {"x1": 300, "y1": 210, "x2": 318, "y2": 226}, "defect_type": "mousebite", "note": "", "reviewer": "张三"}
```

- `expected_revision` 可选；`bbox`、`defect_type` 必填；`note`/`reviewer` 默认 `""`。
- 顺序：revision → `defect_type` 合法 → 文本长度 → 边长（`x1<x2,y1<y2,min(dx,dy)>=3`）→ 边界（相对模板宽高）。
- 允许与已有候选重叠，不做去重；任何任务状态（含 regfail/error）只要图像尺寸已知均可补录（D 的正常界面在 regfail/error 下隐藏补框）。
- 新候选：`id=f"C{next_candidate_seq:04d}"`，`source="manual"`，`round=null`，`active=true`，`polarity="unknown"`，
  `score/area_px/mean_abs_diff/peak_abs_diff/elongation/fill_ratio=null`，`flags=[]`；
  `review={status:"confirmed",defect_type:req.defect_type,note,reviewer,reviewed_at:now}`；
  追加到数组末尾；`next_candidate_seq+1`；`revision+1`；事件 `candidate_added`。返回 201 `{revision,candidate,counts}`。

```bash
curl -sS -X POST "http://127.0.0.1:8000/api/tasks/<task_id>/candidates" \
  -H "Content-Type: application/json" \
  -d "{\"expected_revision\":3,\"bbox\":{\"x1\":300,\"y1\":210,\"x2\":318,\"y2\":226},\"defect_type\":\"mousebite\",\"note\":\"人工补框\",\"reviewer\":\"张三\"}"
```

### 3.10 `DELETE /api/tasks/{task_id}/candidates/{cid}?expected_revision=N`

- `expected_revision` 为可选查询参数（非整数→422）；先校验 revision，再查候选。
- `source=="algorithm"` → `409 CANNOT_DELETE_ALGORITHM_CANDIDATE`（算法候选只能随复筛归档，不物理删除）。
- 仅人工候选可从数组移除；`next_candidate_seq` 不回退，编号永不复用；`revision+1`，`updated_at` 更新。
- 事件 `candidate_deleted` 的 `data` 是被删候选的**完整快照**（含 `id`、`bbox`、`review`、时间等）。
- 返回 `200 {"revision":8,"deleted":"C0013","counts":{...}}`。

```bash
curl -sS -X DELETE "http://127.0.0.1:8000/api/tasks/<task_id>/candidates/C0006?expected_revision=4"
```

### 3.11 `GET /api/tasks/{task_id}/export.csv`

- 任何任务状态均可导出；`registration_failed/error/no_candidate` 通常只有表头（若有 active 人工候选仍会导出）。
- 编码 UTF-8 **带 BOM**，行结束符 `\r\n`，标准 `csv.writer` 引号转义；共 **16 列**，顺序固定：

```text
任务编号,模板图名,待检图名,候选编号,来源,复核状态,缺陷类型,坐标x1,坐标y1,坐标x2,坐标y2,极性,置信分,备注,复核人,复核时间
```

- 仅 `active==true`，按 `id` 升序；人工候选自然在算法候选之后。
- 映射：来源 `algorithm→算法检测, manual→人工补录`；状态 `pending→待复核, confirmed→已确认, rejected→已驳回`；
  类型 `open→断路, short→短路, mousebite→鼠咬, spur→毛刺, copper→余铜, pin_hole→针孔, other→其他`（未确认空串）；
  极性 `missing_copper→缺铜, extra_copper→多余铜, mixed→混合, unknown→未判定`。
- 置信分：算法 `score` 保留四位小数（`0.9000`）；人工为空串。复核时间为 `reviewed_at` 或空。
- 防公式注入：**任何文本单元格**以 `= + - @` 开头时前置单引号 `'`（含模板/待检文件名、备注、复核人、时间等）。
- 每次导出写 `exports/review_<YYYYMMDD-HHMMSS>.csv`（本地时钟，秒精度）并追加 `exported` 事件（`data.rows` 为行数）；
  **不增加 revision，不修改 updated_at**。响应头：

```text
Content-Type: text/csv; charset=utf-8
Content-Disposition: attachment; filename="review_<task_id>.csv"
Cache-Control: no-store
```

```bash
curl -sS -o review.csv "http://127.0.0.1:8000/api/tasks/<task_id>/export.csv"
```

### 3.12 `POST /api/tasks/{task_id}/save-sample`

将任务保存的模板图、待检原图复制到 `data/samples/<sample_id>/`，并原子更新 `data/samples/index.json`。不改动任务复核记录或 revision。

请求字段为 `title`（必填，1–30 字）、`category`（`defect` / `zero` / `regfail`）和可选 `description`（最多 200 字）。
响应为 `201 {"sample": {"sample_id", "title", "category", "description", "attribution"}}`。任务状态为 `error` 时返回 `400 SAMPLE_INVALID`。若模板图与待检图的原始文件内容都与已有样例相同，返回 `409 SAMPLE_ALREADY_EXISTS`，并且不会新增文件或索引项。
保存后的样例会立即出现在 `GET /api/samples` 中，并可通过 `POST /api/tasks/from-sample` 再次创建检查任务。

```bash
curl -sS -X POST "http://127.0.0.1:8000/api/tasks/<task_id>/save-sample" \
  -H "Content-Type: application/json" \
  -d '{"title":"PCB 新样例","category":"defect","description":"现场采集图对"}'
```

### 3.13 `DELETE /api/samples/{sample_id}`

从内置样例索引移除指定样例。删除后会清理不再被其他样例引用的图片文件，已创建的检查任务不受影响。成功返回 `200 {"deleted":{"sample_id":"...","title":"..."}}`，样例不存在时返回 `404 SAMPLE_NOT_FOUND`。

### 3.14 `POST /api/tasks/{task_id}/calibration/propose`（P1）

请求 `{"expected_revision": 5}`（字段可省略）。任务锁内：revision → 读现有提案数 → 调
`detector.propose_calibration(候选副本, 检测参数副本, calibration_cfg)` → 补齐/覆盖后端字段：

`proposal_id="P-"+str(len(proposals)+1)`、`base_revision=本次保存后的 revision`、`base_config_hash=task.detection.config_hash`、
`applied=false`、`applied_at=null`。追加到 `task.calibration.proposals`，`revision+1`，`updated_at` 更新，
写 `calibration_proposed` 事件（`data={proposal_id,status}`）；候选、参数、检测轮次不变。

提案状态 `ok/partial/no_safe_change/insufficient_feedback` 都是 **200** 并入库（后两者仅不可应用）。
`calibration_cfg` 在服务初始化时读取当前 `DetectConfig.calibration`（真实适配器延迟到首次需要），失败用架构默认值。
若算法未提供 P1（`ImportError/AttributeError/NotImplementedError`）→ `409 CALIBRATION_INVALID, message="校准功能未启用"`，任务不变。

响应：`200 {"revision":6,"proposal":{...完整提案...}}`。提案字段：

```text
proposal_id, base_revision, base_config_hash, round, status, message, changes,
rationale, predicted_effect, applied, applied_at
```

算法返回的 `status/message/changes/rationale/predicted_effect` 语义见架构书 7.6，属于 A 的实现；后端原样保存。

```bash
curl -sS -X POST "http://127.0.0.1:8000/api/tasks/<task_id>/calibration/propose" \
  -H "Content-Type: application/json" -d "{\"expected_revision\":5}"
```

### 3.15 `POST /api/tasks/{task_id}/rescreen`（P1）

请求 `{"expected_revision": 6, "proposal_id": "P-1"}`。在任务锁内处理：

1. revision 校验（不符→409 `REVISION_CONFLICT`）。
2. 提案不存在 / `applied=true` / `status not in {ok,partial}` → `409 CALIBRATION_INVALID`。
3. **新鲜度**：`proposal.base_revision == task.revision`。因为 propose 本身使 revision+1，
   只有提案是最后一次修改时成立；生成提案后若又发生任何 PATCH/补框/删除/再次 propose，则旧提案过期。
   过期→`409 CALIBRATION_INVALID, message="提案已过期（任务在生成提案后又被修改），请重新生成提案"`。
4. 深拷贝 `task.detection.params`，对 `changes` 每项设 `new_params["detect"][key]=change["to"]`，
   `detector.config_from_dict(new_params)` 构造新配置；从 `original/` 重新解码原图；
   `detector.detect_pair(tpl,tst,new_cfg,id_start=task.next_candidate_seq)`。
5. `registration_failed` 或任何检测异常：不改任务、不写产物、不追加事件，返回
   `409 CALIBRATION_INVALID, message="使用新参数复筛时配准未通过，已保留原结果"`，
   `details={"reason_code": <新结果 reason_code 或 "DETECTION_ERROR">}`。提案保持未应用，可重试。
6. 成功（`ok` 或 `no_candidate`）：
   - 所有当前 active 的算法候选 → `active=false`；`review`、`updated_at`、其它字段不变；
   - `ok` 时新候选追加末尾：`source="algorithm"`、`round=旧轮+1`、`active=true`、`review=pending`、时间=now；
   - `no_candidate` 不追加；人工候选自始至终完全不变；
   - `next_candidate_seq = id_start + len(新算法候选)`；人工后续编号不复用；
   - 用新结果覆盖三张 artifacts（先完整写临时文件再 `os.replace`）；
   - 更新 `status/status_detail/registration/detection.{config_hash,params,timing_ms,warnings}`，
     `detection.round+1`，`rounds` 追加 `{round,config_hash,params,proposal_id,changes,finished_at,status}`；
   - 提案 `applied=true, applied_at=now`；`revision+1`、`updated_at=now`；写 `rescreen_applied` 事件；
   - 返回 `200` 完整任务 + `counts`。导出/CSV 只含 active，因此旧算法候选自然退出清单但仍可追溯。

```bash
curl -sS -X POST "http://127.0.0.1:8000/api/tasks/<task_id>/rescreen" \
  -H "Content-Type: application/json" -d "{\"expected_revision\":6,\"proposal_id\":\"P-1\"}"
```

## 4. 审计事件 `events.jsonl`

每行 `{"ts":"...","type":"...","revision":N,"data":{...}}`，UTF-8 追加：

| type | 写入时机 | data（实现补充，非 HTTP 响应字段） |
|---|---|---|
| `task_created` | 任务首次落盘后 | `{name}` |
| `detection_finished` | 初次检测完成 | `{round,status,reason_code,candidate_count}` |
| `review_updated` | PATCH 成功 | `{candidate_id,review}`（更新后的复核对象） |
| `candidate_added` | 人工补框 | `{candidate_id}` |
| `candidate_deleted` | 删除人工候选 | 被删候选的完整快照 |
| `calibration_proposed` | 提案入库 | `{proposal_id,status}` |
| `rescreen_applied` | 成功复筛 | `{proposal_id,round,status,changes}` |
| `exported` | CSV 写入后 | `{filename,rows}` |

初次创建在 `task.json` 写成功之后依次写 `task_created`、`detection_finished`（revision 均为 1）。
`events.jsonl` 没有 HTTP 读取端点；供集成排障、审计与测试直接读取文件。

## 5. Mock 专用说明

- 仅用于 D 的 M1 联调，不导入/调用 A 的检测算法；`FakeDetector` 独立给出确定性候选与掩膜。
- 启动：`python scripts/mock_server.py`，默认 `127.0.0.1:8001`；`PCB_MOCK_PORT` 可改端口，`PCB_MOCK_DATA_DIR` 可改数据目录。
- 默认数据目录是仓库根下 `data-mock/`，绝不写真实 `data/tasks/`。
- 两图（解码后的灰度数组）完全相同 → `no_candidate`；否则 3 个候选 `C0001 missing_copper`、`C0002 extra_copper`、
  `C0003 missing_copper`，位置为图像宽高比例坐标；`aligned_test=test`，掩膜为对应候选矩形。
- `propose` 永远返回 `status="ok"`、`changes={"diff_threshold":{"from":40.0,"to":50.0}}`、预测移除 `C0002`、保留 `C0001,C0003`。
  应用后只返回一个 `extra_copper` 新候选（编号从任务的 `next_candidate_seq` 起），用于演练旧候选归档与面板刷新。
- Mock 提案不受实际反馈数量约束，纯演示数据，不可作为算法/评测证据。
