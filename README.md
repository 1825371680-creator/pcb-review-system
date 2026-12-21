# 基于模板比对的 PCB 裸板外观缺陷筛查与复核系统

本地课程设计集成版，包含 A 的视觉算法、B 的数据与评测、C 的 FastAPI 服务和 D 的双画布复核界面。输入同版型、同区域的合格模板和待检图，系统以模板坐标定位疑似缺铜、多余铜或混合差异，复核员确认类型、驳回误报或补框后可导出 CSV。

## 下载后在 Windows 上启动

1. 在 GitHub 点击 **Code → Download ZIP**，将压缩包完整解压到可写的本地目录。
2. 安装 [Python 3.11（64 位）](https://www.python.org/downloads/windows/)，保留安装程序的 Python Launcher 选项。已安装 uv 的同学也可直接进行下一步。
3. 双击根目录的 `start.cmd`。首次启动需联网，脚本会创建项目专用虚拟环境并安装锁定版本的依赖。终端显示 Uvicorn 已启动后，在浏览器打开 [PCB 复核台](http://127.0.0.1:8000/)。
4. 首页选择“样例-01 断路”即可开始。之后在同一目录再次双击脚本即可离线运行；在启动窗口按 Ctrl+C 停止服务。

10 个内置样例随源码提供。每位同学新建的任务都保存在自己电脑的 `data/tasks/` 中。完整 DeepPCB 数据集仅运行全量离线评测时需要。

## 在其他网络访问

先启动本机复核台，再在项目目录打开另一个 PowerShell 窗口。以下命令使用 localhost.run 的 SSH 反向隧道提供临时 HTTPS 地址。公网请求经过本机 Caddy 的共享账号认证后，转发到同一份后端。无需路由器端口映射。

```powershell
.\公网访问.ps1 -Action Start
.\公网访问.ps1 -Action Status
```

启动命令会输出公网地址和本机凭据文件的位置。将该文件中的地址、账号和口令交给需要复核的同学。共享账号可以查看、上传和修改任务。服务端数据保存在主机的 `data/tasks/<task_id>/`，其他设备导出的 CSV 也会下载到各自浏览器的下载目录。各设备的“最近任务”独立保存；协作复核同一任务时，发送公网任务页的完整链接（含 `?task=…`）。

结束共享时，在项目目录运行 `.\公网访问.ps1 -Action Stop`。启动共享的电脑需要保持开机和联网。服务商会定期轮换临时域名，`-Action Status` 会从当前隧道读取最新域名并更新凭据文件。重新启动共享会重新生成口令。

本机使用 Windows OpenSSH 客户端及 Caddy 2.11.9。其他 Windows x64 电脑可启用系统的 OpenSSH 客户端，并将官方发行包内的 `caddy.exe` 放入 `%LOCALAPPDATA%\PCBReviewShare\tools`。脚本将运行日志和共享凭据写在当前用户的本地应用数据目录。[localhost.run 说明](https://localhost.run/docs/) · [Caddy 发行版](https://github.com/caddyserver/caddy/releases)

## 换一台电脑或移动文件夹

复制源码、配置、`web` 与 `data` 等项目文件到新位置，排除原机器的 `.venv` 和缓存。安装 64 位 Python 3.11，在项目根目录执行以下命令。本版锁文件在 Windows x64 / Python 3.11.16 上验证。若使用 uv 管理解释器，可将首行换为 `uv venv --seed --python 3.11 .venv`。

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.lock.txt
.\.venv\Scripts\python.exe -m pip check
.\.venv\Scripts\python.exe app.py
```

## 首次演示

1. 首页选择“样例-01 断路”。使用默认配置新建任务，在列表点击 `C0004`，切换“仅缺铜”，对照同一位置的模板与配准图。选择“确认”及“断路”，填写备注后保存。
2. 点击“人工补框 B”，在图上拖动矩形，选择类型并提交。刷新任务页可恢复两类记录。“导出 CSV”会下载当前有效候选，包含待复核、已确认和已驳回的行。
3. “样例-07 零候选”仍可对照双图、手工补框。“样例-08 错配图对”和“样例-09 大幅偏移”会显示配准失败原因，提示重新选择图对。
4. 本版附一份用真实页面保存的演示任务，包含原图、配准产物、复核结论和导出记录。服务启动后可直接打开；首次打开会将任务加入本浏览器的最近任务列表。[已保存的演示任务](http://127.0.0.1:8000/?task=T20261219-104604-cbeb4c) · [示例 CSV](data/tasks/T20261219-104604-cbeb4c/exports/review_20261219-104605.csv)

## 项目结构

| 目录或入口 | 用途 |
|---|---|
| `app.py`、`pcbapp/` | 单进程本机服务、13 个 API、任务存储、CSV 和复筛编排 |
| `pcbvision/`、`config/default.toml` | 网页和离线评测共用的配准、差分、定位及校准算法 |
| `pcbdata/`、`evaluate.py`、`scripts/` | 数据集适配、离线评测、样例构建和开发用 Mock |
| `web/` | HTML、CSS 与原生 JavaScript，无前端构建步骤 |
| `data/samples/`、`data/eval/` | 10 个开发集演示样例、历版实测结果和逐图明细 |
| `data/tasks/<task_id>/` | 原图、检测产物、任务 JSON、审计日志、导出文件 |
| `tests/`、`docs/` | 自动化测试、使用手册、接口、数据说明和评测报告 |

## 运行测试与离线评测

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

完整数据集单独放置，仅离线评测需要。将 `DEEPPCB_ROOT` 设为含 `PCBData` 的 DeepPCB 根目录，下面的命令在开发集上检查 10 对图，并写入新的报告。

```powershell
$env:DEEPPCB_ROOT = "D:\datasets\DeepPCB"
.\.venv\Scripts\python.exe evaluate.py --split dev --limit 10 --out data/eval/dev_smoke.json
```

默认配置针对 DeepPCB 的暗铜成像。在官方测试集 500 对图上，IoU ≥ 0.5 的召回率为 **93.34%**，精确率为 **93.25%**，每图平均误报 **0.424**。首页的“附加孤立微点提示”可检查平坦区 1–4 像素的局部变化，正式测试采用默认关闭状态。样例来自 DeepPCB，限课程研究使用。[本轮修改与对照](修改日志.md) · [测试报告](data/eval/test_register_v2.md) · [数据来源与许可](docs/DATA_NOTES.md)

[操作手册](docs/操作手册.md) · [API 速查](docs/API.md) · [修改日志](修改日志.md) · [项目构建日志](项目构建日志.md)
