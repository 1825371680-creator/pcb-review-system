"""真实 pcbvision 适配器。

``pcbvision`` 只在调用适配器方法时导入：因此仅导入 ``pcbapp.api``（或运行
注入 FakeDetector 的 Mock 服务）不会加载 A 的算法模块，Mock 不依赖 A 是否已交付。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any


class CalibrationUnavailable(RuntimeError):
    """当前安装的 pcbvision 未提供 P1 校准能力。"""


class VisionDetector:
    """把架构书 6.1 的 pcbvision 公共 API 映射为 TaskService 所需接口。"""

    # 真实算法可能在 Mock 尚未安装的环境里不存在；服务初始化不应急着导入它。
    defer_config_load = True

    @staticmethod
    def _module():
        import pcbvision  # 延迟导入：模块加载阶段不触碰 A
        return pcbvision

    def load_config(self, path: str | Path):
        return self._module().DetectConfig.from_toml(path)

    def config_from_dict(self, params: dict[str, Any]):
        return self._module().DetectConfig.from_dict(params)

    def detect_pair(self, template, test, cfg, *, id_start: int = 1):
        return self._module().detect_pair(template, test, cfg, id_start=id_start)

    def load_image(self, path: str | Path):
        return self._module().load_image(path)

    def config_hash(self, cfg) -> str:
        return self._module().config_hash(cfg)

    def propose_calibration(self, candidates: list[dict], params: dict,
                            calibration_cfg: dict) -> dict:
        try:
            mod = self._module()
            fn = getattr(mod, "propose_calibration", None)
        except (ImportError, AttributeError) as exc:
            raise CalibrationUnavailable("pcbvision.propose_calibration 不可用") from exc
        if fn is None:
            raise CalibrationUnavailable("pcbvision.propose_calibration 不可用")
        try:
            return fn(candidates, params, calibration_cfg)
        except (ImportError, AttributeError, NotImplementedError) as exc:
            raise CalibrationUnavailable("pcbvision.propose_calibration 不可用") from exc
