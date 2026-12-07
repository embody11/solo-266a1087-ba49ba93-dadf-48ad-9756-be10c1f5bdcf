"""Regression tests for the non-destructive self-test flow.

The drill must run on a private sandbox:

* it always starts from the canonical double-main-up baseline;
* success *or* mid-script failure must not rewrite the live manual drill's
  link state, MAC tables, frame history or host reception records;
* operations submitted from another page/tab while the drill runs keep
  working on the live state and are never overwritten;
* every drill step carries a full frame plus a ``snapshot`` of the topology
  as it was when that frame was sent, so the page can replay the correct
  main/standby link state.
"""

import threading

import pytest

from app.drill import run_drill_scenario
from app.network import Network


@pytest.fixture(autouse=True)
def reset_live_network():
    from app.server import app, network

    app.config.update(TESTING=True)
    network.reset()
    yield network
    network.reset()


@pytest.fixture()
def client():
    from app.server import app

    app.config.update(TESTING=True)
    with app.test_client() as c:
        yield c


def _manual_drill(client):
    """Build the reported manual scenario: cut m23 after exchanging frames."""
    client.post("/api/frames", json={"src": "T1", "dst": "T3", "type": "unicast"})
    cut = client.post("/api/links/m23/cut")
    assert cut.status_code == 200
    frame = client.post("/api/frames", json={"src": "T1", "dst": "T3", "type": "unicast"})
    assert frame.status_code == 200
    return client.get("/api/state").get_json()["state"]


def _mac_signature(state):
    return {
        name: sorted((e["mac"], e["port"], e["epoch"], e["valid"]) for e in sw["mac_table"])
        for name, sw in state["switches"].items()
    }


def test_run_drill_scenario_uses_private_network_only():
    manual = Network()
    manual.send_frame("T1", "T3")
    manual.cut_main("m23")
    manual.send_frame("T1", "T3")

    sandbox = Network()
    steps = run_drill_scenario(sandbox)

    assert [s["name"] for s in steps] == [
        "baseline",
        "cut-m23",
        "restore-m23",
        "cut-m12",
        "both-cut",
    ]
    assert all(all(s["checks"].values()) for s in steps)
    # The manual network is exactly as the user left it.
    assert manual.main_up == {"m12": True, "m23": False}
    assert manual.frame_counter == 2
    assert len(manual.history) == 2
    assert manual.state()["learning_epoch"] == 1


def test_drill_preserves_manual_links_mac_tables_and_records(client):
    before = _manual_drill(client)
    assert before["main_links"] == {"m12": True, "m23": False}
    assert before["standby_active"] is True
    before_macs = _mac_signature(before)
    before_history = [(f["frame_id"], f["src"], f["dst"], list(f["path"])) for f in before["history"]]
    before_hosts = {name: dict(h) for name, h in before["hosts"].items()}
    before_epoch = before["learning_epoch"]
    before_frames_sent = before["frames_sent"]

    rv = client.post("/api/drill")
    assert rv.status_code == 200
    data = rv.get_json()
    assert data["ok"] is True
    assert data["isolated"] is True
    assert data["all_pass"] is True

    # The drill response's top-level state is the live manual network, not
    # the sandbox's final (both-restored) state.
    assert data["state"]["main_links"] == {"m12": True, "m23": False}

    after = client.get("/api/state").get_json()["state"]
    assert after["main_links"] == {"m12": True, "m23": False}
    assert after["standby_active"] is True
    assert after["learning_epoch"] == before_epoch
    assert after["frames_sent"] == before_frames_sent
    assert _mac_signature(after) == before_macs
    assert [(f["frame_id"], f["src"], f["dst"], list(f["path"])) for f in after["history"]] == before_history
    assert {name: dict(h) for name, h in after["hosts"].items()} == before_hosts
    # The newest manual record is still the post-cut T1 -> T3 frame via s13.
    newest = after["history"][0]
    assert (newest["src"], newest["dst"]) == ("T1", "T3")
    assert newest["path"] == ["t1", "s13", "t3"]


def test_drill_steps_carry_frame_time_topology_snapshots(client):
    data = client.post("/api/drill").get_json()
    by_name = {s["name"]: s for s in data["steps"]}

    expected_topology = {
        "baseline": (True, True, False),
        "cut-m23": (True, False, True),
        "restore-m23": (True, True, False),
        "cut-m12": (False, True, True),
        "both-cut": (False, False, True),
    }
    for name, (m12_up, m23_up, standby) in expected_topology.items():
        step = by_name[name]
        snap = step["snapshot"]
        assert snap["main_links"]["m12"] is m12_up, name
        assert snap["main_links"]["m23"] is m23_up, name
        assert snap["standby_active"] is standby, name
        # Full hop detail is embedded for the replay result panel.
        assert step["frame"]["hops"], name

    baseline = by_name["baseline"]["snapshot"]
    assert "S1:p2" in baseline["blocked_ports"]
    assert "S3:p2" in baseline["blocked_ports"]
    assert baseline["loop_audit"]["loop_free"] is True

    cut_m23 = by_name["cut-m23"]
    assert cut_m23["frame"]["path"] == ["t1", "s13", "t3"]
    snap = cut_m23["snapshot"]
    assert next(p for p in snap["switches"]["S2"]["ports"] if p["port"] == "p2")["state"] == "DOWN"
    assert next(p for p in snap["switches"]["S1"]["ports"] if p["port"] == "p2")["state"] == "FORWARDING"

    cut_m12 = by_name["cut-m12"]
    assert cut_m12["frame"]["path"] == ["t1", "s13", "m23", "t2"]
    snap = cut_m12["snapshot"]
    assert next(p for p in snap["switches"]["S1"]["ports"] if p["port"] == "p1")["state"] == "DOWN"
    assert next(p for p in snap["switches"]["S2"]["ports"] if p["port"] == "p1")["state"] == "DOWN"

    both = by_name["both-cut"]
    frame = both["frame"]
    assert frame["target_receptions"] == 0
    assert frame["unreachable_reason"] is not None
    snap = both["snapshot"]
    assert snap["main_links"] == {"m12": False, "m23": False}
    assert next(p for p in snap["switches"]["S2"]["ports"] if p["port"] == "p1")["state"] == "DOWN"
    assert next(p for p in snap["switches"]["S2"]["ports"] if p["port"] == "p2")["state"] == "DOWN"
    assert next(p for p in snap["switches"]["S3"]["ports"] if p["port"] == "p1")["state"] == "DOWN"
    # The standby bypass is still forwarding in the double-cut snapshot.
    assert next(p for p in snap["switches"]["S1"]["ports"] if p["port"] == "p2")["state"] == "FORWARDING"
    assert snap["loop_audit"]["active_switch_edges"] == ["s13"]


def test_drill_failure_mid_script_leaves_live_manual_state(client, monkeypatch):
    before = _manual_drill(client)
    from app import server

    def boom(_net):
        raise RuntimeError("simulated mid-script failure")

    monkeypatch.setattr(server, "run_drill_scenario", boom)
    rv = client.post("/api/drill")
    assert rv.status_code == 500
    body = rv.get_json()
    assert body["ok"] is False
    assert "自测执行中断" in body["error"]

    after = client.get("/api/state").get_json()["state"]
    assert after["main_links"] == {"m12": True, "m23": False}
    assert after["learning_epoch"] == before["learning_epoch"]
    assert after["frames_sent"] == before["frames_sent"]
    assert _mac_signature(after) == _mac_signature(before)


def test_concurrent_manual_page_ops_during_drill_are_not_overwritten():
    """Another page cuts/restores/sends while drills run on sandbox nets."""
    from app.server import app

    app.config.update(TESTING=True)
    errors = []

    def new_client():
        return app.test_client()

    # Manual starting state on the shared live network: m23 cut.
    live = new_client()
    rv = live.post("/api/links/m23/cut")
    assert rv.status_code == 200

    def drill_worker():
        try:
            c = new_client()
            for _ in range(3):
                rv = c.post("/api/drill")
                assert rv.status_code == 200
                assert rv.get_json()["all_pass"] is True
        except Exception as exc:  # pragma: no cover - reported via errors
            errors.append(exc)

    def manual_worker():
        try:
            c = new_client()
            for i in range(12):
                # Another page exercising cut/restore on m12 plus frames.
                if i % 2 == 0:
                    assert c.post("/api/links/m12/cut").status_code == 200
                    f = c.post("/api/frames", json={"src": "T1", "dst": "T2"}).get_json()["frame"]
                    assert f["target_receptions"] == 0  # both mains down at that instant
                    assert c.post("/api/links/m12/restore").status_code == 200
                else:
                    rv = c.post("/api/frames", json={"src": "T2", "dst": "T1"})
                    assert rv.status_code == 200
                assert c.get("/api/state").status_code == 200
        except Exception as exc:  # pragma: no cover
            errors.append(exc)

    threads = [threading.Thread(target=drill_worker), threading.Thread(target=manual_worker)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)

    assert not errors, errors
    state = new_client().get("/api/state").get_json()["state"]
    # The manual m23 cut survived every sandbox drill; m12 was restored by
    # the other page's last even iteration... (loop ends on i=11, a frame).
    assert state["main_links"]["m23"] is False
    assert state["main_links"]["m12"] is True
    # 6 cut+frame+restore cycles add 6 frames; 6 odd iterations add 6 frames.
    assert state["frames_sent"] == 12
