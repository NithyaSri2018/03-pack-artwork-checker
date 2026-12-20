"""The review flow from the brief: v1 rejected by reviewers, v2 approved through every step, permissions, timings, tamper checks."""
import sqlite3

import pytest
from fastapi.testclient import TestClient

from app.config import ARTWORK_DIR, DB_PATH, FILES_DIR
from app.main import app


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


def login(client, name):
    users = client.get("/api/users").json()
    u = next(u for u in users if u["name"].startswith(name))
    r = client.post("/api/login", json={"user_id": u["id"]}).json()
    return {"Authorization": "Bearer " + r["token"]}, r["user"]


def upload(client, who, filename, artwork_id=""):
    h, _ = login(client, who)
    with open(ARTWORK_DIR / filename, "rb") as fh:
        return client.post("/api/artworks", files={"file": (filename, fh, "image/png")}, data={"artwork_id": artwork_id}, headers=h)


def act(client, who, code, n, kind, comment=""):
    h, _ = login(client, who)
    return client.post(f"/api/artworks/{code}/versions/{n}/{kind}", json={"comment": comment}, headers=h)


def state(client, code="A02"):
    return client.get(f"/api/artworks/{code}").json()


def test_full_review_flow(client):
    # v1 (has the wrong MRP) uploaded by a designer; the checker already flags it
    r = upload(client, "Asha", "A02_Rosemary_Hair_Growth_Oil.png")
    assert r.status_code == 200 and r.json() == {"artwork": "A02", "version": 1, "check": r.json()["check"]}
    assert r.json()["check"]["verdict"] == "FAIL"

    # permissions: not logged in, wrong role, out of turn, uploader, missing comment
    assert client.post("/api/artworks/A02/versions/1/approve", json={}).status_code == 401
    assert act(client, "Asha", "A02", 1, "approve").status_code == 403            # designers can never approve
    assert act(client, "Ravi", "A02", 1, "approve").status_code == 403            # regulatory, but it is the design lead's turn
    assert act(client, "Qasim", "A02", 1, "reject", "no").status_code == 403
    assert act(client, "Lena", "A02", 1, "reject", "   ").status_code == 400      # comment required
    assert upload(client, "Vik", "A02_Rosemary_Hair_Growth_Oil.png").status_code == 403  # vendor cannot upload

    # design lead approves, brand manager rejects with a comment -> back to design
    assert act(client, "Lena", "A02", 1, "approve").status_code == 200
    assert act(client, "Lena", "A02", 1, "approve").status_code == 403            # cannot approve twice / out of turn
    r = act(client, "Bina", "A02", 1, "reject", "MRP is wrong (499, should be 449)")
    assert r.status_code == 200
    v1 = state(client)["versions"][0]
    assert v1["status"] == "REJECTED" and v1["rejection"]["comment"].startswith("MRP")
    assert state(client)["waiting_on"].startswith("Designer")
    assert act(client, "Ravi", "A02", 1, "approve").status_code == 409            # a rejected version cannot continue

    # v2 uploaded: approvals restart from step 1
    r = upload(client, "Asha", "A02_v2_Rosemary_Hair_Growth_Oil.png")
    assert r.json()["version"] == 2 and r.json()["check"]["verdict"] == "PASS"
    s = state(client)
    assert s["versions"][1]["approvals"] == [] and s["versions"][1]["current_step"] == "design_lead"
    assert s["ready_version"] is None

    # the chain, in order; nobody can skip ahead
    assert act(client, "Bina", "A02", 2, "approve").status_code == 403
    for who in ("Lena", "Bina", "Ravi", "Qasim"):
        assert act(client, who, "A02", 2, "approve", "ok").status_code == 200
        assert state(client)["ready_version"] is None                              # not ready until the 5th human approval
    assert act(client, "Vik", "A02", 2, "approve").status_code == 200
    s = state(client)
    assert s["ready_version"] == 2 and s["status"] == "READY_TO_PRINT" and s["waiting_on"] is None
    assert act(client, "Vik", "A02", 2, "approve").status_code == 409

    # timings and history
    v2 = s["versions"][1]
    assert [a["step"] for a in v2["approvals"]] == ["design_lead", "brand_manager", "regulatory", "quality", "print_vendor"]
    assert all(a["duration_s"] >= 0 for a in v2["approvals"]) and v2["total_review_s"] >= 0
    assert [e["type"] for e in s["timeline"]].count("UPLOADED") == 2
    assert client.get("/api/audit/verify").json()["ok"] is True

    # reports
    csv_text = client.get("/api/artworks/A02/versions/1/report.csv").text
    assert "MRP_MISMATCH" in csv_text and csv_text.startswith("artwork,error_type,detail")
    assert "NONE" in client.get("/api/artworks/A02/versions/2/report.csv").text


def test_uploader_cannot_approve_own_version(client):
    # a design lead uploads (allowed) -> then cannot approve their own upload even though step 1 is their role
    assert upload(client, "Lena", "A08_Hyaluronic_Moisturiser.png").status_code == 200
    r = act(client, "Lena", "A08", 1, "approve")
    assert r.status_code == 403 and "uploaded" in r.json()["detail"]
    assert act(client, "Lena", "A08", 1, "reject", "self-review").status_code == 200  # but rejecting is harmless


def test_new_version_supersedes_and_only_one_ready(client):
    # A02 v2 is ready. Upload v3 and finish it: v2 must become superseded.
    assert upload(client, "Dev", "A02_v2_Rosemary_Hair_Growth_Oil.png", "A02").json()["version"] == 3
    assert state(client)["ready_version"] == 2                                    # v2 stays final until v3 is fully approved
    for who in ("Lena", "Bina", "Ravi", "Qasim", "Vik"):
        assert act(client, who, "A02", 3, "approve").status_code == 200
    s = state(client)
    assert s["ready_version"] == 3
    assert [v["status"] for v in s["versions"]] == ["REJECTED", "SUPERSEDED", "READY_TO_PRINT"]
    assert sum(v["status"] == "READY_TO_PRINT" for v in s["versions"]) == 1


def test_in_review_version_is_superseded_by_new_upload(client):
    assert upload(client, "Asha", "A12_Vitamin_C_Day_Cream.png").status_code == 200
    assert upload(client, "Asha", "A12_Vitamin_C_Day_Cream.png").json()["version"] == 2
    assert act(client, "Lena", "A12", 1, "approve").status_code == 409


def test_tampering_is_detected(client):
    assert client.get("/api/audit/verify").json()["ok"] is True
    # 1) the database refuses edits outright
    conn = sqlite3.connect(DB_PATH)
    with pytest.raises(sqlite3.DatabaseError):
        conn.execute("UPDATE events SET actor_name='Mallory' WHERE seq=3")
    with pytest.raises(sqlite3.DatabaseError):
        conn.execute("DELETE FROM events WHERE seq=3")
    # 2) even if someone removes the guard triggers and edits history directly, the chain breaks and says where
    conn.execute("DROP TRIGGER events_no_update")
    conn.execute("UPDATE events SET payload = replace(payload, 'MRP is wrong', 'Looks fine') WHERE type='REJECTED' AND artwork='A02'")
    conn.commit()
    bad = client.get("/api/audit/verify").json()
    assert bad["ok"] is False and any("edited" in p["problem"] for p in bad["problems"])
    conn.close()


def test_artwork_file_swap_is_detected(client):
    # separate from the DB edit above (which already broke the chain): just check file hashing reports a changed file
    f = next(FILES_DIR.glob("A12/v1.png"))
    f.write_bytes(f.read_bytes() + b"x")
    bad = client.get("/api/audit/verify").json()
    assert any("changed after upload" in p["problem"] for p in bad["problems"])
