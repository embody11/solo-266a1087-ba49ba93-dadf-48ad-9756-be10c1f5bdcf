"""Flask front end for the layer-2 fibre-cut drill."""

from __future__ import annotations

import threading
from typing import Optional

from flask import Flask, jsonify, render_template, request

from .network import (
    LINKS,
    MAIN_LINKS,
    STANDBY_LINK,
    SWITCHES,
    SWITCH_PORTS,
    Network,
    SimulationError,
)

app = Flask(__name__)
app.json.sort_keys = False

network = Network()
_lock = threading.Lock()


def _topology() -> dict:
    return {
        "switches": list(SWITCHES),
        "switch_ports": {sw: list(SWITCH_PORTS[sw]) for sw in SWITCHES},
        "links": {name: list(ends) for name, ends in LINKS.items()},
        "main_links": list(MAIN_LINKS),
        "standby_link": STANDBY_LINK,
        "terminals": {
            "T1": {"switch": "S1", "port": "t1", "mac": "02:00:00:00:00:01"},
            "T2": {"switch": "S2", "port": "t2", "mac": "02:00:00:00:00:02"},
            "T3": {"switch": "S3", "port": "t3", "mac": "02:00:00:00:00:03"},
        },
    }


def _payload(**extra) -> dict:
    body = {
        "ok": True,
        "state": network.state(),
        "topology": _topology(),
    }
    body.update(extra)
    return body


@app.get("/")
def index():
    return render_template("index.html")


@app.get("/api/health")
def health():
    return jsonify({"ok": True})


@app.get("/api/state")
def get_state():
    with _lock:
        return jsonify(_payload())


@app.post("/api/frames")
def post_frame():
    data = request.get_json(silent=True) or {}
    src = data.get("src")
    dst = data.get("dst")
    frame_type = data.get("type", "unicast")
    if frame_type not in ("unicast", "broadcast"):
        return jsonify({"ok": False, "error": "type must be unicast or broadcast"}), 400
    if src not in ("T1", "T2", "T3"):
        return jsonify({"ok": False, "error": f"unknown source {src!r}"}), 400
    if frame_type == "unicast":
        if dst not in ("T1", "T2", "T3"):
            return jsonify({"ok": False, "error": f"unknown destination {dst!r}"}), 400
        if src == dst:
            return jsonify(
                {"ok": False, "error": "destination must differ from source"}
            ), 400
    if frame_type == "broadcast":
        dst = None
    try:
        with _lock:
            frame = network.send_frame(src, dst, frame_type)
            return jsonify(_payload(frame=frame))
    except SimulationError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400


@app.post("/api/links/<link>/<action>")
def post_link(link: str, action: str):
    if link not in MAIN_LINKS:
        return jsonify({"ok": False, "error": f"{link!r} is not a main link"}), 404
    if action not in ("cut", "restore"):
        return jsonify({"ok": False, "error": f"unknown action {action!r}"}), 404
    try:
        with _lock:
            if action == "cut":
                event = network.cut_main(link)
            else:
                event = network.restore_main(link)
            return jsonify(_payload(event=event))
    except SimulationError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 409


@app.post("/api/reset")
def post_reset():
    with _lock:
        network.reset()
        return jsonify(_payload())


@app.post("/api/drill")
def post_drill():
    """Run the acceptance scenario and return each step's first frames.

    Each *switch* step sends exactly one frame immediately after the fibre
    event, so the reported frame is literally the first frame after the
    switch.  The stale-entry evidence shows whether the old MAC entry still
    pointed at a forwarding port while the frame was re-flooded correctly.
    """

    def summary(frame: dict) -> dict:
        return {
            "frame_id": frame["frame_id"],
            "src": frame["src"],
            "dst": frame["dst"],
            "path": frame["path"],
            "target_routes": frame["target_routes"],
            "delivered_to": frame["delivered_to"],
            "target_receptions": frame["target_receptions"],
            "flood_switches": frame["flood_switches"],
            "flood_links": frame["flood_links"],
            "stale_entries": frame["stale_entries"],
            "loops_prevented": frame["loops_prevented"],
            "unreachable_reason": frame["unreachable_reason"],
        }

    def checks(step: dict, expect_unreachable: bool) -> dict:
        frame = step["frame"]
        loop_ok = loop_audit["loop_free"]
        if expect_unreachable:
            return {
                "exactly_once": frame["target_receptions"] == 0,
                "unreachable_reported": frame["unreachable_reason"] is not None,
                "loop_free": loop_ok,
            }
        return {
            "exactly_once": frame["target_receptions"] == 1,
            "unreachable_reported": frame["unreachable_reason"] is None,
            "loop_free": loop_ok,
        }

    steps = []
    with _lock:
        network.reset()

        # Warm up the MAC tables in both directions.
        baseline1 = network.send_frame("T1", "T3")
        baseline2 = network.send_frame("T3", "T1")
        loop_audit = network.loop_audit()
        step = {
            "name": "baseline",
            "description": "双主链路正常，双向学习 T1/T3",
            "event": None,
            "frame": summary(baseline2),
            "extra_frames": [summary(baseline1)],
        }
        step["checks"] = checks(step, expect_unreachable=False)
        steps.append(step)

        event = network.cut_main("m23")
        first = network.send_frame("T1", "T3")
        loop_audit = network.loop_audit()
        step = {
            "name": "cut-m23",
            "description": "m23 断纤，s13 接管；切换后第一帧 T1 → T3",
            "event": event,
            "frame": summary(first),
        }
        step["checks"] = checks(step, expect_unreachable=False)
        steps.append(step)

        event = network.restore_main("m23")
        first = network.send_frame("T1", "T3")
        loop_audit = network.loop_audit()
        step = {
            "name": "restore-m23",
            "description": "m23 恢复，s13 重新阻塞；切换后第一帧 T1 → T3",
            "event": event,
            "frame": summary(first),
        }
        step["checks"] = checks(step, expect_unreachable=False)
        steps.append(step)

        # Warm up T2 in all tables while the chain is complete, so the
        # cut-m12 step also has old entries to invalidate.
        network.send_frame("T2", "T1")
        network.send_frame("T1", "T2")
        event = network.cut_main("m12")
        first = network.send_frame("T1", "T2")
        loop_audit = network.loop_audit()
        step = {
            "name": "cut-m12",
            "description": "m12 断纤，s13 承载 T1 → T2；切换后第一帧",
            "event": event,
            "frame": summary(first),
        }
        step["checks"] = checks(step, expect_unreachable=False)
        steps.append(step)

        event = network.cut_main("m23")
        isolated = network.send_frame("T1", "T2")
        loop_audit = network.loop_audit()
        step = {
            "name": "both-cut",
            "description": "双主链路同时断开，T1 → T2 应判定不可达",
            "event": event,
            "frame": summary(isolated),
        }
        step["checks"] = checks(step, expect_unreachable=True)
        steps.append(step)
        network.restore_main("m12")
        network.restore_main("m23")

        all_pass = all(all(s["checks"].values()) for s in steps)
        return jsonify({
            "ok": True,
            "all_pass": all_pass,
            "steps": steps,
            "state": network.state(),
            "topology": _topology(),
        })


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=8000, debug=False)
