from datetime import datetime, timedelta

from src.ccounter.camera_guard import decide
from src.ccounter.config import CAM_DEFAULT_ZOOM

NOW = datetime(2026, 12, 29, 12, 0)


def test_sharp_image_is_left_alone():
    assert decide(500, CAM_DEFAULT_ZOOM, None, NOW) == "ok"


def test_sharp_image_with_changed_zoom_only_warns():
    assert decide(500, CAM_DEFAULT_ZOOM + 5, None, NOW) == "zoom_changed"


def test_blurry_image_is_restored():
    assert decide(40, CAM_DEFAULT_ZOOM, None, NOW) == "restore"


def test_blurry_image_respects_cooldown():
    assert decide(40, CAM_DEFAULT_ZOOM, NOW - timedelta(hours=1), NOW) == "cooldown"
    assert decide(40, CAM_DEFAULT_ZOOM, NOW - timedelta(hours=7), NOW) == "restore"
