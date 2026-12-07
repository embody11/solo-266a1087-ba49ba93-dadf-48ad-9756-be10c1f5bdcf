"""Flask front end for the layer-2 fibre-cut drill."""

from __future__ import annotations

import threading
from typing import Optional

from flask import Flask, jsonify, render_template, request

from .drill import run_drill_scenario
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
    """Run the acceptance scenario on an *isolated* sandbox network.

    The self-test always starts from the canonical double-main-up baseline
    inside a brand-new :class:`Network`.  It never calls ``reset`` or any
    mutating method on the process-wide ``network`` that backs the manual
    drill, so manual cut/restore state, MAC tables and frame records are
    preserved -- even if the script fails halfway.  Requests from another
    page/tab (cut, restore, send frame) keep operating on the live network
    under ``_lock`` and are never overwritten by the drill.

    Each returned step carries the full frame (with hops) and a ``snapshot``
    of the sandbox state captured when that frame was sent; the page replays
    the topology from that snapshot so link status and frame evidence match.
    The top-level ``state``/``topology`` describe the *live manual* network.
    """
    try:
        sandbox = Network()
        steps = run_drill_scenario(sandbox)
    except Exception as exc:  # noqa: BLE001 - any drill failure must be reported
        # The sandbox is local to this request and discarded; the live
        # manual network has not been touched.
        app.logger.exception("self-test scenario failed")
        return jsonify({"ok": False, "error": f"自测执行中断：{exc}"}), 500

    all_pass = all(all(s["checks"].values()) for s in steps)
    with _lock:
        live_state = network.state()
    return jsonify(
        {
            "ok": True,
            "isolated": True,
            "all_pass": all_pass,
            "steps": steps,
            "state": live_state,
            "topology": _topology(),
        }
    )


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=8000, debug=False)
