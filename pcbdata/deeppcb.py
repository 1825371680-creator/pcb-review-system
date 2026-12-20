"""DeepPCB 适配器。

本模块的全部解析规则来自对仓库内 DeepPCB 副本的实测（见
``docs/DATA_NOTES.md``）：

* 模板图：``<base>_temp.<ext>``；待检图：``<base>_test.<ext>``（若不存在，
  再尝试 ``<base>.<ext>``）。官方列表里写的是后者，但实际文件通常带
  ``_test`` 后缀，因此这里按 base 名做兼容查找。
* 标注文件：``<base>.txt``，通常位于与图对目录同级的 ``*_not`` 目录，
  格式为 **空格分隔** 的五列 ``x1 y1 x2 y2 type``。
* 标注坐标的 x2/y2 是 **闭区间** 的右下角像素（标注工具用
  ``min(..., width - 1)`` 截断），本模块统一转换为架构书要求的半开区间：
  ``x2 += 1, y2 += 1``。
* 类别编号：README 原文 ``1-open, 2-short, 3-mousebite, 4-spur,
  5-copper, 6-pin-hole``；内部名称使用下划线形式 ``pin_hole``。
* 划分列表：``PCBData/trainval.txt`` 与 ``PCBData/test.txt``，每行两个
  路径，第一列是待检图（部分行缺少 ``_test`` 后缀），第二列是标注。
  ``splits.py`` 负责按 base 名匹配。
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

DEFECT_TYPES = {
    1: "open",
    2: "short",
    3: "mousebite",
    4: "spur",
    5: "copper",
    6: "pin_hole",
}

POLARITY_GROUP = {
    "open": "missing",
    "mousebite": "missing",
    "pin_hole": "missing",
    "short": "extra",
    "spur": "extra",
    "copper": "extra",
}

ALLOWED_IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".bmp", ".tif", ".tiff"}
SPLIT_LIST_NAMES = {"trainval.txt", "test.txt"}


class DeepPCBError(ValueError):
    """数据集根目录不存在、结构无法识别或参数非法。"""


def _resolve_pcbdata_root(root: str | Path) -> Path:
    root = Path(root)
    if not root.exists():
        raise DeepPCBError(f"数据集根目录不存在：{root}")
    if not root.is_dir():
        raise DeepPCBError(f"数据集根路径不是目录：{root}")
    # 标准布局是 <root>/PCBData；也允许直接把 PCBData 传进来。
    if (root / "PCBData").is_dir():
        return root / "PCBData"
    if any(p.is_dir() and p.name.startswith("group") for p in root.iterdir()):
        return root
    raise DeepPCBError(
        f"无法识别 DeepPCB 目录结构：{root}（既没有 PCBData/，也没有 group* 目录）"
    )


@dataclass(frozen=True)
class GTBox:
    """一个真值框；坐标为模板图像素坐标系下的半开区间。"""

    x1: int
    y1: int
    x2: int
    y2: int
    type_id: int
    type_name: str

    @property
    def polarity_group(self) -> str:
        return POLARITY_GROUP.get(self.type_name, "unknown")


@dataclass(frozen=True)
class Pair:
    """一张待检图及其模板、真值和划分。"""

    pair_id: str
    template_path: Path
    test_path: Path
    gt: tuple[GTBox, ...]
    split: str = "unknown"


def _split_tokens(line: str) -> list[str]:
    """兼容空格、制表符与逗号分隔；实测文件是空格分隔。"""
    return [tok for tok in re.split(r"[\s,]+", line.strip()) if tok]


def _parse_gt_file(path: Path, warnings: list[str] | None = None) -> tuple[GTBox, ...]:
    """解析一个标注文件；坏行计入 warnings 并跳过，绝不静默吞掉。"""
    warnings = warnings if warnings is not None else []
    try:
        text = Path(path).read_text(encoding="utf-8-sig")
    except OSError as exc:
        warnings.append(f"GT_READ_FAILED: {path.name}: {exc}")
        return ()

    boxes: list[GTBox] = []
    for lineno, raw in enumerate(text.splitlines(), start=1):
        if not raw.strip():
            continue
        tokens = _split_tokens(raw)
        if len(tokens) != 5:
            warnings.append(
                f"INVALID_GT_LINE: {path.name}:{lineno}: 期望 5 列，实际 {len(tokens)} 列"
            )
            continue
        try:
            x1, y1, x2, y2, type_id = (int(tok) for tok in tokens)
        except ValueError:
            warnings.append(
                f"INVALID_GT_LINE: {path.name}:{lineno}: 坐标或类别不是整数"
            )
            continue
        if x1 >= x2 or y1 >= y2:
            warnings.append(
                f"INVALID_GT_LINE: {path.name}:{lineno}: 不满足 x1<x2 且 y1<y2"
            )
            continue
        if x1 < 0 or y1 < 0:
            warnings.append(
                f"INVALID_GT_LINE: {path.name}:{lineno}: 坐标为负"
            )
            continue
        type_name = DEFECT_TYPES.get(type_id, "unknown")
        if type_name == "unknown":
            warnings.append(
                f"UNKNOWN_GT_TYPE: {path.name}:{lineno}: type_id={type_id}"
            )
        # 实测标注的 x2/y2 是闭区间右下角像素；转换为半开区间。
        boxes.append(
            GTBox(
                x1=x1,
                y1=y1,
                x2=x2 + 1,
                y2=y2 + 1,
                type_id=type_id,
                type_name=type_name,
            )
        )
    return tuple(boxes)


def load_gt(path: str | Path) -> tuple[GTBox, ...]:
    """读取单个 DeepPCB 标注文件，返回半开区间的 GTBox 元组。

    最近一次调用的告警可通过 ``load_gt.last_warnings`` 读取。
    """
    warnings: list[str] = []
    boxes = _parse_gt_file(Path(path), warnings)
    load_gt.last_warnings = warnings
    return boxes


load_gt.last_warnings = []  # type: ignore[attr-defined]


def _collect_files(pcb_root: Path) -> tuple[dict[str, Path], dict[str, Path], dict[str, Path], list[str]]:
    """收集模板、待检、标注，并返回结构告警。"""
    warnings: list[str] = []
    templates: dict[str, Path] = {}
    named_tests: dict[str, Path] = {}
    bare_tests: dict[str, Path] = {}
    annotations: dict[str, Path] = {}

    for path in sorted(pcb_root.rglob("*")):
        if not path.is_file():
            continue
        suffix = path.suffix.lower()
        if suffix in ALLOWED_IMAGE_EXTENSIONS:
            stem = path.stem
            if stem.endswith("_temp"):
                base = stem[: -len("_temp")]
                if base in templates:
                    warnings.append(
                        f"DUPLICATE_TEMPLATE: {base}（{templates[base]} 与 {path}）"
                    )
                else:
                    templates[base] = path
            elif stem.endswith("_test"):
                base = stem[: -len("_test")]
                if base in named_tests:
                    warnings.append(
                        f"DUPLICATE_TEST: {base}（{named_tests[base]} 与 {path}）"
                    )
                else:
                    named_tests[base] = path
            else:
                base = stem
                if base in bare_tests:
                    warnings.append(
                        f"DUPLICATE_BARE_IMAGE: {base}（{bare_tests[base]} 与 {path}）"
                    )
                else:
                    bare_tests[base] = path
        elif suffix == ".txt" and path.name not in SPLIT_LIST_NAMES:
            base = path.stem
            if base in annotations:
                warnings.append(
                    f"DUPLICATE_ANNOTATION: {base}（{annotations[base]} 与 {path}）"
                )
            else:
                annotations[base] = path

    return templates, named_tests, bare_tests, annotations


def discover_pairs(root: str | Path) -> tuple[list[Pair], list[str], dict[str, int]]:
    """发现数据集中的图对，返回 ``(pairs, warnings, stats)``。

    ``stats`` 包含模板/待检/标注数量、只有模板/只有待检/仅有标注/裸图数量。
    用于 ``inspect_dataset.py`` 报告异常计数；不改变文件。
    """
    pcb_root = _resolve_pcbdata_root(root)
    templates, named_tests, bare_tests, annotations = _collect_files(pcb_root)
    warnings: list[str] = []

    images = sorted(
        {p for p in pcb_root.rglob("*") if p.is_file() and p.suffix.lower() in ALLOWED_IMAGE_EXTENSIONS}
    )
    tests = dict(named_tests)
    # 同名 _test 优先；仅当缺少 _test 时才使用无后缀图片。
    for base, path in bare_tests.items():
        if base in tests:
            warnings.append(
                f"AMBIGUOUS_TEST: {base} 同时存在带 _test 与不带后缀的图片，已使用带 _test 的版本"
            )
        elif base in templates:
            tests[base] = path
        else:
            warnings.append(f"ORPHAN_IMAGE: 未找到模板与标注，已忽略 {path}")
    for base in sorted(set(named_tests) - set(templates)):
        warnings.append(
            f"ORPHAN_TEST: 待检图 {base} 没有对应模板，已忽略 {named_tests[base]}"
        )
    for base in sorted(set(templates) - set(tests)):
        warnings.append(
            f"MISSING_TEST: 模板 {base} 没有对应待检图，已忽略 {templates[base]}"
        )

    pairs: list[Pair] = []
    for base in sorted(templates):
        test_path = tests.get(base)
        if test_path is None:
            continue
        ann_path = annotations.get(base)
        if ann_path is None:
            warnings.append(
                f"MISSING_ANNOTATION: 图对 {base} 没有标注文件，已忽略"
            )
            continue
        gt = _parse_gt_file(ann_path, warnings)
        pairs.append(
            Pair(
                pair_id=base,
                template_path=templates[base],
                test_path=test_path,
                gt=gt,
                split="unknown",
            )
        )

    # 仅用于异常统计的补充计数。
    all_test_bases = set(named_tests) | set(bare_tests)
    paired_paths = set(templates.values()) | set(named_tests.values()) | set(bare_tests.values())
    stats = {
        "templates": len(templates),
        "test_images": len(all_test_bases),
        "named_test_images": len(named_tests),
        "bare_test_images": len(bare_tests),
        "annotations": len(annotations),
        "image_files": len(images),
        "paired": len(pairs),
        "template_only": len(set(templates) - all_test_bases),
        "test_only": len(all_test_bases - set(templates)),
        "annotation_only": len(set(annotations) - set(templates)),
        "pairs_without_annotation": len(
            (set(templates) & all_test_bases) - set(annotations)
        ),
        "pairs_without_test": len(set(templates) - all_test_bases),
        "images_not_in_pair": len(set(images) - paired_paths),
    }
    return pairs, warnings, stats


def load_deeppcb(root: str | Path) -> list[Pair]:
    """解析整个 DeepPCB 数据集，返回按 ``pair_id`` 排序的 ``Pair`` 列表。

    只读不写，不复制图像。缺失图对、缺失标注、坏标注行、未知类别都会写入
    warnings，而不是静默跳过；最近一次调用的告警可通过
    ``load_deeppcb.last_warnings`` 读取。``split`` 字段在本函数中恒为
    ``"unknown"``，请随后调用 ``pcbdata.splits.assign_splits``。
    """
    pairs, warnings, _stats = discover_pairs(root)
    load_deeppcb.last_warnings = warnings
    return sorted(pairs, key=lambda pair: pair.pair_id)


load_deeppcb.last_warnings = []  # type: ignore[attr-defined]


def type_histogram(pairs: list[Pair]) -> dict[str, int]:
    """按类别名统计 GT 框数量（未知类别也统计）。"""
    counter: Counter[str] = Counter()
    for pair in pairs:
        counter.update(box.type_name for box in pair.gt)
    return dict(sorted(counter.items()))
