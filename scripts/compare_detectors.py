"""在同一进程、同一批图上，交替运行旧源码目录与当前源码以比较耗时和定位质量。"""

import argparse
import importlib.util
import json
import sys
from pathlib import Path
from time import perf_counter

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import pcbvision
from evaluate import compute_metrics, environment_info, evaluate_detection, resolve_dataset_root
from pcbdata import assign_splits, load_deeppcb


def load_baseline(root):
    """独立包名使旧版的相对导入和默认配置均指向旧目录。"""
    spec = importlib.util.spec_from_file_location("pcbvision_baseline", root / "pcbvision/__init__.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline-dir", type=Path, required=True, help="可信的旧项目源码根目录")
    parser.add_argument("--deeppcb-root", help="DeepPCB 根目录，也可设置 DEEPPCB_ROOT")
    parser.add_argument("--split", choices=["dev", "test"], required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    baseline_dir = args.baseline_dir.resolve()
    if baseline_dir == ROOT or not (baseline_dir / "pcbvision/__init__.py").is_file():
        parser.error("--baseline-dir 应指向单独的旧版项目目录")
    cv2.setNumThreads(1)
    root = resolve_dataset_root(args.deeppcb_root)
    pairs = sorted((p for p in assign_splits(load_deeppcb(root), root) if p.split == args.split),
                   key=lambda p: p.pair_id)
    if not pairs:
        parser.error("当前划分没有图对")
    order = np.random.default_rng(42).permutation(len(pairs))
    baseline = load_baseline(baseline_dir)
    runs = [("baseline", baseline, baseline.DetectConfig.from_toml(baseline_dir / "config/default.toml")),
            ("optimized", pcbvision, pcbvision.DetectConfig.from_toml(ROOT / "config/default.toml"))]
    records = {label: [] for label, _, _ in runs}
    for i, index in enumerate(order):
        pair = pairs[index]
        template, test = pcbvision.load_image(pair.template_path), pcbvision.load_image(pair.test_path)
        for label, module, cfg in (runs if i % 2 == 0 else reversed(runs)):
            start = perf_counter()
            result = module.detect_pair(template, test, cfg)
            duration = (perf_counter() - start) * 1000
            records[label].append(evaluate_detection(pair, result, .5, duration))
        if (i + 1) % 100 == 0:
            print(f"{args.split} {i + 1}/{len(pairs)}", flush=True)
    report = {
        "split": args.split, "iou": .5, "seed": 42, "environment": environment_info(),
        "config_hashes": {label: module.config_hash(cfg) for label, module, cfg in runs},
        "metrics": {label: compute_metrics(rows, .5) for label, rows in records.items()},
        "pairs": [{"pair_id": a["pair_id"], "baseline_ms": round(a["detect_ms"], 3),
                   "optimized_ms": round(b["detect_ms"], 3)}
                  for a, b in zip(records["baseline"], records["optimized"])],
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
