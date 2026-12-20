"""开发集/测试集划分。

优先使用官方列表 ``trainval.txt`` / ``test.txt``；列表缺失、冲突或覆盖不完整时才回退到确定性哈希划分。实测结论见 ``docs/DATA_NOTES.md`` 第 7 节。
"""

from __future__ import annotations

import hashlib
from dataclasses import replace
from pathlib import Path

from .deeppcb import DeepPCBError, Pair, _resolve_pcbdata_root

SPLIT_HASH_SALT = "pcb-split-v1"
DEV_TARGET = 1000

# 最近一次 assign_splits 的元信息。模块级变量按任务书要求提供，同时
# assign_splits 函数对象上也挂了同名属性，便于调用方使用。
is_official: bool = False
LAST_SOURCE: str = "fallback"
LAST_WARNINGS: list[str] = []


def split_source() -> str:
    """返回最近一次划分的来源：``"official"`` 或 ``"fallback"``。"""
    return LAST_SOURCE


def _base_from_list_entry(entry: str) -> str:
    name = Path(entry).name
    stem = name.rsplit(".", 1)[0] if "." in name else name
    if stem.endswith("_temp"):
        stem = stem[: -len("_temp")]
    elif stem.endswith("_test"):
        stem = stem[: -len("_test")]
    return stem


def _find_list_files(root: Path) -> tuple[Path, Path] | None:
    """在数据集根目录与 PCBData/ 下查找官方列表，返回 (trainval, test)。"""
    candidates: list[Path] = []
    if root.is_dir():
        candidates.append(root)
    pcb_root = _resolve_pcbdata_root(root)
    if pcb_root not in candidates:
        candidates.append(pcb_root)
    for base in candidates:
        train = base / "trainval.txt"
        test = base / "test.txt"
        if train.is_file() and test.is_file():
            return train, test
    return None


def _read_official_list(path: Path, split: str, warnings: list[str]) -> dict[str, str]:
    mapping: dict[str, str] = {}
    try:
        text = path.read_text(encoding="utf-8-sig")
    except OSError as exc:
        warnings.append(f"OFFICIAL_LIST_READ_FAILED: {path.name}: {exc}")
        return mapping
    for lineno, raw in enumerate(text.splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        tokens = line.split()
        if not tokens:
            continue
        # 标注路径更可靠（官方列表里的待检图路径可能省略 _test 后缀）。
        entry = tokens[1] if len(tokens) >= 2 else tokens[0]
        base = _base_from_list_entry(entry)
        if not base:
            warnings.append(f"OFFICIAL_LIST_BAD_LINE: {path.name}:{lineno}: 无法解析")
            continue
        if base in mapping and mapping[base] != split:
            warnings.append(
                f"OFFICIAL_LIST_CONFLICT: {base} 同时出现在 trainval 与 test"
            )
        mapping[base] = split
    return mapping


def _official_mapping(root: Path) -> tuple[dict[str, str] | None, list[str]]:
    warnings: list[str] = []
    pair = _find_list_files(root)
    if pair is None:
        warnings.append(
            "OFFICIAL_LIST_MISSING: 未找到同时存在的 trainval.txt 与 test.txt，将使用回退划分"
        )
        return None, warnings
    train, test = pair
    train_map = _read_official_list(train, "dev", warnings)
    test_map = _read_official_list(test, "test", warnings)
    if not train_map or not test_map or train_map.keys() & test_map.keys():
        warnings.append(
            "OFFICIAL_LIST_UNPARSABLE: 开发/测试列表缺少条目或图号交叉，将使用回退划分"
        )
        return None, warnings
    return {**train_map, **test_map}, warnings


def _fallback_map(pairs: list[Pair]) -> dict[str, str]:
    ordered = sorted(pairs, key=lambda pair: pair.pair_id)
    n = len(ordered)
    if n == 0:
        return {}
    if n >= DEV_TARGET:
        n_dev = DEV_TARGET
    else:
        n_dev = int(n * 2 / 3)
        n_dev = min(n_dev, max(0, n - 1))  # 至少 1 个 test
    keyed = sorted(
        ordered,
        key=lambda pair: hashlib.sha256(
            (pair.pair_id + SPLIT_HASH_SALT).encode("utf-8")
        ).hexdigest(),
    )
    return {
        pair.pair_id: ("dev" if i < n_dev else "test")
        for i, pair in enumerate(keyed)
    }


def assign_splits(pairs: list[Pair], root: str | Path) -> list[Pair]:
    """返回带 ``split`` 字段的新 ``Pair`` 列表。

    * 官方列表覆盖全部图对且两个集合互斥时使用官方划分。
    * 官方列表缺失、不完整或存在冲突时：按 ``sha256(pair_id + "pcb-split-v1")`` 排序，
      前 1000 个为 dev，其余为 test；总数 <1000 时前 2/3 为 dev 且至少
      留 1 个 test。

    最近一次的来源/告警可通过 ``split_source()``、``LAST_SOURCE``、
    ``LAST_WARNINGS`` 以及 ``assign_splits.is_official`` 读取。
    """
    global is_official, LAST_SOURCE, LAST_WARNINGS

    root = Path(root)
    warnings: list[str] = []
    mapping, warnings = _official_mapping(root)
    pair_ids = {pair.pair_id for pair in pairs}
    if mapping is not None and (unlisted := sorted(pair_ids - mapping.keys())):
        warnings.append(f"OFFICIAL_LIST_MISSING_PAIRS: {len(unlisted)} 个图对未列出，整组使用回退划分")
        mapping = None
    if mapping is not None:
        source = "official"
        official = True
        extra = sorted(mapping.keys() - pair_ids)
        if extra:
            warnings.append(
                f"OFFICIAL_LIST_UNKNOWN_IDS: 官方列表有 {len(extra)} 个 id 在数据集中找不到（忽略）：{', '.join(extra[:5])}"
            )
        assigned = [
            replace(pair, split=mapping.get(pair.pair_id, "unknown")) for pair in pairs
        ]
    else:
        source = "fallback"
        official = False
        fallback = _fallback_map(pairs)
        assigned = [replace(pair, split=fallback.get(pair.pair_id, "unknown")) for pair in pairs]

    LAST_SOURCE = source
    LAST_WARNINGS = warnings
    is_official = official
    assign_splits.is_official = official  # type: ignore[attr-defined]
    assign_splits.last_warnings = warnings  # type: ignore[attr-defined]
    return assigned


assign_splits.is_official = False  # type: ignore[attr-defined]
assign_splits.last_warnings = []  # type: ignore[attr-defined]


__all__ = ["assign_splits", "split_source", "SPLIT_HASH_SALT"]
