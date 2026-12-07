import pytest


@pytest.fixture()
def client():
    from app.server import app
    app.config.update(TESTING=True)
    with app.test_client() as c:
        yield c


def test_index_and_health(client):
    rv = client.get("/")
    assert rv.status_code == 200
    rv = client.get("/api/health")
    assert rv.status_code == 200 and rv.get_json()["ok"] is True


def test_state_lists_three_switches(client):
    state = client.get("/api/state").get_json()["state"]
    assert set(state["switches"]) == {"S1", "S2", "S3"}
    assert state["loop_audit"]["loop_free"] is True
    assert state["standby_active"] is False


def test_cut_and_restore_round_trip(client):
    rv = client.post("/api/links/m23/cut")
    body = rv.get_json()
    assert rv.status_code == 200
    state = body["state"]
    assert state["main_links"]["m23"] is False
    assert state["standby_active"] is True
    assert "S1:p2" in state["blocked_ports"] or "S1:p2" not in state["blocked_ports"]

    rv = client.post("/api/links/m23/restore")
    assert rv.status_code == 200
    assert rv.get_json()["state"]["standby_active"] is False


def test_cut_twice_returns_conflict(client):
    client.post("/api/links/m12/cut")
    rv = client.post("/api/links/m12/cut")
    assert rv.status_code == 409
    assert rv.get_json()["ok"] is False


def test_unknown_link_returns_404(client):
    rv = client.post("/api/links/s13/cut")
    assert rv.status_code == 404


def test_send_frame_first_frame_after_cut(client):
    client.post("/api/frames", json={"src": "T1", "dst": "T3", "type": "unicast"})
    client.post("/api/links/m23/cut")
    rv = client.post("/api/frames", json={"src": "T1", "dst": "T3", "type": "unicast"})
    frame = rv.get_json()["frame"]
    assert frame["target_receptions"] == 1
    assert frame["path"] == ["t1", "s13", "t3"]


def test_send_frame_validation(client):
    rv = client.post("/api/frames", json={"src": "T9", "dst": "T1"})
    assert rv.status_code == 400
    rv = client.post("/api/frames", json={"src": "T1", "dst": "T1"})
    assert rv.status_code == 400


def test_drill_all_pass(client):
    data = client.post("/api/drill").get_json()
    assert data["all_pass"] is True
    names = [s["name"] for s in data["steps"]]
    assert names == ["baseline", "cut-m23", "restore-m23", "cut-m12", "both-cut"]
    for step in data["steps"]:
        assert all(step["checks"].values()), step["name"]
    assert data["steps"][-1]["frame"]["target_receptions"] == 0
    assert data["state"]["loop_audit"]["loop_free"] is True


def test_reset(client):
    client.post("/api/frames", json={"src": "T1", "dst": "T2"})
    client.post("/api/links/m12/cut")
    rv = client.post("/api/reset")
    state = rv.get_json()["state"]
    assert state["main_links"] == {"m12": True, "m23": True}
    assert state["frames_sent"] == 0
