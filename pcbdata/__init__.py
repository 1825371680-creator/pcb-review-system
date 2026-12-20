"""DeepPCB 数据适配、划分、合成与样例索引校验（成员 B）。

本包只做数据读取/转换，不包含检测算法。真实数据集事实以
``docs/DATA_NOTES.md`` 的实测结论为准。
"""

from .deeppcb import (
    DEFECT_TYPES,
    POLARITY_GROUP,
    DeepPCBError,
    GTBox,
    Pair,
    load_deeppcb,
    load_gt,
)
from .splits import assign_splits, split_source
from .synthetic import (
    make_blank_image,
    make_mismatch_pair,
    make_noise_image,
    shift_image,
)

__all__ = [
    "DEFECT_TYPES",
    "POLARITY_GROUP",
    "DeepPCBError",
    "GTBox",
    "Pair",
    "load_deeppcb",
    "load_gt",
    "assign_splits",
    "split_source",
    "shift_image",
    "make_mismatch_pair",
    "make_noise_image",
    "make_blank_image",
]
