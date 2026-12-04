import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from harness import Ridge  # noqa: E402

# 拍板后用 TELEMRIDGE_EXPIRY_ARM=keep|void 钉死产品必须落的侧；默认 adaptive 只判互斥。
ARM_PIN = os.environ.get("TELEMRIDGE_EXPIRY_ARM", "adaptive").strip().lower()


@pytest.fixture()
def ridge(tmp_path):
    """每用例一套全新 sqlite 库 + 真实 FastAPI 路由（TestClient，无网络/无 docker）。"""
    rg = Ridge(tmp_path / "ridge.db")
    yield rg


def expected_arm_or_none() -> str | None:
    return ARM_PIN if ARM_PIN in ("keep", "void") else None


def assert_arm(verdict: dict) -> str:
    """所有用例共用：先查错账，再（可选）对拍钉死侧，返回实际落侧。"""
    assert verdict["problems"] == [], (
        "超窗账对不平（arm=%s）：\n  - %s"
        % (verdict["arm"], "\n  - ".join(verdict["problems"]))
    )
    pin = expected_arm_or_none()
    if pin is not None:
        assert verdict["arm"] == pin, (
            f"TELEMRIDGE_EXPIRY_ARM={pin} 钉死，实际落侧 {verdict['arm']}"
        )
    assert verdict["arm"] in ("keep", "void"), f"未知落侧 {verdict['arm']}"
    return verdict["arm"]
