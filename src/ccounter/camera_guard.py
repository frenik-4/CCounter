"""
Håller trafikkameran på de inställningar som ställdes in för hand 2026-12-29
(zoom, fokus, autofokus av, exponering) och återställer dem när bilden blivit
suddig. Körs via cron i dagsljus.

Regler:
- Nattbild (IR) bedöms inte.
- Skarp bild rörs aldrig, även om värdena avviker (någon kan ha justerat med
  flit). Avviker zoomen skickas en notis, eftersom räknelinjerna då ligger fel.
- Suddig bild: återställ till standard, högst en gång per COOLDOWN så att dimma
  och blöt väg inte får kameran att flyttas om och om igen.
"""

import argparse
import json
import os
import time
from datetime import datetime, timedelta

from src.ccounter.config import CAM_DEFAULT_FOCUS, CAM_DEFAULT_ZOOM, FOCUS_REGION
from src.ccounter.health_check import BLUR_THRESHOLD, send_notification
from src.ccounter.reolink_client import (
    _post,
    get_snapshot,
    get_zoom_focus,
    is_ir_mode,
    login,
    logout,
    measure_sharpness,
    set_focus_pos,
    set_isp,
)

STATE_PATH = "data/camera_guard_state.json"
LOG_PATH = "data/camera_guard.log"

DEFAULT_ISP = {"exposure": "Anti-Smearing", "backLight": "Off", "nr3d": 1}
COOLDOWN = timedelta(hours=6)
# Fokusmotorn har glapp: närma sig alltid målet underifrån.
FOCUS_APPROACH = 15


def decide(
    sharpness: float,
    zoom: int,
    last_restore: datetime | None,
    now: datetime,
) -> str:
    """Returnerar "ok", "zoom_changed", "restore" eller "cooldown"."""
    if sharpness >= BLUR_THRESHOLD:
        return "ok" if zoom == CAM_DEFAULT_ZOOM else "zoom_changed"
    if last_restore and now - last_restore < COOLDOWN:
        return "cooldown"
    return "restore"


def log(message: str) -> None:
    line = f"{datetime.now().isoformat(timespec='seconds')} {message}"
    print(line)
    os.makedirs(os.path.dirname(LOG_PATH) or ".", exist_ok=True)
    with open(LOG_PATH, "a") as f:
        f.write(line + "\n")


def load_state() -> dict:
    if not os.path.exists(STATE_PATH):
        return {}
    with open(STATE_PATH) as f:
        return json.load(f)


def save_state(state: dict) -> None:
    os.makedirs(os.path.dirname(STATE_PATH) or ".", exist_ok=True)
    with open(STATE_PATH, "w") as f:
        json.dump(state, f, indent=2)


def _command(token: str, cmd: str, param: dict) -> bool:
    result = _post(cmd, [{"cmd": cmd, "action": 0, "param": param}], token)
    if result[0].get("code") != 0:
        log(f"  Kameran nekade {cmd}: {result[0].get('error')}")
        return False
    return True


def restore(token: str) -> bool:
    """Returnerar True bara om kameran godtog allt och läser tillbaka standardläget."""
    accepted = [
        _command(token, "SetAutoFocus", {"AutoFocus": {"channel": 0, "disable": 1}}),
        set_isp(token, DEFAULT_ISP),
    ]
    if get_zoom_focus(token)["zoom"]["pos"] != CAM_DEFAULT_ZOOM:
        accepted.append(
            _command(
                token,
                "StartZoomFocus",
                {"ZoomFocus": {"channel": 0, "op": "ZoomPos", "pos": CAM_DEFAULT_ZOOM}},
            )
        )
        time.sleep(8)
    accepted.append(set_focus_pos(token, CAM_DEFAULT_FOCUS - FOCUS_APPROACH))
    time.sleep(3)
    accepted.append(set_focus_pos(token, CAM_DEFAULT_FOCUS))
    time.sleep(4)

    current = get_zoom_focus(token)
    position = (current["zoom"]["pos"], current["focus"]["pos"])
    return all(accepted) and position == (CAM_DEFAULT_ZOOM, CAM_DEFAULT_FOCUS)


def check(token: str, now: datetime, dry_run: bool) -> None:
    if is_ir_mode(get_snapshot(token)):
        log("IR/nattläge - ingen bedömning.")
        return

    sharpness = measure_sharpness(token, FOCUS_REGION)
    current = get_zoom_focus(token)
    zoom, focus = current["zoom"]["pos"], current["focus"]["pos"]

    state = load_state()
    last = state.get("last_restore")
    action = decide(sharpness, zoom, datetime.fromisoformat(last) if last else None, now)
    log(f"zoom={zoom} fokus={focus} skärpa={sharpness:.0f} -> {action}")
    if dry_run:
        return

    if action == "zoom_changed" and state.get("notified_zoom") != zoom:
        # Kom notisen inte fram sparas inget, så att nästa körning försöker igen.
        if send_notification(
            f"Trafikkamerans zoom är {zoom} i stället för {CAM_DEFAULT_ZOOM}. "
            "Bilden är skarp så den är orörd, men räknelinjerna kan ligga fel."
        ):
            state["notified_zoom"] = zoom
    elif action == "ok":
        state.pop("notified_zoom", None)
        state.pop("notified_failure", None)
    elif action == "restore":
        restored = restore(token)
        after = measure_sharpness(token, FOCUS_REGION)
        log(f"  Återställning {'klar' if restored else 'MISSLYCKADES'}: skärpa {sharpness:.0f} -> {after:.0f}")
        if restored:
            state["last_restore"] = now.isoformat(timespec="seconds")
            state.pop("notified_failure", None)
            outcome = "nu skarp" if after >= BLUR_THRESHOLD else "fortfarande suddig"
            send_notification(
                f"Trafikkameran var suddig (zoom {zoom}, fokus {focus}). "
                f"Återställde standardläget, bilden är {outcome}."
            )
        elif not state.get("notified_failure"):
            # Ingen spärr vid misslyckande: nästa körning försöker igen.
            if send_notification(
                f"Trafikkameran är suddig och kunde inte återställas (zoom {zoom}, fokus {focus})."
            ):
                state["notified_failure"] = True

    save_state(state)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true", help="bedöm utan att ändra något")
    args = parser.parse_args()

    try:
        token = login()
    except Exception as exc:
        log(f"Kunde inte nå kameran: {exc}")
        return

    try:
        check(token, datetime.now(), args.dry_run)
    finally:
        logout(token)


if __name__ == "__main__":
    main()
