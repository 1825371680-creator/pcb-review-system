"""pcbvision：PCB 裸板差异筛查视觉算法包（成员 A）。

对外仅导出（架构书 6.1）：
    DetectConfig, config_hash, detect_pair, load_image, ImageValidationError,
    DetectionResult, RegistrationInfo, Candidate, propose_calibration
"""

from .calibrate import propose_calibration
from .config import DetectConfig, config_hash
from .detect import detect_pair
from .errors import ImageValidationError
from .imageio import load_image
from .types import Candidate, DetectionResult, RegistrationInfo

__all__ = [
    "DetectConfig",
    "config_hash",
    "detect_pair",
    "load_image",
    "ImageValidationError",
    "DetectionResult",
    "RegistrationInfo",
    "Candidate",
    "propose_calibration",
]
