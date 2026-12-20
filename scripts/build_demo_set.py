#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""从 DeepPCB dev 集生成 data/samples/ 演示样例。

用法：

    python scripts/build_demo_set.py --deeppcb-root <path> \
        --out data/samples --force

每个样例都用 ``pcbvision.detect_pair`` 实测验证，验证不过的候选会被跳过。
退出码：0 成功；2 数据集/参数错误或凑不齐必需的 9 个样例。
"""

from __future__ import annotations

import argparse
import copy
import json
import shutil
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import cv2  # noqa: E402
import numpy as np  # noqa: E402

from evaluate import match  # noqa: E402
from pcbdata import (  # noqa: E402
    POLARITY_GROUP,
    DeepPCBError,
    assign_splits,
    load_deeppcb,
    shift_image,
)
from pcbdata.samples import validate_samples_index  # noqa: E402
from pcbvision import DetectConfig, detect_pair, load_image  # noqa: E402

TYPE_CN = {
    "open": "断路",
    "short": "短路",
    "mousebite": "鼠咬",
    "spur": "毛刺",
    "copper": "余铜",
    "pin_hole": "针孔",
    "other": "其他",
}
POLARITY_CN = {
    "missing_copper": "缺铜",
    "extra_copper": "多余铜",
    "mixed": "混合",
    "unknown": "未判定",
}
SAMPLE_TITLES = {
    "s01": "样例-01 断路",
    "s02": "样例-02 短路",
    "s03": "样例-03 鼠咬/针孔",
    "s04": "样例-04 毛刺/余铜",
    "s05": "样例-05 多缺陷",
    "s06": "样例-06 混合极性",
    "s07": "样例-07 零候选",
    "s08": "样例-08 错配图对",
    "s09": "样例-09 大幅偏移",
    "s10": "样例-10 漏检补框",
}


def _write_image(path: Path, image: np.ndarray) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    ext = path.suffix.lower()
    ok, buf = cv2.imencode(ext, image)
    if not ok:
        raise DeepPCBError(f"无法编码样例图像：{path}")
    buf.tofile(str(path))


def _copy_file(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(src, dst)


def _matched_info(pair, result, tau: float) -> tuple[dict[int, int], set[str], set[str]]:
    gts = [(g.x1, g.y1, g.x2, g.y2) for g in pair.gt]
    cands = [tuple(c.bbox) for c in result.candidates]
    pairs = match(cands, gts, tau) if result.candidates else []
    matched: dict[int, int] = {ci: gi for ci, gi in pairs}
    matched_types = {pair.gt[gi].type_name for ci, gi in pairs}
    unmatched_gt_idx = set(range(len(pair.gt))) - {gi for _ci, gi in pairs}
    return matched, matched_types, {str(i) for i in unmatched_gt_idx}


def _scan_defect_slots(pairs, cfg: DetectConfig, tau: float, quiet: bool = False):
    """扫描 dev 集，为 s01–s06 和可选的 s10 找到满足条件的图对。"""
    slots: dict[str, dict] = {}
    required = ["s01", "s02", "s03", "s04", "s05", "s06"]
    for idx, pair in enumerate(pairs):
        if all(k in slots for k in required) and "s10" in slots:
            break
        template = load_image(pair.template_path)
        test = load_image(pair.test_path)
        result = detect_pair(template, test, cfg)
        if result.status != "ok":
            continue
        _matched, matched_types, unmatched = _matched_info(pair, result, tau)
        if not matched_types:
            continue
        if "s01" not in slots and "open" in matched_types:
            slots["s01"] = {"pair": pair, "matched_types": matched_types}
        if "s02" not in slots and "short" in matched_types:
            slots["s02"] = {"pair": pair, "matched_types": matched_types}
        if "s03" not in slots and ({"mousebite", "pin_hole"} & matched_types):
            slots["s03"] = {"pair": pair, "matched_types": matched_types}
        if "s04" not in slots and ({"spur", "copper"} & matched_types):
            slots["s04"] = {"pair": pair, "matched_types": matched_types}
        if "s05" not in slots and len(pair.gt) >= 8:
            slots["s05"] = {"pair": pair, "matched_types": matched_types}
        groups = {POLARITY_GROUP.get(g.type_name, "unknown") for g in pair.gt}
        if "s06" not in slots and {"missing", "extra"} <= groups:
            slots["s06"] = {"pair": pair, "matched_types": matched_types}
        if "s10" not in slots and unmatched:
            # 优先选“有匹配候选但仍有漏检 GT”的图对，便于演示补框。
            smallest = min(
                (pair.gt[int(i)] for i in unmatched),
                key=lambda g: (g.x2 - g.x1) * (g.y2 - g.y1),
            )
            slots["s10"] = {
                "pair": pair,
                "matched_types": matched_types,
                "missed_gt": smallest,
            }
        if not quiet and ((idx + 1) % 100 == 0):
            print(f"  [样例扫描] {idx + 1}/{len(pairs)} 对", flush=True)
    return slots


def _find_mismatch(pairs, cfg: DetectConfig, tau: float, quiet: bool = False):
    """在确定性小池中按平均像素差挑“差异最大”且确实配准失败的错配图对。"""
    ordered = sorted(pairs, key=lambda p: p.pair_id)
    pool_size = min(24, len(ordered))
    if pool_size < 2:
        return None
    step = max(1, len(ordered) // pool_size)
    pool = ordered[::step][:pool_size]
    templates = {}
    tests = {}
    for p in pool:
        templates[p.pair_id] = load_image(p.template_path)
        tests[p.pair_id] = load_image(p.test_path)
    scored = []
    for a in pool:
        ta = templates[a.pair_id].astype(np.int16)
        for b in pool:
            if a.pair_id == b.pair_id:
                continue
            tb = tests[b.pair_id].astype(np.int16)
            score = float(np.mean(np.abs(ta - tb)))
            scored.append((score, a, b))
    scored.sort(key=lambda item: (-item[0], item[1].pair_id, item[2].pair_id))
    for score, a, b in scored:
        result = detect_pair(templates[a.pair_id], tests[b.pair_id], cfg)
        if result.status == "registration_failed":
            if not quiet:
                print(
                    f"  [错配筛选] 选取 {a.pair_id} 模板 + {b.pair_id} 待检，"
                    f"平均绝对差 {score:.2f}，reason={result.reason_code}",
                    flush=True,
                )
            return {"a": a, "b": b, "result": result, "score": score}
    return None


def _find_shift80(pairs, cfg: DetectConfig, quiet: bool = False):
    for pair in sorted(pairs, key=lambda p: p.pair_id):
        template = load_image(pair.template_path)
        test = load_image(pair.test_path)
        shifted = shift_image(test, 80, 0)
        result = detect_pair(template, shifted, cfg)
        if result.status == "registration_failed":
            if not quiet:
                print(
                    f"  [偏移筛选] {pair.pair_id} 平移 80px，reason={result.reason_code}",
                    flush=True,
                )
            return {"pair": pair, "result": result}
    return None


def _verify_written_sample(sample: dict, out_dir: Path, tau: float, cfg: DetectConfig, slot: str) -> tuple[str, str | None]:
    template = load_image(out_dir / sample["template"])
    test = load_image(out_dir / sample["test"])
    result = detect_pair(template, test, cfg)
    category = sample["category"]
    if category == "zero":
        if result.status != "no_candidate":
            raise DeepPCBError(f"{slot} 零候选验证失败：status={result.status}")
        return result.status, result.reason_code
    if category == "regfail":
        if result.status != "registration_failed":
            raise DeepPCBError(f"{slot} 配准失败验证失败：status={result.status}")
        return result.status, result.reason_code
    if result.status != "ok":
        raise DeepPCBError(f"{slot} 缺陷验证失败：status={result.status}")
    pair_info = sample.get("_pair")
    if pair_info is None:
        raise DeepPCBError(f"{slot} 缺少用于验证的图对信息")
    _matched, matched_types, unmatched = _matched_info(pair_info, result, tau)
    if not matched_types:
        raise DeepPCBError(f"{slot} 没有任何候选与 GT 匹配（tau={tau}）")
    if slot == "s01" and "open" not in matched_types:
        raise DeepPCBError("s01 未匹配到 open 类 GT")
    if slot == "s02" and "short" not in matched_types:
        raise DeepPCBError("s02 未匹配到 short 类 GT")
    if slot == "s03" and not ({"mousebite", "pin_hole"} & matched_types):
        raise DeepPCBError("s03 未匹配到 mousebite/pin_hole 类 GT")
    if slot == "s04" and not ({"spur", "copper"} & matched_types):
        raise DeepPCBError("s04 未匹配到 spur/copper 类 GT")
    if slot == "s05" and len(pair_info.gt) < 8:
        raise DeepPCBError("s05 的 GT 数少于 8")
    if slot == "s06" and sample.get("_mixed", True):
        groups = {POLARITY_GROUP.get(g.type_name, "unknown") for g in pair_info.gt}
        if not ({"missing", "extra"} <= groups):
            raise DeepPCBError("s06 的 GT 不同时含 missing/extra 两类")
    if slot == "s10" and not unmatched:
        raise DeepPCBError("s10 没有漏检 GT")
    return result.status, result.reason_code


def _add_sample(
    out_dir: Path,
    samples: list[dict],
    slot: str,
    category: str,
    title: str,
    description: str,
    attribution: str,
    template_src: Path,
    test_src: Path | None = None,
    test_image: np.ndarray | None = None,
    expected_reason_override: str | None = None,
    pair_for_verify=None,
) -> None:
    ext = template_src.suffix.lower()
    sample_dir = out_dir / slot
    template_rel = f"{slot}/template{ext}"
    _copy_file(template_src, out_dir / template_rel)
    if test_src is not None:
        test_ext = test_src.suffix.lower()
        test_rel = f"{slot}/test{test_ext}"
        _copy_file(test_src, out_dir / test_rel)
    else:
        assert test_image is not None
        test_ext = ".png"
        test_rel = f"{slot}/test{test_ext}"
        _write_image(out_dir / test_rel, test_image)
    sample = {
        "sample_id": slot,
        "title": title,
        "category": category,
        "description": description,
        "attribution": attribution,
        "template": template_rel,
        "test": test_rel,
        "expected_status": None,
        "expected_reason": expected_reason_override,
    }
    if pair_for_verify is not None:
        sample["_pair"] = pair_for_verify
    samples.append(sample)


def _build_index(out_dir: Path, samples: list[dict], cfg: DetectConfig, tau: float) -> list[dict]:
    # 去掉内部验证字段，再逐个通过磁盘文件实测。
    public_samples = []
    for sample in samples:
        public = {k: v for k, v in sample.items() if not k.startswith("_")}
        public_samples.append(public)
    for sample in samples:
        slot = sample["sample_id"]
        status, reason = _verify_written_sample(sample, out_dir, tau, cfg, slot)
        for public in public_samples:
            if public["sample_id"] == slot:
                public["expected_status"] = status
                public["expected_reason"] = reason
    index = {
        "schema_version": "1.0",
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "split": "dev",
        "samples": public_samples,
    }
    return index


def build(root: Path, out_dir: Path, cfg: DetectConfig, tau: float, force: bool, quiet: bool) -> dict:
    pairs = [p for p in assign_splits(load_deeppcb(root), root) if p.split == "dev"]
    if not pairs:
        raise DeepPCBError("dev 划分中没有图对，无法生成样例")
    if not quiet:
        print(f"dev 集 {len(pairs)} 对，样例匹配阈值 tau={tau}", flush=True)
    slots = _scan_defect_slots(pairs, cfg, tau, quiet=quiet)
    missing_required = [s for s in ["s01", "s02", "s03", "s04", "s05"] if s not in slots]
    if missing_required:
        raise DeepPCBError(
            "dev 集中找不到满足条件的缺陷样例：" + "、".join(missing_required)
        )

    if out_dir.exists():
        if not force:
            raise DeepPCBError(f"输出目录已存在：{out_dir}（使用 --force 才允许覆盖）")
        resolved_out = out_dir.resolve()
        resolved_root = root.resolve()
        if (
            resolved_out == resolved_root
            or resolved_out in resolved_root.parents
            or resolved_root in resolved_out.parents
        ):
            raise DeepPCBError(f"拒绝删除与数据集根目录相关的位置：{resolved_out}")
        if resolved_out == Path(resolved_out.anchor) or resolved_out == Path.cwd().resolve():
            raise DeepPCBError(f"拒绝删除危险目录：{resolved_out}")
        print(f"--force：删除已有输出目录 {resolved_out}")
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    samples: list[dict] = []
    try:
        # s01–s04
        for slot, types in (
            ("s01", {"open"}),
            ("s02", {"short"}),
            ("s03", {"mousebite", "pin_hole"}),
            ("s04", {"spur", "copper"}),
        ):
            info = slots[slot]
            pair = info["pair"]
            actual = next((t for t in ("open", "short", "mousebite", "pin_hole", "spur", "copper") if t in info["matched_types"] and (t in types or (slot == "s03" and t in {"mousebite", "pin_hole"}) or (slot == "s04" and t in {"spur", "copper"}))), None)
            actual = actual or sorted(info["matched_types"])[0]
            polarity = POLARITY_GROUP.get(actual, "unknown")
            polarity_cn = "缺铜" if polarity == "missing" else "多余铜" if polarity == "extra" else "极性未判定"
            desc = (
                f"待检图含{cn_type(actual)}类缺陷；算法应检出至少一个{polarity_cn}候选，"
                f"供在双图中查看并确认。"
            )
            title = SAMPLE_TITLES[slot]
            _add_sample(
                out_dir, samples, slot, "defect", title, desc,
                f"DeepPCB {pair.pair_id}（研究用途）",
                pair.template_path, test_src=pair.test_path, pair_for_verify=pair,
            )
        # s05
        info = slots["s05"]
        pair = info["pair"]
        _add_sample(
            out_dir, samples, "s05", "defect", SAMPLE_TITLES["s05"],
            f"该图对含 {len(pair.gt)} 个 GT 缺陷；算法应给出多个候选，用于演示候选列表与筛选。",
            f"DeepPCB {pair.pair_id}（研究用途）",
            pair.template_path, test_src=pair.test_path, pair_for_verify=pair,
        )
        # s06（没有混合极性时回退到 s01 的单类图对，并在描述中说明）
        info = slots.get("s06")
        mixed_found = info is not None
        if info is None:
            info = slots["s01"]
        pair = info["pair"]
        desc = (
            "GT 同时包含缺铜类与多余铜类缺陷；叠加层应按极性区分。"
            if mixed_found
            else "dev 集中未找到同时含缺铜类与多余铜类 GT 的可用图对，改用单类图对演示极性叠加。"
        )
        _add_sample(
            out_dir, samples, "s06", "defect", SAMPLE_TITLES["s06"], desc,
            f"DeepPCB {pair.pair_id}（研究用途）",
            pair.template_path, test_src=pair.test_path, pair_for_verify=pair,
        )
        samples[-1]["_mixed"] = mixed_found
        # s07 零候选：模板自比对
        pair = sorted(pairs, key=lambda p: p.pair_id)[0]
        _add_sample(
            out_dir, samples, "s07", "zero", SAMPLE_TITLES["s07"],
            "模板图与待检图完全相同；算法应返回 no_candidate，而不是 registration_failed。",
            f"DeepPCB {pair.pair_id}（模板自比对，研究用途）",
            pair.template_path, test_src=pair.template_path, pair_for_verify=pair,
        )
        # s08 错配
        mismatch = _find_mismatch(pairs, cfg, tau, quiet=quiet)
        if mismatch is None:
            raise DeepPCBError("dev 集中找不到能触发 registration_failed 的错配图对")
        a, b = mismatch["a"], mismatch["b"]
        _add_sample(
            out_dir, samples, "s08", "regfail", SAMPLE_TITLES["s08"],
            f"模板来自图对 {a.pair_id}，待检来自不同图对 {b.pair_id}；图对不匹配，"
            "算法应返回 registration_failed，且不输出候选。",
            f"DeepPCB {a.pair_id} 模板 + {b.pair_id} 待检（研究用途）",
            a.template_path, test_src=b.test_path,
        )
        # s09 平移 80px
        shift80 = _find_shift80(pairs, cfg, quiet=quiet)
        if shift80 is None:
            raise DeepPCBError("dev 集中找不到平移 80px 后触发 registration_failed 的图对")
        pair = shift80["pair"]
        template = load_image(pair.template_path)
        test = load_image(pair.test_path)
        shifted = shift_image(test, 80, 0)
        _add_sample(
            out_dir, samples, "s09", "regfail", SAMPLE_TITLES["s09"],
            "同一图对的待检图水平平移 80 px；算法应检测到超限偏移并返回 registration_failed。",
            f"DeepPCB {pair.pair_id}（待检图平移 80px，研究用途）",
            pair.template_path, test_image=shifted,
        )
        # s10 可选：漏检补框
        if "s10" in slots:
            info = slots["s10"]
            pair = info["pair"]
            missed = info.get("missed_gt")
            missed_name = cn_type(missed.type_name) if missed is not None else "小缺陷"
            _add_sample(
                out_dir, samples, "s10", "defect", SAMPLE_TITLES["s10"],
                f"该图对有已知未被算法框出的{missed_name}缺陷（漏检）；可用于演示人工补框。",
                f"DeepPCB {pair.pair_id}（研究用途）",
                pair.template_path, test_src=pair.test_path, pair_for_verify=pair,
            )

        index = _build_index(out_dir, samples, cfg, tau)
        errors = validate_samples_index(index, out_dir)
        if errors:
            raise DeepPCBError("样例索引校验失败：" + "；".join(errors))
        (out_dir / "index.json").write_text(
            json.dumps(index, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        if not quiet:
            print(f"已生成 {len(index['samples'])} 个样例，索引：{out_dir / 'index.json'}")
            for s in index["samples"]:
                print(
                    f"  {s['sample_id']} {s['category']:<6} expected={s['expected_status']} "
                    f"reason={s['expected_reason']}  {s['template']} + {s['test']}"
                )
        return index
    except Exception:
        # 失败时不保留半成品目录。
        try:
            if out_dir.exists():
                shutil.rmtree(out_dir)
        except OSError:
            pass
        raise


def cn_type(type_name: str) -> str:
    return TYPE_CN.get(type_name, type_name)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="生成 DeepPCB dev 演示样例集")
    parser.add_argument("--deeppcb-root", default=None, help="DeepPCB 根目录（或 DEEPPCB_ROOT）")
    parser.add_argument("--out", default="data/samples", help="输出目录（默认 data/samples）")
    parser.add_argument("--force", action="store_true", help="覆盖已存在的输出目录")
    parser.add_argument("--config", default="config/default.toml", help="算法配置 TOML")
    parser.add_argument("--quiet", action="store_true", help="减少输出")
    args = parser.parse_args(argv)

    import os

    root_value = args.deeppcb_root or os.environ.get("DEEPPCB_ROOT")
    if not root_value:
        print("错误：必须通过 --deeppcb-root 或环境变量 DEEPPCB_ROOT 指定 DeepPCB 根目录", file=sys.stderr)
        return 2
    try:
        root = Path(root_value)
        if not root.exists():
            raise DeepPCBError(f"数据集根目录不存在：{root}")
        cfg = DetectConfig.from_toml(args.config)
        build(root, Path(args.out), cfg, 0.5, args.force, args.quiet)
        return 0
    except (DeepPCBError, OSError, ValueError) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
