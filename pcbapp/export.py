"""复核清单 CSV 生成（架构书 6.6 节，UTF-8 BOM + CRLF + 16 列）。"""

from __future__ import annotations

import csv
import io
from typing import Any

CSV_HEADERS = (
    "任务编号", "模板图名", "待检图名", "候选编号", "来源", "复核状态",
    "缺陷类型", "坐标x1", "坐标y1", "坐标x2", "坐标y2", "极性",
    "置信分", "备注", "复核人", "复核时间",
)

SOURCE_CN = {"algorithm": "算法检测", "manual": "人工补录"}
STATUS_CN = {"pending": "待复核", "confirmed": "已确认", "rejected": "已驳回"}
DEFECT_CN = {
    "open": "断路", "short": "短路", "mousebite": "鼠咬", "spur": "毛刺",
    "copper": "余铜", "pin_hole": "针孔", "other": "其他",
}
POLARITY_CN = {
    "missing_copper": "缺铜", "extra_copper": "多余铜",
    "mixed": "混合", "unknown": "未判定",
}
FORMULA_PREFIXES = ("=", "+", "-", "@")


def safe_text(value: Any) -> str:
    """转为单元格文本，并以单引号中和电子表格公式前缀。"""
    if value is None:
        return ""
    text = str(value)
    if text.startswith(FORMULA_PREFIXES):
        return "'" + text
    return text


def build_csv(task: dict[str, Any]) -> bytes:
    """返回带 BOM 的 CSV 字节；不读写文件、不修改 task。"""
    images = task.get("images", {})
    buf = io.StringIO(newline="")
    writer = csv.writer(buf, lineterminator="\r\n")
    writer.writerow(list(CSV_HEADERS))
    active = [c for c in task.get("candidates", []) if c.get("active") is True]
    for cand in sorted(active, key=lambda c: str(c["id"])):
        review = cand.get("review") or {}
        status = review.get("status")
        # 仅已确认的候选项展示缺陷类型（其余业务层已置 null，这里再防御一次）。
        dtype = DEFECT_CN.get(review.get("defect_type"), "") if status == "confirmed" else ""
        feature_score = cand.get("score")
        score_text = f"{float(feature_score):.4f}" if feature_score is not None else ""
        bbox = cand.get("bbox") or {}
        row = [
            safe_text(task.get("task_id")),
            safe_text((images.get("template") or {}).get("filename")),
            safe_text((images.get("test") or {}).get("filename")),
            safe_text(cand.get("id")),
            safe_text(SOURCE_CN.get(cand.get("source"), cand.get("source"))),
            safe_text(STATUS_CN.get(status, status)),
            safe_text(dtype),
            int(bbox["x1"]),
            int(bbox["y1"]),
            int(bbox["x2"]),
            int(bbox["y2"]),
            safe_text(POLARITY_CN.get(cand.get("polarity"), cand.get("polarity"))),
            score_text,
            safe_text(review.get("note", "")),
            safe_text(review.get("reviewer", "")),
            safe_text(review.get("reviewed_at")),
        ]
        writer.writerow(row)
    return ("\ufeff" + buf.getvalue()).encode("utf-8")
