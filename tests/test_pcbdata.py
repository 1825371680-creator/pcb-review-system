from __future__ import annotations

import hashlib
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import cv2
import numpy as np
import pytest

from pcbdata import POLARITY_GROUP, Pair, assign_splits, load_deeppcb, make_noise_image, shift_image
from pcbdata.deeppcb import GTBox
from pcbdata.samples import validate_samples_index


def _write_gray(path: Path, shape=(8, 8), value=0) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    image = np.full(shape, value, dtype=np.uint8)
    ok, buf = cv2.imencode(".jpg", image)
    assert ok
    path.write_bytes(buf.tobytes())


def test_e5_annotation_parsing_and_bad_line_warning(tmp_path: Path):
    pcb = tmp_path / "PCBData"
    pair_dir = pcb / "group00001" / "00001"
    ann_dir = pcb / "group00001" / "00001_not"
    _write_gray(pair_dir / "00001000_temp.jpg")
    _write_gray(pair_dir / "00001000_test.jpg")
    ann = ann_dir / "00001000.txt"
    ann.parent.mkdir(parents=True)
    ann.write_text("1 1 3 3 1\n2 2 4 4 6\nbad line\n", encoding="utf-8")

    pairs = load_deeppcb(tmp_path)
    assert len(pairs) == 1
    pair = pairs[0]
    assert pair.pair_id == "00001000"
    assert pair.template_path.name == "00001000_temp.jpg"
    assert pair.test_path.name == "00001000_test.jpg"
    assert pair.split == "unknown"
    assert len(pair.gt) == 2
    first = pair.gt[0]
    assert (first.x1, first.y1, first.x2, first.y2) == (1, 1, 4, 4)  # 闭区间 +1
    assert first.type_id == 1 and first.type_name == "open"
    assert first.polarity_group == "missing"
    assert pair.gt[1].type_name == "pin_hole"
    assert any("INVALID_GT_LINE" in w for w in load_deeppcb.last_warnings)
    # 类别映射本身的完整性（与架构书 9.2 一致）
    assert POLARITY_GROUP == {
        "open": "missing",
        "mousebite": "missing",
        "pin_hole": "missing",
        "short": "extra",
        "spur": "extra",
        "copper": "extra",
    }


def test_e6_fallback_split_deterministic_and_counts(tmp_path: Path):
    (tmp_path / "PCBData").mkdir()
    pairs = [
        Pair(pair_id=f"{i:08d}", template_path=Path("t"), test_path=Path("p"), gt=())
        for i in range(1500)
    ]
    first = assign_splits(pairs, tmp_path)
    second = assign_splits(pairs, tmp_path)
    assert sum(1 for p in first if p.split == "dev") == 1000
    assert sum(1 for p in first if p.split == "test") == 500
    assert [(p.pair_id, p.split) for p in first] == [(p.pair_id, p.split) for p in second]
    assert assign_splits.is_official is False
    assert all(p.split in {"dev", "test"} for p in first)
    # 原始输入不可变
    assert all(p.split == "unknown" for p in pairs)


def test_e6_fallback_small_collection_keeps_one_test(tmp_path: Path):
    (tmp_path / "PCBData").mkdir()
    pairs = [
        Pair(pair_id=f"{i:08d}", template_path=Path("t"), test_path=Path("p"), gt=())
        for i in range(3)
    ]
    assigned = assign_splits(pairs, tmp_path)
    assert sum(1 for p in assigned if p.split == "dev") == 2
    assert sum(1 for p in assigned if p.split == "test") == 1


def test_official_split_preferred(tmp_path: Path):
    pcb = tmp_path / "PCBData"
    pcb.mkdir()
    (pcb / "trainval.txt").write_text("group00001/00001/00001000.jpg group00001/00001_not/00001000.txt\n", encoding="utf-8")
    (pcb / "test.txt").write_text("group00001/00001/00001001.jpg group00001/00001_not/00001001.txt\n", encoding="utf-8")
    pairs = [
        Pair(pair_id="00001000", template_path=Path("t"), test_path=Path("p"), gt=()),
        Pair(pair_id="00001001", template_path=Path("t"), test_path=Path("p"), gt=()),
    ]
    assigned = assign_splits(pairs, tmp_path)
    assert {p.pair_id: p.split for p in assigned} == {"00001000": "dev", "00001001": "test"}
    assert assign_splits.is_official is True
    assert assign_splits.last_warnings == []


def test_e7_shift_image_direction_and_noise():
    img = np.zeros((3, 3), dtype=np.uint8)
    img[0, 0] = 255
    out = shift_image(img, 1, 0)
    assert out.shape == img.shape and out.dtype == np.uint8
    assert out[0, 1] == 255
    # 负数方向
    out2 = shift_image(img, -1, 0)
    assert out2[0, 0] == 0
    # 确定性噪声
    n1 = make_noise_image((8, 9), seed=7)
    n2 = make_noise_image((8, 9), seed=7)
    assert n1.shape == (8, 9) and n1.dtype == np.uint8
    assert np.array_equal(n1, n2)


def test_e9_validate_samples_index(tmp_path: Path):
    (tmp_path / "s01").mkdir()
    _write_gray(tmp_path / "s01" / "template.jpg")
    _write_gray(tmp_path / "s01" / "test.jpg")
    good = {
        "schema_version": "1.0",
        "samples": [
            {
                "sample_id": "s01",
                "title": "样例-01",
                "category": "defect",
                "description": "描述",
                "attribution": "DeepPCB 00000000（研究用途）",
                "template": "s01/template.jpg",
                "test": "s01/test.jpg",
            }
        ],
    }
    assert validate_samples_index(good, tmp_path) == []

    bad = {
        "schema_version": "1.0",
        "samples": [
            {
                "sample_id": "s01",
                "title": "样例-01",
                "category": "bad",
                "description": "描述",
                "attribution": "DeepPCB",
                "template": "s01/template.gif",
                "test": "s01/missing.jpg",
            }
        ],
    }
    errors = validate_samples_index(bad, tmp_path)
    joined = "\n".join(errors)
    assert "category 非法" in joined
    assert "扩展名不在白名单" in joined
    assert "文件不存在" in joined

    missing = validate_samples_index({"schema_version": "1.0", "samples": [{"sample_id": "x"}]}, tmp_path)
    assert any("缺少字段" in e for e in missing)

@pytest.mark.parametrize("test_ids", ["02\n", "01\n02\n03\n"])
def test_partial_or_overlapping_official_lists_use_fallback(tmp_path, test_ids):
    pcb = tmp_path / "PCBData"
    pcb.mkdir()
    (pcb / "trainval.txt").write_text("01\n", encoding="utf-8")
    (pcb / "test.txt").write_text(test_ids, encoding="utf-8")
    pairs = [Pair(key, Path("template"), Path("test"), ()) for key in ("01", "02", "03")]
    assigned = assign_splits(pairs, tmp_path)
    assert not assign_splits.is_official
    assert sorted(pair.split for pair in assigned) == ["dev", "dev", "test"]
