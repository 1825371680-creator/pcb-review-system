"""演示样例 ``index.json`` 的校验工具（成员 B）。

索引被成员 C 的 ``/api/samples`` 直接读取；这里只检查结构与安全约束，
不修改任何文件。
"""

from __future__ import annotations

from pathlib import Path

from .deeppcb import ALLOWED_IMAGE_EXTENSIONS

SAMPLE_CATEGORIES = {"defect", "zero", "regfail"}
SAMPLE_EXPECTED_STATUSES = {"ok", "no_candidate", "registration_failed"}
REQUIRED_SAMPLE_FIELDS = (
    "sample_id",
    "title",
    "category",
    "description",
    "attribution",
    "template",
    "test",
)


def validate_samples_index(index: dict, base_dir: str | Path) -> list[str]:
    """检查样例索引，返回中文错误列表；空列表表示通过。

    检查项：顶层结构与 sample 必填字段、sample_id 唯一性、title 长度、
    category 枚举、template/test 相对路径与白名单扩展名、文件存在性，
    以及可选的 expected_status / expected_reason。
    """
    errors: list[str] = []
    base = Path(base_dir)
    if not isinstance(index, dict):
        return ["索引顶层必须是 JSON 对象"]
    if not isinstance(index.get("samples"), list):
        return ["索引缺少 samples 列表"]
    if "schema_version" not in index:
        errors.append("索引缺少 schema_version")

    seen: set[str] = set()
    for pos, sample in enumerate(index["samples"]):
        where = f"samples[{pos}]"
        if not isinstance(sample, dict):
            errors.append(f"{where} 不是对象")
            continue
        for field in REQUIRED_SAMPLE_FIELDS:
            if field not in sample:
                errors.append(f"{where} 缺少字段 {field}")
        sid = sample.get("sample_id")
        if not isinstance(sid, str) or not sid.strip():
            errors.append(f"{where} 的 sample_id 必须是非空字符串")
        elif sid in seen:
            errors.append(f"{where} 的 sample_id 重复：{sid}")
        else:
            seen.add(sid)
            where = f"{where}({sid})"
        title = sample.get("title")
        if not isinstance(title, str) or not title.strip():
            errors.append(f"{where} 的 title 必须是非空字符串")
        elif len(title) > 30:
            errors.append(f"{where} 的 title 超过 30 字（实际 {len(title)}）")
        category = sample.get("category")
        if category not in SAMPLE_CATEGORIES:
            errors.append(f"{where} 的 category 非法：{category!r}")
        if not isinstance(sample.get("description"), str):
            errors.append(f"{where} 的 description 必须是字符串")
        if not isinstance(sample.get("attribution"), str):
            errors.append(f"{where} 的 attribution 必须是字符串")

        for field in ("template", "test"):
            rel = sample.get(field)
            if not isinstance(rel, str) or not rel.strip():
                errors.append(f"{where} 的 {field} 必须是非空相对路径字符串")
                continue
            rel_path = Path(rel)
            if rel_path.is_absolute() or ".." in rel_path.parts:
                errors.append(f"{where} 的 {field} 必须是索引目录下的相对路径：{rel}")
                continue
            ext = rel_path.suffix.lower()
            if ext not in ALLOWED_IMAGE_EXTENSIONS:
                errors.append(f"{where} 的 {field} 扩展名不在白名单：{rel}")
            if not (base / rel_path).is_file():
                errors.append(f"{where} 的 {field} 文件不存在：{rel}")

        if "expected_status" in sample and sample["expected_status"] not in SAMPLE_EXPECTED_STATUSES:
            errors.append(
                f"{where} 的 expected_status 非法：{sample['expected_status']!r}"
            )
        if "expected_reason" in sample and sample["expected_reason"] is not None:
            if not isinstance(sample["expected_reason"], str):
                errors.append(f"{where} 的 expected_reason 必须是字符串或 null")
    return errors
