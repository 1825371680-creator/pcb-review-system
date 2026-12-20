"""PCB 裸板外观缺陷筛查与复核系统 · 后端应用包（成员 C）。

分层依赖：api → tasks/calibration → storage/export/schemas。
pcbvision 只通过可注入的检测器适配器调用；导入本包不会导入 pcbvision。
"""

__version__ = "1.0.0"
