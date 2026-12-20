#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""实测 DeepPCB 数据集，并生成 docs/DATA_NOTES.md 的第 3–8 节。

用法（在仓库根目录执行）：

    python scripts/inspect_dataset.py --deeppcb-root <path>
    python scripts/inspect_dataset.py --deeppcb-root <path> --check-polarity \
        --write-notes docs/DATA_NOTES.md

退出码：0 成功；2 数据集根目录不存在/结构无法识别或参数错误。
"""

from __future__ import annotations

import argparse
import statistics
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import cv2  # noqa: E402
import numpy as np  # noqa: E402

from pcbdata import (  # noqa: E402
    POLARITY_GROUP,
    DeepPCBError,
    assign_splits,
    load_deeppcb,
)
from pcbdata.deeppcb import (  # noqa: E402
    _collect_files,
    _resolve_pcbdata_root,
    discover_pairs,
)
from pcbdata.splits import _find_list_files, split_source  # noqa: E402

IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".bmp", ".tif", ".tiff"}
TEXT_SUFFIXES = {".txt"}
TYPE_ORDER = ["open", "short", "mousebite", "spur", "copper", "pin_hole", "unknown"]
AUTO_BEGIN = "<!-- AUTO:BEGIN -->"
AUTO_END = "<!-- AUTO:END -->"


# ---------------------------------------------------------------------------
# 基本工具
# ---------------------------------------------------------------------------


def uniform_sample(items: list, k: int) -> list:
    """排序后等距抽样；k<=0 或 k>=len 时返回全部。"""
    if k <= 0 or k >= len(items):
        return list(items)
    n = len(items)
    return [items[min(n - 1, int(i * n / k))] for i in range(k)]


def decode_raw(path: Path) -> np.ndarray | None:
    """按字节读取并解码图像（不使用 cv2.imread，兼容中文路径）。"""
    try:
        data = path.read_bytes()
    except OSError:
        return None
    arr = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_UNCHANGED)
    return arr


def image_info(path: Path) -> dict:
    arr = decode_raw(path)
    if arr is None:
        return {"ok": False, "path": path}
    if arr.ndim == 2:
        channels = 1
    elif arr.ndim == 3:
        channels = int(arr.shape[2])
    else:
        channels = -1
    return {
        "ok": True,
        "path": path,
        "height": int(arr.shape[0]),
        "width": int(arr.shape[1]),
        "channels": channels,
        "dtype": str(arr.dtype),
    }


def make_tree_lines(root: Path, max_depth: int = 3, max_entries: int = 5) -> list[str]:
    """生成目录树（最多前 3 层，每目录最多 5 项）；不读取文件内容。"""
    lines: list[str] = []

    def walk(directory: Path, prefix: str, depth: int) -> None:
        try:
            entries = sorted(
                (p for p in directory.iterdir() if not p.name.startswith(".")),
                key=lambda p: (not p.is_dir(), p.name),
            )
        except OSError:
            return
        shown = entries[:max_entries]
        if depth >= max_depth:
            shown = []
        for i, entry in enumerate(shown):
            last = i == len(shown) - 1 and len(entries) <= max_entries
            connector = "└── " if last else "├── "
            lines.append(prefix + connector + entry.name + ("/" if entry.is_dir() else ""))
            if entry.is_dir():
                walk(entry, prefix + ("    " if last else "│   "), depth + 1)
        if len(entries) > max_entries:
            lines.append(prefix + f"└── …（其余 {len(entries) - max_entries} 项省略）")

    lines.append(f"{root.name}/")
    walk(root, "", 1)
    return lines


def _load_gray(path: Path) -> np.ndarray:
    """优先调用 pcbvision.load_image（与网页同路径）；不可用时临时本地解码。"""
    try:
        from pcbvision import load_image  # type: ignore
    except Exception:
        data = path.read_bytes()
        arr = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_GRAYSCALE)
        if arr is None:
            raise ValueError(f"无法解码图像：{path}")
        return arr
    return load_image(path)


# ---------------------------------------------------------------------------
# 实测主体
# ---------------------------------------------------------------------------


def collect_inspection(
    root: Path,
    sample: int = 50,
    check_polarity: bool = False,
    sample_polarity: int = 300,
) -> dict:
    pcb_root = _resolve_pcbdata_root(root)
    pairs, discovery_warnings, pair_stats = discover_pairs(root)
    split_pairs = assign_splits(pairs, root)
    split_counts = Counter(pair.split for pair in split_pairs)

    # 文件计数（整个数据集根目录 vs PCBData 内部）
    file_counts = Counter(p.suffix.lower() for p in root.rglob("*") if p.is_file())
    pcb_file_counts = Counter(p.suffix.lower() for p in pcb_root.rglob("*") if p.is_file())

    templates, named_tests, bare_tests, annotations = _collect_files(pcb_root)

    # 全量模板尺寸（同时用于标注越界判断）。只解码模板，待检尺寸用抽样。
    template_sizes = Counter()
    template_decode_failures = 0
    pair_sizes: dict[str, tuple[int, int]] = {}
    for pair in pairs:
        info = image_info(pair.template_path)
        if not info["ok"]:
            template_decode_failures += 1
            continue
        key = (info["height"], info["width"])
        template_sizes[key] += 1
        pair_sizes[pair.pair_id] = key

    # 全量图像通道/位深扫描（实测：并非所有图都是 2D 灰度）。
    all_channels = Counter()
    all_dtypes = Counter()
    rgb_identical_channels = 0
    rgb_different_channels = 0
    all_image_shapes = Counter()
    all_image_decode_failures = 0
    for path in sorted(
        p for p in pcb_root.rglob("*")
        if p.is_file() and p.suffix.lower() in IMAGE_SUFFIXES
    ):
        arr = decode_raw(path)
        if arr is None:
            all_image_decode_failures += 1
            continue
        if arr.ndim == 2:
            ch = 1
        elif arr.ndim == 3:
            ch = int(arr.shape[2])
            if ch == 3:
                if np.array_equal(arr[..., 0], arr[..., 1]) and np.array_equal(arr[..., 1], arr[..., 2]):
                    rgb_identical_channels += 1
                else:
                    rgb_different_channels += 1
        else:
            ch = -1
        all_channels[str(ch)] += 1
        all_dtypes[str(arr.dtype)] += 1
        all_image_shapes[(int(arr.shape[0]), int(arr.shape[1]))] += 1

    # 按 pair_id 排序后均匀抽检
    sorted_pairs = sorted(pairs, key=lambda pair: pair.pair_id)
    sample_pairs = uniform_sample(sorted_pairs, sample)
    sample_details: list[dict] = []
    for pair in sample_pairs:
        t_info = image_info(pair.template_path)
        p_info = image_info(pair.test_path)
        sample_details.append({"pair": pair, "template": t_info, "test": p_info})

    sample_equal_size = 0
    sample_channels = Counter()
    sample_dtypes = Counter()
    sample_template_sizes = Counter()
    for row in sample_details:
        t_info, p_info = row["template"], row["test"]
        if not t_info["ok"] or not p_info["ok"]:
            continue
        sample_channels[str(t_info["channels"])] += 1
        sample_channels[str(p_info["channels"])] += 1
        sample_dtypes[t_info["dtype"]] += 1
        sample_dtypes[p_info["dtype"]] += 1
        sample_template_sizes[(t_info["height"], t_info["width"])] += 1
        if (t_info["height"], t_info["width"]) == (p_info["height"], p_info["width"]):
            sample_equal_size += 1

    # 标注统计（原始行，便于发现非法行）
    ann_paths = {base: path for base, path in annotations.items() if base in templates}
    line_counts: list[int] = []
    empty_files = 0
    delimiter_counts = Counter()
    column_counts = Counter()
    raw_types: Counter[int] = Counter()
    x_order_ok = 0
    y_order_ok = 0
    coordinate_total = 0
    negative_coords = 0
    out_of_bounds = 0
    non_integer_values = 0
    parse_errors = 0
    first_lines: list[str] = []
    all_warnings: list[str] = list(discovery_warnings)

    for base in sorted(ann_paths):
        path = ann_paths[base]
        try:
            text = path.read_text(encoding="utf-8-sig")
        except OSError:
            all_warnings.append(f"ANNOTATION_READ_FAILED: {path.name}")
            continue
        raw_lines = [ln for ln in text.splitlines() if ln.strip()]
        line_counts.append(len(raw_lines))
        if not raw_lines:
            empty_files += 1
            continue
        if not first_lines:
            first_lines = raw_lines[:3]
        W, H = pair_sizes.get(base, (640, 640))[::-1]  # pair_sizes 存 (H, W)
        for raw in raw_lines:
            if "," in raw and not any(ch.isspace() for ch in raw):
                delimiter_counts["comma"] += 1
            elif "," in raw:
                delimiter_counts["mixed"] += 1
            else:
                delimiter_counts["whitespace"] += 1
            tokens = raw.replace(",", " ").split()
            column_counts[len(tokens)] += 1
            if len(tokens) != 5:
                parse_errors += 1
                continue
            try:
                x1, y1, x2, y2, type_id = (int(tok) for tok in tokens)
            except ValueError:
                non_integer_values += 1
                continue
            coordinate_total += 1
            raw_types[type_id] += 1
            if x1 < x2:
                x_order_ok += 1
            if y1 < y2:
                y_order_ok += 1
            if x1 < 0 or y1 < 0 or x2 < 0 or y2 < 0:
                negative_coords += 1
            if x2 >= W or y2 >= H or x1 >= W or y1 >= H:
                out_of_bounds += 1

    type_hist = Counter()
    per_image_defects: list[int] = []
    for pair in pairs:
        per_image_defects.append(len(pair.gt))
        type_hist.update(box.type_name for box in pair.gt)

    # 官方列表
    split_lists = _find_list_files(root)
    split_file_info: list[dict] = []
    if split_lists:
        for path, split in ((split_lists[0], "dev"), (split_lists[1], "test")):
            lines = [
                ln.strip()
                for ln in path.read_text(encoding="utf-8-sig").splitlines()
                if ln.strip()
            ]
            split_file_info.append(
                {
                    "name": path.name,
                    "split": split,
                    "line_count": len(lines),
                    "first_lines": lines[:3],
                }
            )
    split_info = {
        "exists": split_lists is not None,
        "source": split_source(),
        "is_official": bool(getattr(assign_splits, "is_official", False)),
        "files": split_file_info,
        "counts": dict(split_counts),
        "warnings": list(getattr(assign_splits, "last_warnings", [])),
    }

    polarity = None
    if check_polarity:
        all_boxes = [(pair, box) for pair in split_pairs if pair.split == "dev" for box in pair.gt]
        sampled_boxes = uniform_sample(all_boxes, sample_polarity)
        by_type: dict[str, dict] = {}
        gray_cache: dict[str, tuple[np.ndarray, np.ndarray]] = {}
        skipped = 0
        for pair, box in sampled_boxes:
            if box.type_name == "unknown":
                continue
            if pair.pair_id not in gray_cache:
                try:
                    gray_cache[pair.pair_id] = (
                        _load_gray(pair.template_path),
                        _load_gray(pair.test_path),
                    )
                except Exception as exc:  # noqa: BLE001
                    all_warnings.append(f"POLARITY_READ_FAILED: {pair.pair_id}: {exc}")
                    skipped += 1
                    continue
            template, test = gray_cache[pair.pair_id]
            h, w = template.shape[:2]
            x1, y1 = max(0, box.x1), max(0, box.y1)
            x2, y2 = min(w, box.x2), min(h, box.y2)
            if x1 >= x2 or y1 >= y2:
                skipped += 1
                continue
            diff = test[y1:y2, x1:x2].astype(np.float32) - template[y1:y2, x1:x2].astype(np.float32)
            mean = float(diff.mean())
            rec = by_type.setdefault(
                box.type_name,
                {"n": 0, "pos5": 0, "neg5": 0, "neutral": 0, "means": []},
            )
            rec["n"] += 1
            rec["means"].append(mean)
            if mean > 5.0:
                rec["pos5"] += 1
            elif mean < -5.0:
                rec["neg5"] += 1
            else:
                rec["neutral"] += 1

        expected = {"missing": "negative", "extra": "positive"}
        summary = []
        for type_name in TYPE_ORDER:
            rec = by_type.get(type_name)
            if not rec:
                continue
            group = POLARITY_GROUP.get(type_name, "unknown")
            expect = expected.get(group, "?")
            consistent = rec["neg5"] if expect == "negative" else rec["pos5"] if expect == "positive" else 0
            summary.append(
                {
                    "type": type_name,
                    "polarity_group": group,
                    "n": rec["n"],
                    "pos5": rec["pos5"],
                    "neg5": rec["neg5"],
                    "neutral": rec["neutral"],
                    "pos_ratio": rec["pos5"] / rec["n"],
                    "neg_ratio": rec["neg5"] / rec["n"],
                    "neutral_ratio": rec["neutral"] / rec["n"],
                    "expected_sign": expect,
                    "expected_ratio": consistent / rec["n"],
                    "mean_of_means": float(np.mean(rec["means"])),
                }
            )
        # 极性方向总体判断：missing 类多数为负、extra 类多数为正 → copper_is_bright=True
        missing_neg = sum(r["neg5"] for r in summary if r["polarity_group"] == "missing")
        missing_pos = sum(r["pos5"] for r in summary if r["polarity_group"] == "missing")
        extra_pos = sum(r["pos5"] for r in summary if r["polarity_group"] == "extra")
        extra_neg = sum(r["neg5"] for r in summary if r["polarity_group"] == "extra")
        if missing_neg > missing_pos and extra_pos > extra_neg:
            suggestion = True
            reason = "missing 类框内 mean(test-template) 多数为负，extra 类多数为正"
        elif missing_pos > missing_neg and extra_neg > extra_pos:
            suggestion = False
            reason = "missing 类框内 mean(test-template) 多数为正，extra 类多数为负"
        else:
            suggestion = None
            reason = "两类方向不一致，无法仅凭本数据确定 copper_is_bright"
        polarity = {
            "sampled_boxes": len(sampled_boxes),
            "evaluated_boxes": sum(r["n"] for r in summary),
            "skipped": skipped,
            "by_type": summary,
            "suggestion_copper_is_bright": suggestion,
            "suggestion_reason": reason,
            "missing_neg": missing_neg,
            "missing_pos": missing_pos,
            "extra_pos": extra_pos,
            "extra_neg": extra_neg,
        }

    return {
        "root": root,
        "pcb_root": pcb_root,
        "pairs": pairs,
        "discover_stats": pair_stats,
        "discovery_warnings": discovery_warnings,
        "warnings": all_warnings,
        "file_counts": dict(file_counts),
        "pcb_file_counts": dict(pcb_file_counts),
        "template_sizes": dict(template_sizes),
        "template_decode_failures": template_decode_failures,
        "all_channels": dict(all_channels),
        "all_dtypes": dict(all_dtypes),
        "all_image_shapes": dict(all_image_shapes),
        "all_image_decode_failures": all_image_decode_failures,
        "rgb_identical_channels": rgb_identical_channels,
        "rgb_different_channels": rgb_different_channels,
        "sample_pairs": len(sample_pairs),
        "sample_equal_size": sample_equal_size,
        "sample_channels": dict(sample_channels),
        "sample_dtypes": dict(sample_dtypes),
        "sample_template_sizes": dict(sample_template_sizes),
        "annotation_files": len(ann_paths),
        "empty_annotation_files": empty_files,
        "line_counts": line_counts,
        "delimiter_counts": dict(delimiter_counts),
        "column_counts": dict(column_counts),
        "raw_types": dict(raw_types),
        "coordinate_total": coordinate_total,
        "x_order_ok": x_order_ok,
        "y_order_ok": y_order_ok,
        "negative_coords": negative_coords,
        "out_of_bounds": out_of_bounds,
        "non_integer_values": non_integer_values,
        "parse_errors": parse_errors,
        "first_lines": first_lines,
        "type_hist": dict(type_hist),
        "per_image_defects": per_image_defects,
        "split_info": split_info,
        "polarity": polarity,
        "tree": make_tree_lines(root),
        "has_readme": (root / "README.md").is_file(),
    }


# ---------------------------------------------------------------------------
# 打印与写笔记
# ---------------------------------------------------------------------------


def _size_text(counter: dict) -> str:
    return "、".join(
        f"{h}×{w}: {n} 张" for (h, w), n in sorted(counter.items(), key=lambda kv: (-kv[1], kv[0]))
    )


def print_summary(data: dict) -> None:
    print("=" * 72)
    print("DeepPCB 实测摘要")
    print("=" * 72)
    print("[目录树（前 3 层，每目录最多 5 项）]")
    print("\n".join(data["tree"]))
    print("\n[文件计数（整个数据集根目录）]")
    for suffix in [".jpg", ".jpeg", ".png", ".txt"]:
        print(f"  {suffix}: {data['file_counts'].get(suffix, 0)}")
    print("[文件计数（PCBData/）]")
    for suffix in [".jpg", ".jpeg", ".png", ".txt"]:
        print(f"  {suffix}: {data['pcb_file_counts'].get(suffix, 0)}")

    stats = data["discover_stats"]
    print("\n[图对识别]")
    print(f"  模板图（*_temp）：{stats['templates']}")
    print(f"  待检图（*_test 或无后缀）：{stats['test_images']}（_test {stats['named_test_images']}，无后缀 {stats['bare_test_images']}）")
    print(f"  标注文件：{stats['annotations']}")
    print(f"  完整图对（模板+待检+标注）：{stats['paired']}")
    print(f"  只有模板：{stats['template_only']}；只有待检：{stats['test_only']}；仅有标注：{stats['annotation_only']}")
    print(f"  图对缺标注：{stats['pairs_without_annotation']}；缺待检：{stats['pairs_without_test']}；未进入图对的图像：{stats['images_not_in_pair']}")

    print("\n[图像属性]")
    print(f"  全部模板解码失败：{data['template_decode_failures']}")
    print(f"  模板尺寸分布（全量 {sum(data['template_sizes'].values())} 张）：{_size_text(data['template_sizes'])}")
    print(f"  全量图像尺寸分布：{_size_text(data['all_image_shapes'])}；解码失败：{data['all_image_decode_failures']}")
    print(f"  全量通道数：{data['all_channels']}（1=单通道，3=三通道；三通道中三通道完全相同 {data['rgb_identical_channels']} 张，通道有差异 {data['rgb_different_channels']} 张）")
    print(f"  全量 dtype：{data['all_dtypes']}")
    print(f"  抽样 {data['sample_pairs']} 对：模板/待检同尺寸 {data['sample_equal_size']}/{data['sample_pairs']}")
    print(f"  抽检通道数：{data['sample_channels']}")
    print(f"  抽检 dtype：{data['sample_dtypes']}")
    print(f"  抽检模板尺寸：{_size_text(data['sample_template_sizes'])}")

    print("\n[标注]")
    print(f"  标注文件：{data['annotation_files']}；空文件：{data['empty_annotation_files']}")
    lc = data["line_counts"]
    print(f"  每文件行数：min={min(lc) if lc else 0}, median={statistics.median(lc) if lc else 0}, max={max(lc) if lc else 0}, mean={statistics.mean(lc) if lc else 0:.2f}")
    print(f"  分隔符判定：{data['delimiter_counts']}")
    print(f"  列数分布：{data['column_counts']}")
    print(f"  x1<x2 比例：{data['x_order_ok']}/{data['coordinate_total']}；y1<y2 比例：{data['y_order_ok']}/{data['coordinate_total']}")
    print(f"  负坐标：{data['negative_coords']}；越界：{data['out_of_bounds']}；非整数：{data['non_integer_values']}；坏行/列数错误：{data['parse_errors']}")
    print(f"  原始 type_id 集合：{sorted(data['raw_types'])}")
    print(f"  首 3 行原文：{data['first_lines']}")
    print(f"  类型直方图（有效 GT）：{data['type_hist']}")
    pi = data["per_image_defects"]
    if pi:
        print(f"  每图缺陷数：min={min(pi)}, median={statistics.median(pi)}, max={max(pi)}, mean={statistics.mean(pi):.2f}")

    si = data["split_info"]
    print("\n[划分]")
    print(f"  官方列表存在：{si['exists']}；来源：{si['source']}；is_official={si['is_official']}")
    for f in si["files"]:
        print(f"  {f['name']}: {f['line_count']} 行；首 3 行：{f['first_lines']}")
    print(f"  划分计数：{si['counts']}")
    if si["warnings"]:
        print(f"  划分告警：{si['warnings']}")

    if data["polarity"]:
        p = data["polarity"]
        print("\n[极性验证]")
        print(f"  抽样 GT 框：{p['sampled_boxes']}；有效计算：{p['evaluated_boxes']}；跳过：{p['skipped']}")
        for row in p["by_type"]:
            print(
                f"  {row['type']:<9} n={row['n']:<5} mean>+5={row['pos_ratio']*100:.1f}% "
                f"mean<-5={row['neg_ratio']*100:.1f}% neutral={row['neutral_ratio']*100:.1f}% "
                f"预期方向={row['expected_sign']} 一致率={row['expected_ratio']*100:.1f}%"
            )
        print(f"  copper_is_bright 建议：{p['suggestion_copper_is_bright']}（{p['suggestion_reason']}）")
    else:
        print("\n[极性验证] 未执行（加 --check-polarity）")
    print("\n[告警]")
    if data["warnings"]:
        for w in data["warnings"][:50]:
            print("  -", w)
        if len(data["warnings"]) > 50:
            print(f"  …其余 {len(data['warnings']) - 50} 条省略")
    else:
        print("  无")
    print("=" * 72)


def render_notes_section(data: dict) -> str:
    """生成第 3–8 节的 Markdown（AUTO 区块内部内容）。"""
    root = data["root"]
    stats = data["discover_stats"]
    lines: list[str] = []
    lines.append("## 3. 目录布局（实测）")
    lines.append("")
    lines.append(f"数据集根目录：`{root.name}/`（由 `inspect_dataset.py` 读取，文档不记录本机绝对路径）。")
    lines.append("")
    lines.append("```text")
    lines.extend(data["tree"])
    lines.append("```")
    lines.append("")
    lines.append(
        f"- 整个根目录文件计数："
        + "，".join(
            f"`{s}` {data['file_counts'].get(s, 0)}" for s in [".jpg", ".jpeg", ".png", ".txt"]
        )
        + "。"
    )
    lines.append(
        f"- `PCBData/` 内文件计数："
        + "，".join(
            f"`{s}` {data['pcb_file_counts'].get(s, 0)}" for s in [".jpg", ".jpeg", ".png", ".txt"]
        )
        + "。"
    )
    lines.append(
        f"- 模板图 {stats['templates']} 张、待检图 {stats['test_images']} 张、标注 {stats['annotations']} 个；"
        f"完整图对 **{stats['paired']}** 对。少量异常计数：只有模板 {stats['template_only']}、只有待检 {stats['test_only']}、"
        f"仅有标注 {stats['annotation_only']}、图对缺标注 {stats['pairs_without_annotation']}。"
    )
    lines.append("")

    lines.append("## 4. 图像属性（实测）")
    lines.append("")
    lines.append(f"- 模板图全量 {sum(data['template_sizes'].values())} 张的尺寸分布：{_size_text(data['template_sizes'])}。")
    lines.append(f"- 全量图像（{sum(data['all_image_shapes'].values())} 张）尺寸分布：{_size_text(data['all_image_shapes'])}；解码失败 {data['all_image_decode_failures']} 张。")
    lines.append(
        f"- 全量通道数：`{data['all_channels']}`（“1” 为 2D 灰度，“3” 为 3 通道）；dtype：`{data['all_dtypes']}`。"
        f"3 通道图中 **{data['rgb_identical_channels']} 张三通道完全相同、{data['rgb_different_channels']} 张通道有差异**。"
    )
    lines.append(
        f"- 均匀抽样 {data['sample_pairs']} 对：模板/待检尺寸一致 {data['sample_equal_size']}/{data['sample_pairs']}；"
        f"抽样视图（2D 记 1 通道）通道数 `{data['sample_channels']}`。"
    )
    lines.append(f"- 抽样模板尺寸：{_size_text(data['sample_template_sizes'])}。")
    lines.append("")

    lines.append("## 5. 标注格式（实测）")
    lines.append("")
    lines.append(
        f"- 标注文件 {data['annotation_files']} 个，空文件 {data['empty_annotation_files']} 个；"
        f"每文件行数 min/median/max/mean = {min(data['line_counts']) if data['line_counts'] else 0}/"
        f"{statistics.median(data['line_counts']) if data['line_counts'] else 0}/"
        f"{max(data['line_counts']) if data['line_counts'] else 0}/"
        f"{statistics.mean(data['line_counts']) if data['line_counts'] else 0:.2f}。"
    )
    lines.append(f"- 分隔符判定（逐行计数）：`{data['delimiter_counts']}`；列数分布：`{data['column_counts']}`。")
    lines.append(f"- 每行列数应为 5；坐标与类别均为整数（非整数计数 {data['non_integer_values']}）。")
    lines.append(f"- x1<x2 比例 {data['x_order_ok']}/{data['coordinate_total']}；y1<y2 比例 {data['y_order_ok']}/{data['coordinate_total']}；负坐标 {data['negative_coords']}；越界 {data['out_of_bounds']}；坏行/列数错误 {data['parse_errors']}。")
    lines.append(f"- 原始 type_id 集合：`{sorted(data['raw_types'])}`；类别名映射依据：仓库 `README.md` 原文 “0-background (not used), 1-open, 2-short, 3-mousebite, 4-spur, 5-copper, 6-pin-hole”；标注工具 `tools/PCBAnnotationTool/mainwindow.cpp` 按整数 `type_` 写入。")
    lines.append("- 首 3 行原文：")
    lines.append("")
    lines.append("```text")
    lines.extend(data["first_lines"])
    lines.append("```")
    lines.append("")
    lines.append("- 坐标语义：实测标注的 `x2`/`y2` 为**闭区间**右下角（标注工具把坐标截断到 `width-1`）；`pcbdata.GTBox` 已统一 `x2+1, y2+1` 转为半开区间。")
    lines.append("")

    lines.append("## 6. 统计（实测）")
    lines.append("")
    lines.append(f"- 列表内完整图对数量：{data['discover_stats']['paired']}。")
    lines.append(f"- 类别直方图：`{data['type_hist']}`。")
    pi = data["per_image_defects"]
    if pi:
        lines.append(f"- 每图缺陷数：min={min(pi)}，median={statistics.median(pi)}，max={max(pi)}，mean={statistics.mean(pi):.2f}。")
    lines.append(f"- 空标注文件数量：{data['empty_annotation_files']}。")
    lines.append("")

    lines.append("## 7. 划分（实测）")
    lines.append("")
    si = data["split_info"]
    lines.append(f"- 官方列表存在：{'是' if si['exists'] else '否'}；来源：`{si['source']}`；`is_official={si['is_official']}`。")
    for f in si["files"]:
        lines.append(f"- `{f['name']}`：{f['line_count']} 行。前 3 行：")
        lines.append("")
        lines.append("```text")
        lines.extend(f["first_lines"])
        lines.append("```")
        lines.append("")
    lines.append(f"- 划分计数：`{si['counts']}`（官方列表存在且可解析时以列表为准）。")
    lines.append("")

    lines.append("## 8. 极性映射验证（实测）")
    lines.append("")
    p = data["polarity"]
    if p is None:
        lines.append("- 本次 inspect 未加 `--check-polarity`，未计算极性；在正式评估前需执行一次带该选项的实测。")
    else:
        lines.append(f"- 开发集 GT 框 {p['sampled_boxes']} 个，有效计算 {p['evaluated_boxes']} 个，跳过 {p['skipped']} 个。")
        lines.append("")
        lines.append("| 类型 | 极性组 | 框数 | mean>+5 | mean<-5 | neutral | 铜亮假设下的预期符号 | 与铜亮假设一致率 |")
        lines.append("|---|---|---:|---:|---:|---:|---|---:|")
        for row in p["by_type"]:
            lines.append(
                f"| {row['type']} | {row['polarity_group']} | {row['n']} | "
                f"{row['pos_ratio']*100:.1f}% | {row['neg_ratio']*100:.1f}% | {row['neutral_ratio']*100:.1f}% | "
                f"{row['expected_sign']} | {row['expected_ratio']*100:.1f}% |"
            )
        lines.append("")
        lines.append(f"- `copper_is_bright` 建议：`{p['suggestion_copper_is_bright']}`（{p['suggestion_reason']}）。")
        lines.append(f"- 计数核对：missing 类负向 {p['missing_neg']} / 正向 {p['missing_pos']}；extra 类正向 {p['extra_pos']} / 负向 {p['extra_neg']}。")
        if p["suggestion_copper_is_bright"] is True:
            lines.append("- 结论：按架构书 9.2 的“多数符号与预期一致”判断，极性组映射与 `copper_is_bright=true` 均与实测一致。")
        elif p["suggestion_copper_is_bright"] is False:
            lines.append(
                "- 结论：按架构书 9.2 的极性组映射、但采用 `copper_is_bright=true` 时，实测符号方向整体相反；"
                "因此**极性组映射保持不变**，而 `copper_is_bright` 应为 `false`（DeepPCB 中铜呈暗色）。集成版的默认配置已采用该方向。"
            )
        else:
            lines.append("- 结论：符号分布不足以确认方向，需扩大抽样并人工检查，当前不修改假设。")
    lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def write_notes(path: str | Path, data: dict) -> None:
    path = Path(path)
    section = render_notes_section(data)
    template = f"""# DeepPCB 数据集实测笔记
> 本文件是项目内关于数据集的唯一事实来源。任何代码不得依赖本文件之外的“记忆”。

## 1. 来源与许可
（由成员 B 根据实际下载来源、日期与 README 原文补全；不得编造。）

## 2. 原始说明摘录
（由成员 B 根据 README / 标注说明原文补全，注明是原文还是转述。）

{AUTO_BEGIN}
{section}{AUTO_END}

## 9. 与架构书假设的差异
（由成员 B 根据实测结果补全。）

## 10. 演示样例来源清单
（由 `scripts/build_demo_set.py` 生成样例后补全。）
"""
    if path.is_file():
        text = path.read_text(encoding="utf-8")
        if AUTO_BEGIN not in text or AUTO_END not in text:
            raise DeepPCBError(
                f"{path} 中找不到 {AUTO_BEGIN} / {AUTO_END} 标记，无法安全覆盖第 3–8 节"
            )
        before, rest = text.split(AUTO_BEGIN, 1)
        _old, after = rest.split(AUTO_END, 1)
        new_text = f"{before}{AUTO_BEGIN}\n{section}{AUTO_END}{after}"
    else:
        path.parent.mkdir(parents=True, exist_ok=True)
        new_text = template
    path.write_text(new_text, encoding="utf-8")
    print(f"已写入实测内容：{path}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="实测 DeepPCB 数据集并生成 DATA_NOTES 第 3–8 节")
    parser.add_argument("--deeppcb-root", default=None, help="DeepPCB 根目录（也可用环境变量 DEEPPCB_ROOT）")
    parser.add_argument("--check-polarity", action="store_true", help="计算 GT 框内 signed 均值并验证极性映射")
    parser.add_argument("--write-notes", default=None, help="更新 DATA_NOTES.md 的 AUTO 区块")
    parser.add_argument("--sample", type=int, default=50, help="抽检图对数（默认 50，<=0 表示全部）")
    parser.add_argument("--sample-polarity", type=int, default=300, help="极性验证抽样 GT 框数（默认 300，<=0 表示全部）")
    args = parser.parse_args(argv)

    root_value = args.deeppcb_root
    if not root_value:
        import os

        root_value = os.environ.get("DEEPPCB_ROOT")
    if not root_value:
        print("错误：必须通过 --deeppcb-root 或环境变量 DEEPPCB_ROOT 指定 DeepPCB 根目录", file=sys.stderr)
        return 2
    root = Path(root_value)
    try:
        data = collect_inspection(
            root,
            sample=args.sample,
            check_polarity=args.check_polarity,
            sample_polarity=args.sample_polarity,
        )
    except DeepPCBError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2
    print_summary(data)
    if args.write_notes:
        try:
            write_notes(args.write_notes, data)
        except DeepPCBError as exc:
            print(f"错误：{exc}", file=sys.stderr)
            return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
