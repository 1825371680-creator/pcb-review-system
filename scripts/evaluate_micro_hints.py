"""在 DeepPCB 开发集模板上注入已知像素，比较默认模式和附加提示模式。"""

import argparse
import hashlib
import json
import os
import sys
from collections import Counter, defaultdict
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from evaluate import match
from pcbvision import DetectConfig, config_hash, detect_pair, load_image
from pcbvision.config import load_default_config
from pcbdata import load_gt


def injection_sites(template):
    """深色、浅色平坦区各取一个能容纳 2×2 注入的位置。"""
    for dark in (True, False):
        region = template < 128 if dark else template >= 128
        distance = cv2.distanceTransform(region.astype(np.uint8), cv2.DIST_L2, 5)
        flat = template <= 15 if dark else template >= 240
        valid = (distance > 10) & flat
        valid[:16] = valid[-16:] = False
        valid[:, :16] = valid[:, -16:] = False
        yy, xx = np.nonzero(valid[:-1, :-1] & valid[1:, :-1] & valid[:-1, 1:] & valid[1:, 1:])
        if yy.size:
            i = yy.size // 2
            yield int(yy[i]), int(xx[i]), (1 if dark else -1)


def controls(template):
    height, width = template.shape
    _, encoded = cv2.imencode(".jpg", template, [cv2.IMWRITE_JPEG_QUALITY, 75])
    shifted = cv2.warpAffine(template, np.float32([[1, 0, .4], [0, 1, -.4]]),
                             (width, height), borderMode=cv2.BORDER_REFLECT_101)
    return {"identity": template, "jpeg75": cv2.imdecode(encoded, 0), "subpixel": shifted}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--deeppcb-root", type=Path, default=os.getenv("DEEPPCB_ROOT"))
    parser.add_argument("--out", type=Path, default=Path("data/eval/micro_hints_dev.json"))
    args = parser.parse_args()
    if args.deeppcb_root is None:
        parser.error("请指定 --deeppcb-root 或 DEEPPCB_ROOT")
    root = args.deeppcb_root / "PCBData"
    trainval = [line.split() for line in (root / "trainval.txt").read_text().splitlines() if line.strip()]
    selected = []
    for group in ("group13000", "group44000", "group92000"):
        rows = [row for row in trainval if row[0].split("/")[0] == group]
        selected.extend(sorted(rows, key=lambda row: hashlib.sha256(row[0].encode()).digest())[:4])
    if len(selected) != 12:
        parser.error("需要官方 trainval 清单及三个开发组的模板")

    default = load_default_config()
    params = default.to_dict()
    params["detect"]["micro_hints"] = True
    configs = {"default": default, "with_hints": DetectConfig.from_dict(params)}
    injected, negatives, real = defaultdict(Counter), defaultdict(Counter), defaultdict(Counter)
    for image, annotation in selected:
        path = root / image
        template = load_image(path.with_name(path.stem + "_temp.jpg"))
        test = load_image(path.with_name(path.stem + "_test.jpg"))
        gt = [(g.x1, g.y1, g.x2, g.y2) for g in load_gt(root / annotation)]
        for mode, cfg in configs.items():
            result = detect_pair(template, test, cfg)
            boxes = [c.bbox for c in result.candidates]
            real[mode].update(images=1, gt=len(gt), candidates=len(boxes), tp=len(match(boxes, gt, .5)))
            for name, control in controls(template).items():
                result = detect_pair(template, control, cfg)
                negatives[name + "/" + mode].update(images=1, candidates=len(result.candidates),
                                                     gated=int(result.status == "registration_failed"))
            for y, x, sign in injection_sites(template):
                for h, w in ((1, 1), (1, 2), (1, 3), (2, 2)):
                    for contrast in (64, 160):
                        patch = np.s_[y:y+h, x:x+w]
                        changed = template.copy()
                        changed[patch] = np.clip(template[patch].astype(np.int16) + sign * contrast, 0, 255)
                        result = detect_pair(template, changed, cfg)
                        evidence = result.diff_missing if sign == 1 else result.diff_extra
                        hit = bool(result.candidates) and evidence[patch].any()
                        injected[f"{h}x{w}/contrast{contrast}/{mode}"].update(trials=1, hits=int(hit))
    report = {"split": "trainval", "template_ids": [Path(row[0]).stem for row in selected],
              "config_hash": {name: config_hash(cfg) for name, cfg in configs.items()},
              "injections": injected, "negative_controls": negatives, "original_pairs_iou_0.5": real}
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(args.out)


if __name__ == "__main__":
    main()
