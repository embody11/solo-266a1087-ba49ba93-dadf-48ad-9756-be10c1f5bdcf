"""Built-in acceptance scenario for the fibre-cut self-test.

The scenario is a pure script over a :class:`~app.network.Network` instance.
The HTTP layer always runs it on a **private, freshly created** network, so
the self-test can reset to the canonical "both main links up" baseline and
drive the whole cut/restore script without ever touching the live manual
drill state (link status, MAC tables, frame history and host reception
lists).  A failure midway through the script therefore cannot rewrite the
manual drill either: the sandbox instance is simply discarded.

Every step carries two kinds of evidence for the page replay:

* ``frame``  -- the full :meth:`FrameRecord.to_dict` (including per-switch
  hops), so path / flood range / reception counts / stale entries all
  correspond to that exact frame;
* ``snapshot`` -- ``Network.state()`` captured immediately after the step's
  frame, i.e. the main/standby link and port state as it was when that frame
  was sent.  The replay view draws the topology from this snapshot instead
  of from the final live state.
"""

from __future__ import annotations

from typing import Any, Dict, List

from .network import Network


def _checks(frame: dict, loop_free: bool, expect_unreachable: bool) -> Dict[str, bool]:
    if expect_unreachable:
        return {
            "exactly_once": frame["target_receptions"] == 0,
            "unreachable_reported": frame["unreachable_reason"] is not None,
            "loop_free": loop_free,
        }
    return {
        "exactly_once": frame["target_receptions"] == 1,
        "unreachable_reported": frame["unreachable_reason"] is None,
        "loop_free": loop_free,
    }


def run_drill_scenario(net: Network) -> List[Dict[str, Any]]:
    """Run the fixed five-step acceptance script on ``net``.

    The network is reset first so the script always starts from the canonical
    baseline (m12 + m23 up, standby blocking, empty MAC tables).  Returns one
    dict per step in script order; raises ``SimulationError`` if a scripted
    operation is invalid.  The caller owns ``net`` and may discard it.
    """
    net.reset()

    steps: List[Dict[str, Any]] = []

    # Warm up the MAC tables in both directions.  The reported baseline frame
    # is the return frame (T3 -> T1), a known unicast that does not flood.
    baseline1 = net.send_frame("T1", "T3")
    baseline2 = net.send_frame("T3", "T1")
    audit = net.loop_audit()
    steps.append(
        {
            "name": "baseline",
            "description": "双主链路正常，双向学习 T1/T3",
            "event": None,
            "frame": baseline2,
            "extra_frames": [baseline1],
            "checks": _checks(baseline2, audit["loop_free"], False),
            "snapshot": net.state(),
        }
    )

    event = net.cut_main("m23")
    first = net.send_frame("T1", "T3")
    audit = net.loop_audit()
    steps.append(
        {
            "name": "cut-m23",
            "description": "m23 断纤，s13 接管；切换后第一帧 T1 → T3",
            "event": event,
            "frame": first,
            "checks": _checks(first, audit["loop_free"], False),
            "snapshot": net.state(),
        }
    )

    event = net.restore_main("m23")
    first = net.send_frame("T1", "T3")
    audit = net.loop_audit()
    steps.append(
        {
            "name": "restore-m23",
            "description": "m23 恢复，s13 重新阻塞；切换后第一帧 T1 → T3",
            "event": event,
            "frame": first,
            "checks": _checks(first, audit["loop_free"], False),
            "snapshot": net.state(),
        }
    )

    # Warm up T2 in all tables while the chain is complete, so the cut-m12
    # step also has old entries to invalidate.
    net.send_frame("T2", "T1")
    net.send_frame("T1", "T2")
    event = net.cut_main("m12")
    first = net.send_frame("T1", "T2")
    audit = net.loop_audit()
    steps.append(
        {
            "name": "cut-m12",
            "description": "m12 断纤，s13 承载 T1 → T2；切换后第一帧",
            "event": event,
            "frame": first,
            "checks": _checks(first, audit["loop_free"], False),
            "snapshot": net.state(),
        }
    )

    event = net.cut_main("m23")
    isolated = net.send_frame("T1", "T2")
    audit = net.loop_audit()
    steps.append(
        {
            "name": "both-cut",
            "description": "双主链路同时断开，T1 → T2 应判定不可达",
            "event": event,
            "frame": isolated,
            "checks": _checks(isolated, audit["loop_free"], True),
            "snapshot": net.state(),
        }
    )

    # Return the sandbox to the canonical baseline as the script's cleanup.
    # The instance is discarded by the endpoint either way.
    net.restore_main("m12")
    net.restore_main("m23")

    return steps
