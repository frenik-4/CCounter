from datetime import datetime, timedelta

import pytest

from src.ccounter import camera_guard
from src.ccounter.camera_guard import decide
from src.ccounter.config import CAM_DEFAULT_FOCUS, CAM_DEFAULT_ZOOM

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


@pytest.fixture
def camera(monkeypatch):
    """Falsk kamera: state och notiser samlas i en dict, inget når nätverket."""
    fake = {"zoom": CAM_DEFAULT_ZOOM, "focus": 300, "sharpness": 40, "accepts": True,
            "delivers": True, "state": {}, "sent": []}

    def move(token, pos):
        if fake["accepts"]:
            fake["focus"] = pos
        return fake["accepts"]

    def notify(message):
        fake["sent"].append(message)
        return fake["delivers"]

    for name, value in {
        "get_snapshot": lambda token: None,
        "is_ir_mode": lambda image: False,
        "measure_sharpness": lambda token, region: fake["sharpness"],
        "get_zoom_focus": lambda token: {"zoom": {"pos": fake["zoom"]}, "focus": {"pos": fake["focus"]}},
        "set_focus_pos": move,
        "set_isp": lambda token, fields: True,
        "_command": lambda token, cmd, param: True,
        "send_notification": notify,
        "load_state": lambda: dict(fake["state"]),
        "save_state": lambda state: fake.update(state=state),
        "log": lambda message: None,
    }.items():
        monkeypatch.setattr(camera_guard, name, value)
    monkeypatch.setattr(camera_guard.time, "sleep", lambda seconds: None)
    return fake


def test_successful_restore_starts_cooldown(camera):
    camera_guard.check("t", NOW, dry_run=False)
    assert camera["focus"] == CAM_DEFAULT_FOCUS
    assert "last_restore" in camera["state"]


def test_rejected_restore_is_reported_once_and_retried(camera):
    camera["accepts"] = False
    camera_guard.check("t", NOW, dry_run=False)
    camera_guard.check("t", NOW + timedelta(minutes=15), dry_run=False)
    assert "last_restore" not in camera["state"]
    assert len(camera["sent"]) == 1
    assert "kunde inte" in camera["sent"][0]


def test_undelivered_zoom_warning_is_sent_again(camera):
    camera.update(sharpness=500, zoom=CAM_DEFAULT_ZOOM + 5, delivers=False)
    camera_guard.check("t", NOW, dry_run=False)
    camera["delivers"] = True
    camera_guard.check("t", NOW, dry_run=False)
    camera_guard.check("t", NOW, dry_run=False)
    assert len(camera["sent"]) == 2
