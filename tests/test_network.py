"""Acceptance tests for the layer-2 switching model.

Run with:  python -m pytest -q
"""

import pytest

from app.network import MAIN_LINKS, Network, SimulationError


def delivery_to(frame, dst):
    return frame["target_receptions"] if frame["dst"] == dst else None


def test_first_frame_before_any_learning_floods_to_target():
    net = Network()
    frame = net.send_frame("T1", "T3")
    assert frame["target_receptions"] == 1
    assert "t3" in frame["path"]
    assert set(frame["flood_switches"]) == {"S1", "S2", "S3"}


def test_known_unicast_is_not_flooded():
    net = Network()
    net.send_frame("T1", "T3")
    frame = net.send_frame("T3", "T1")
    assert frame["target_receptions"] == 1
    assert frame["flood_switches"] == []
    assert frame["path"] == ["t3", "m23", "m12", "t1"]


def test_cut_m23_uses_standby_and_first_frame_reaches_target():
    net = Network()
    net.send_frame("T1", "T3")
    net.send_frame("T3", "T1")
    # S1 still has T3 on p1 (m12, physically up) - the stale entry.
    assert net.switches["S1"].mac_table["02:00:00:00:00:03"]["port"] == "p1"

    net.cut_main("m23")
    first = net.send_frame("T1", "T3")
    assert first["target_receptions"] == 1
    assert first["path"] == ["t1", "s13", "t3"]
    assert first["unreachable_reason"] is None

    stale = [e for e in first["stale_entries"] if e["port_state"] == "FORWARDING"]
    assert stale, "expected at least one stale entry whose old port is still up"
    assert net.port_state("S1", "p1") == "FORWARDING"


def test_restore_m23_switches_back_and_first_frame_reaches_target():
    net = Network()
    net.send_frame("T1", "T3")
    net.cut_main("m23")
    net.send_frame("T1", "T3")

    net.restore_main("m23")
    first = net.send_frame("T1", "T3")
    assert first["target_receptions"] == 1
    assert first["path"] == ["t1", "m12", "m23", "t3"]
    assert net.port_state("S1", "p2") == "BLOCKING"
    assert net.port_state("S3", "p2") == "BLOCKING"


def test_cut_m12_uses_standby_for_t2():
    net = Network()
    net.send_frame("T2", "T1")
    net.send_frame("T1", "T2")
    net.cut_main("m12")
    first = net.send_frame("T1", "T2")
    assert first["target_receptions"] == 1
    assert first["path"] == ["t1", "s13", "m23", "t2"]
    # S2 learned T2 on t2 in the previous epoch; the entry is stale.
    assert any(e["mac"] == "02:00:00:00:00:02" for e in first["stale_entries"])


def test_both_main_links_cut_leaves_t2_isolated():
    net = Network()
    net.cut_main("m12")
    net.cut_main("m23")
    frame = net.send_frame("T1", "T2")
    assert frame["target_receptions"] == 0
    assert frame["unreachable_reason"] is not None
    assert net.port_state("S3", "p2") == "FORWARDING"  # standby still usable
    # T1 and T3 stay connected through the standby
    frame = net.send_frame("T1", "T3")
    assert frame["target_receptions"] == 1
    assert frame["path"] == ["t1", "s13", "t3"]


def test_every_topology_state_is_loop_free():
    net = Network()
    states = []
    states.append(net.loop_audit())
    for link in MAIN_LINKS:
        net.cut_main(link)
        states.append(net.loop_audit())
    for link in MAIN_LINKS:
        net.restore_main(link)
        states.append(net.loop_audit())
    assert all(s["loop_free"] for s in states)


def test_forwarding_graph_never_contains_a_cycle():
    net = Network()
    net.send_frame("T1", "T2")
    for link in MAIN_LINKS:
        net.cut_main(link)
        net.send_frame("T1", "T2")
        net.restore_main(link)
    for event in net.events:
        assert event["learning_epoch"] >= 1
    assert net.loop_audit()["loop_free"]


def test_blocking_ports_never_carry_frames():
    net = Network()
    net.send_frame("T1", "T3")
    # With both main links up the standby ports are blocking.
    assert net.port_state("S1", "p2") == "BLOCKING"
    assert net.port_state("S3", "p2") == "BLOCKING"
    frame = net.send_frame("T1", "T3")
    assert "s13" not in frame["path"]


def test_broadcast_floods_to_all_reachable_terminals():
    net = Network()
    net.send_frame("T1", "T2")
    frame = net.send_frame("T1", None, "broadcast")
    assert set(frame["delivered_to"]) == {"T2", "T3"}
    assert frame["target_receptions"] == 2


def test_errors_for_unknown_terminals_and_bad_actions():
    net = Network()
    with pytest.raises(SimulationError):
        net.send_frame("T9", "T1")
    with pytest.raises(SimulationError):
        net.cut_main("s13")
    with pytest.raises(SimulationError):
        net.restore_main("m12")


def test_reset_clears_learning_and_topology():
    net = Network()
    net.send_frame("T1", "T2")
    net.cut_main("m12")
    net.reset()
    assert net.state()["main_links"] == {"m12": True, "m23": True}
    assert all(not sw.mac_table for sw in net.switches.values())
    assert net.state()["frames_sent"] == 0
