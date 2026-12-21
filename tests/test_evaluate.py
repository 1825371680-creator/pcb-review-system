from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import numpy as np
import pytest

from evaluate import (
    compute_metrics,
    evaluate_detection,
    iou,
    match,
    render_markdown,
    write_per_image_csv,
)
from pcbdata import GTBox, Pair


def test_clean_controls_replace_half_open_boxes_and_count_gates(monkeypatch):
    import evaluate
    t = np.arange(64, dtype=np.uint8).reshape(8, 8)
    p = np.full_like(t, 220)
    pair = Pair("1", Path("t"), Path("p"), (GTBox(2, 1, 5, 6, 1, "open"),))
    monkeypatch.setattr(evaluate, "load_image", lambda path: t if path == Path("t") else p)
    states = iter([("ok", [object()]), ("registration_failed", [])])

    def detect(template, reconstructed, cfg):
        expected = p.copy()
        expected[1:6, 2:5] = t[1:6, 2:5]
        np.testing.assert_array_equal(reconstructed, expected)
        assert np.all(p == 220)
        status, candidates = next(states)
        return SimpleNamespace(status=status, candidates=candidates)

    monkeypatch.setattr(evaluate, "detect_pair", detect)
    result = evaluate.clean_set_eval([pair, pair], None)
    assert result["status_counts"] == {"ok": 1, "registration_failed": 1}
    assert result["candidates_per_image"] == .5 and result["candidates_per_registered_image"] == 1


def test_auxiliary_cli_sets_use_selected_split_and_limit(monkeypatch, tmp_path):
    import evaluate
    pairs = [SimpleNamespace(split=s, pair_id=i) for i, s in enumerate(["dev", "test", "test"])]
    monkeypatch.setattr(evaluate, "load_deeppcb", lambda p: pairs)
    monkeypatch.setattr(evaluate, "assign_splits", lambda p, root: p)
    calls = []

    def aux(selected, *args, **kwargs):
        calls.append(selected)
        return {}

    monkeypatch.setattr(evaluate, "run_main_evaluation", lambda *a, **k: ({}, [], []))
    for name in ("gate_negatives", "shift_set_eval", "clean_set_eval"):
        monkeypatch.setattr(evaluate, name, aux)
    results = []
    monkeypatch.setattr(evaluate, "write_outputs", lambda r, out: results.append(r) or (out, out, out))
    assert evaluate.main(["--deeppcb-root", str(tmp_path), "--split", "test", "--limit", "1",
                          "--config", str(ROOT/"config/default.toml"), "--quiet", "--out", "unused",
                          "--gate-negatives", "--shift-set", "--clean-set"]) == 0
    assert calls == [[pairs[1]]] * 3
    assert all(results[0][k]["split"] == "test" for k in ("gate", "shift_set", "clean_set"))


def test_e1_iou_hand_cases():
    assert iou((0, 0, 10, 10), (0, 0, 10, 10)) == 1.0
    assert iou((0, 0, 10, 10), (10, 0, 20, 10)) == 0.0  # 半开区间相邻不算相交
    assert iou((0, 0, 10, 10), (2, 2, 4, 4)) == pytest.approx(4 / 100)
    assert iou((0, 0, 10, 10), (5, 5, 15, 15)) == pytest.approx(25 / 175)
    assert iou((0, 0, 10, 10), (10, 10, 20, 20)) == 0.0


def test_e2_match_greedy_one_to_one():
    cands = [(8, 0, 18, 10), (0, 0, 10, 10)]
    gts = [(0, 0, 10, 10), (8, 0, 18, 10)]
    pairs = match(cands, gts, 0.1)
    assert pairs == [(0, 1), (1, 0)]

    # 两个候选争同一 GT，只能留下一个
    cands2 = [(0, 0, 10, 10), (1, 1, 9, 9)]
    gts2 = [(0, 0, 10, 10)]
    pairs2 = match(cands2, gts2, 0.1)
    assert len(pairs2) == 1
    assert pairs2[0][1] == 0
    # 更完整覆盖的候选（IoU=1.0）应优先
    assert pairs2[0][0] == 0

    # IoU 恰好等于 tau 也匹配
    assert match([(0, 0, 5, 10)], [(0, 0, 10, 10)], 0.5) == [(0, 0)]
    # tau=0 时无交集不匹配
    assert match([(0, 0, 10, 10)], [(10, 0, 20, 10)], 0.0) == []


def _record(
    pair_id: str,
    n_gt: int,
    n_cand: int,
    tp: int,
    polarity_ok: int = 0,
    polarity_mixed: int = 0,
    status: str = "ok",
    reason_code: str | None = None,
    detect_ms: float = 10.0,
    registration_ms: float = 2.0,
    wall_ms: float = 12.0,
    gt_by_type: dict | None = None,
    tp_by_type: dict | None = None,
):
    return {
        "pair_id": pair_id,
        "n_gt": n_gt,
        "n_cand": n_cand,
        "tp": tp,
        "fp": n_cand - tp,
        "fn": n_gt - tp,
        "recall": tp / n_gt if n_gt else 0.0,
        "polarity_ok": polarity_ok,
        "polarity_wrong": tp - polarity_ok - polarity_mixed,
        "polarity_mixed": polarity_mixed,
        "detect_ms": detect_ms,
        "registration_ms": registration_ms,
        "wall_ms": wall_ms,
        "status": status,
        "reason_code": reason_code,
        "gt_by_type": gt_by_type or {},
        "tp_by_type": tp_by_type or {},
    }


def test_e3_metrics_hand_calculated():
    records = [
        _record(
            "a", 2, 3, 2, polarity_ok=1,
            gt_by_type={"open": 1, "short": 1},
            tp_by_type={"open": 1, "short": 1},
        ),
        _record("b", 1, 0, 0, gt_by_type={"mousebite": 1}),
        _record("c", 0, 1, 0),
    ]
    m = compute_metrics(records, 0.5)
    assert m["n_images"] == 3
    assert m["n_gt"] == 3 and m["n_cand"] == 4
    assert m["tp"] == 2 and m["fp"] == 2 and m["fn"] == 1
    assert m["recall"] == pytest.approx(2 / 3)
    assert m["precision"] == 0.5
    assert m["false_alarms_per_image"] == pytest.approx(2 / 3)
    assert m["f1"] == pytest.approx(2 * 0.5 * (2 / 3) / (0.5 + 2 / 3))
    assert m["polarity_accuracy"] == 0.5
    assert m["polarity_correct"] == 1
    assert m["polarity_wrong"] == 1
    assert m["polarity_mixed"] == 0
    assert m["recall_by_type"]["open"] == {"gt": 1, "tp": 1, "recall": 1.0}
    assert m["recall_by_type"]["short"] == {"gt": 1, "tp": 1, "recall": 1.0}
    assert m["recall_by_type"]["mousebite"] == {"gt": 1, "tp": 0, "recall": 0.0}
    assert "pin_hole" in m["recall_by_type"]  # 六类都列出


def test_e4_status_timing_statistics():
    records = [
        _record("a", 1, 1, 1, status="ok", detect_ms=10.0, registration_ms=1.0),
        _record("b", 1, 0, 0, status="no_candidate", detect_ms=20.0, registration_ms=2.0),
        _record("c", 1, 0, 0, status="registration_failed", reason_code="LOW_SCORE", detect_ms=30.0, registration_ms=3.0),
        _record("d", 1, 0, 0, status="registration_failed", reason_code="LOW_SHIFT_OVERFLOW", detect_ms=40.0, registration_ms=4.0),
    ]
    m = compute_metrics(records, 0.5)
    assert m["status_counts"] == {"ok": 1, "no_candidate": 1, "registration_failed": 2}
    assert m["registration_failed_reasons"] == {"LOW_SCORE": 1, "LOW_SHIFT_OVERFLOW": 1}
    assert m["timing_ms"]["detect_mean"] == 25.0
    assert m["timing_ms"]["detect_median"] == 25.0
    # np.percentile 线性插值：10,20,30,40 的 95 分位 = 38.5
    assert m["timing_ms"]["detect_p95"] == pytest.approx(38.5)
    assert m["timing_ms"]["registration_mean"] == pytest.approx(2.5)
    assert m["timing_ms"]["wall_mean"] == 12.0
    assert m["images_per_second"] == pytest.approx(4 / 0.1)


def test_polarity_group_vs_candidate_polarity_normalization():
    pair = Pair(
        pair_id="x",
        template_path=Path("t"),
        test_path=Path("p"),
        gt=(GTBox(0, 0, 10, 10, 1, "open"),),
    )

    def result(polarity: str):
        cand = SimpleNamespace(bbox=(0, 0, 10, 10), polarity=polarity)
        return SimpleNamespace(
            candidates=[cand],
            timing_ms={"total": 1.0, "registration": 0.2},
            status="ok",
            reason_code=None,
        )

    rec_ok = evaluate_detection(pair, result("missing_copper"), 0.5)
    assert (rec_ok["tp"], rec_ok["polarity_ok"], rec_ok["polarity_wrong"], rec_ok["polarity_mixed"]) == (1, 1, 0, 0)
    rec_wrong = evaluate_detection(pair, result("extra_copper"), 0.5)
    assert (rec_wrong["polarity_ok"], rec_wrong["polarity_wrong"]) == (0, 1)
    rec_mixed = evaluate_detection(pair, result("mixed"), 0.5)
    assert (rec_mixed["polarity_ok"], rec_mixed["polarity_wrong"], rec_mixed["polarity_mixed"]) == (0, 0, 1)


def test_e8_markdown_and_csv(tmp_path: Path):
    result = {
        "schema_version": "1.0",
        "created_at": "2026-12-18T00:00:00+08:00",
        "split": "dev",
        "split_source": "official",
        "limit": None,
        "dataset_root": "datasets/DeepPCB",
        "command": "python evaluate.py --split dev --out x.json",
        "environment": {"python": "3.12", "opencv": "4.14", "numpy": "2.3", "platform": "Windows"},
        "config_hash": "0123456789abcdef",
        "params": {"detect": {}, "register": {}},
        "metrics": {
            "0.5": {
                "iou_threshold": 0.5,
                "n_images": 1,
                "n_gt": 1,
                "n_cand": 1,
                "tp": 1,
                "fp": 0,
                "fn": 0,
                "recall": 1.0,
                "precision": 1.0,
                "f1": 1.0,
                "false_alarms_per_image": 0.0,
                "recall_by_type": {"open": {"gt": 1, "tp": 1, "recall": 1.0}},
                "polarity_accuracy": 1.0,
                "polarity_correct": 1,
                "polarity_wrong": 0,
                "polarity_mixed": 0,
                "status_counts": {"ok": 1, "no_candidate": 0, "registration_failed": 0},
                "registration_failed_reasons": {},
                "timing_ms": {
                    "detect_mean": 10.0,
                    "detect_median": 10.0,
                    "detect_p95": 10.0,
                    "registration_mean": 2.0,
                    "wall_mean": 12.0,
                },
                "images_per_second": 100.0,
            }
        },
        "per_image": [
            {
                "pair_id": "00000001",
                "n_gt": 1,
                "n_cand": 1,
                "tp": 1,
                "fp": 0,
                "fn": 0,
                "recall": 1.0,
                "polarity_ok": 1,
                "polarity_wrong": 0,
                "polarity_mixed": 0,
                "detect_ms": 10.0,
                "status": "ok",
                "reason_code": None,
            }
        ],
    }
    md = render_markdown(result)
    assert "0123456789abcdef" in md
    assert "| τ | 图像数 | Recall | Precision | F1 |" in md
    assert "本结果由 evaluate.py 自动生成，未做人工修改。" in md

    csv_path = tmp_path / "x.per_image.csv"
    write_per_image_csv(csv_path, result["per_image"])
    raw = csv_path.read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf")
    header = raw.decode("utf-8-sig").splitlines()[0]
    assert header == (
        "pair_id,n_gt,n_cand,tp,fp,fn,recall,polarity_ok,polarity_wrong,"
        "polarity_mixed,detect_ms,status,reason_code"
    )
    assert len(header.split(",")) == 13
    assert raw.splitlines()[1].endswith(b"\r") or b"\r\n" in raw
