"""FastAPI app: automated pack-artwork check + version tracking + approval workflow.

Run:  python -m uvicorn app.main:app --port 8000      then open http://localhost:8000
"""
import csv
import io
import json
import re
import secrets
from datetime import datetime, timezone
from typing import Optional

from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import audit, db, workflow
from .config import APPROVAL_STEPS, FILES_DIR, ROOT, STEP_LABELS
from .extract import extract_image, sha256_bytes
from .master import load_master
from .rules import check_extraction

app = FastAPI(title="Pack artwork checker and version tracker")
PRODUCTS = load_master()
MAX_BYTES = 15 * 1024 * 1024
ALLOWED_EXT = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}


db.init_db()  # creates tables and the demo users on first start


# ------------------------------------------------------------------ auth (demo: pick a seeded user; roles are enforced server-side)
def current_user(authorization: Optional[str] = Header(None)) -> dict:
    token = (authorization or "").removeprefix("Bearer ").strip()
    if not token:
        raise HTTPException(401, "Please log in first.")
    conn = db.connect()
    try:
        row = conn.execute("SELECT u.id, u.name, u.role FROM sessions s JOIN users u ON u.id = s.user_id WHERE s.token = ?", (token,)).fetchone()
    finally:
        conn.close()
    if not row:
        raise HTTPException(401, "Session not recognised. Please log in again.")
    return dict(row)


class LoginBody(BaseModel):
    user_id: int


class CommentBody(BaseModel):
    comment: str = ""


def _user_out(u):
    return {**u, "role_label": STEP_LABELS.get(u["role"], u["role"])}


@app.get("/api/users")
def list_users():
    conn = db.connect()
    try:
        return [_user_out(dict(r)) for r in conn.execute("SELECT id, name, role FROM users ORDER BY id")]
    finally:
        conn.close()


@app.post("/api/login")
def login(body: LoginBody):
    conn = db.connect()
    try:
        u = conn.execute("SELECT id, name, role FROM users WHERE id = ?", (body.user_id,)).fetchone()
        if not u:
            raise HTTPException(404, "No such user")
        token = secrets.token_urlsafe(24)
        conn.execute("INSERT INTO sessions(token, user_id, created_at) VALUES (?,?,?)", (token, u["id"], audit.now_iso()))
        return {"token": token, "user": _user_out(dict(u))}
    finally:
        conn.close()


@app.get("/api/me")
def me(user=Depends(current_user)):
    return _user_out(user)


# ------------------------------------------------------------------ helpers
def _events(conn, code=None):
    if code:
        return [dict(r) for r in conn.execute("SELECT * FROM events WHERE artwork = ? ORDER BY seq", (code,))]
    return [dict(r) for r in conn.execute("SELECT * FROM events ORDER BY seq")]


def _now():
    return datetime.now(timezone.utc)


def _artwork_view(code: str, events: list) -> dict:
    versions = workflow.replay(events)
    meta = workflow.describe(versions, _now())
    latest = versions[meta["latest_version"]]
    return {
        "code": code,
        "product_name": latest["check"].get("product_name") or latest["check"].get("detected_name"),
        "latest_version": meta["latest_version"],
        "ready_version": meta["ready_version"],
        "status": latest["status"],
        "waiting_on": latest["waiting_on"],
        "waiting_for_s": latest.get("waiting_for_s"),
        "versions": [versions[n] for n in sorted(versions)],
    }


def _summary(view: dict) -> dict:
    v = view["versions"][-1]
    return {k: view[k] for k in ("code", "product_name", "latest_version", "ready_version", "status", "waiting_on", "waiting_for_s")} | {
        "version_count": len(view["versions"]),
        "verdict": v["check"]["verdict"],
        "fail_count": sum(1 for f in v["check"]["findings"] if f["severity"] == "FAIL"),
        "step": v["steps_done"],
    }


def _derive_code(explicit: str, filename: str, result: dict) -> str:
    if explicit.strip():
        code = explicit.strip()
    else:
        m = re.match(r"([A-Za-z]+\d+)", filename or "")
        code = m.group(1) if m else (result.get("product_code") or re.sub(r"\.[^.]+$", "", filename or "ARTWORK"))
    code = re.sub(r"[^A-Za-z0-9_-]", "", code).upper()[:40]
    if not code:
        raise HTTPException(400, "Could not work out an artwork ID; please enter one.")
    return code


def _read_upload(file: UploadFile):
    ext = "." + (file.filename or "").rsplit(".", 1)[-1].lower() if "." in (file.filename or "") else ""
    if ext not in ALLOWED_EXT:
        raise HTTPException(400, "Please upload an image file (PNG or JPG).")
    data = file.file.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise HTTPException(400, "File is larger than 15 MB.")
    try:
        extraction = extract_image(data)
    except ValueError as e:
        raise HTTPException(400, str(e))
    result = check_extraction(extraction, PRODUCTS)
    result["image"] = {"width": extraction["width"], "height": extraction["height"]}
    return data, ext, result


# ------------------------------------------------------------------ check only (nothing is saved)
@app.post("/api/check")
def check_only(file: UploadFile = File(...)):
    _, _, result = _read_upload(file)
    return result


# ------------------------------------------------------------------ artworks & versions
@app.get("/api/artworks")
def list_artworks():
    conn = db.connect()
    try:
        by = {}
        for e in _events(conn):
            by.setdefault(e["artwork"], []).append(e)
        out = [_summary(_artwork_view(c, evs)) for c, evs in by.items()]
        return sorted(out, key=lambda a: a["code"])
    finally:
        conn.close()


@app.get("/api/artworks/{code}")
def artwork_detail(code: str):
    code = code.upper()
    conn = db.connect()
    try:
        events = _events(conn, code)
        if not events:
            raise HTTPException(404, "No such artwork")
        view = _artwork_view(code, events)
        view["timeline"] = [
            {"seq": e["seq"], "ts": e["ts"], "type": e["type"], "version": e["version"], "actor": e["actor_name"], "role": STEP_LABELS.get(e["actor_role"], e["actor_role"]),
             "step": json.loads(e["payload"]).get("step"), "comment": json.loads(e["payload"]).get("comment", ""), "hash": e["hash"][:12]}
            for e in events
        ]
        view["steps"] = [{"key": s, "label": STEP_LABELS[s]} for s in APPROVAL_STEPS]
        return view
    finally:
        conn.close()


@app.post("/api/artworks")
def upload(file: UploadFile = File(...), artwork_id: str = Form(""), user=Depends(current_user)):
    workflow.check_can_upload(user)
    data, ext, result = _read_upload(file)
    code = _derive_code(artwork_id, file.filename or "", result)
    digest = sha256_bytes(data)
    conn = db.connect()
    try:
        with db.write_lock:
            events = _events(conn, code)
            n = (max((e["version"] for e in events), default=0)) + 1
            rel = f"{code}/v{n}{ext}"
            path = FILES_DIR / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
            audit.append_event(conn, "UPLOADED", code, n, user, {"filename": file.filename, "file": rel, "sha256": digest, "size": len(data), "check": result})
        return {"artwork": code, "version": n, "check": result}
    finally:
        conn.close()


def _act(code: str, n: int, action: str, comment: str, user: dict):
    code = code.upper()
    comment = (comment or "").strip()
    if action == "reject" and not comment:
        raise HTTPException(400, "A comment is required when rejecting a version.")
    conn = db.connect()
    try:
        with db.write_lock:
            events = _events(conn, code)
            if not events:
                raise HTTPException(404, "No such artwork")
            versions = workflow.replay(events)
            if n not in versions:
                raise HTTPException(404, f"No version {n} of {code}")
            v = versions[n]
            workflow.check_can_act(v, user, action, max(versions))
            step = APPROVAL_STEPS[len(v["approvals"])]
            payload = {"step": step, "comment": comment}
            if action == "approve":
                payload["open_findings"] = sum(1 for f in v["check"]["findings"] if f["severity"] == "FAIL")
            audit.append_event(conn, "APPROVED" if action == "approve" else "REJECTED", code, n, user, payload)
        return _artwork_view(code, _events(conn, code))
    finally:
        conn.close()


@app.post("/api/artworks/{code}/versions/{n}/approve")
def approve(code: str, n: int, body: CommentBody = CommentBody(), user=Depends(current_user)):
    return _act(code, n, "approve", body.comment, user)


@app.post("/api/artworks/{code}/versions/{n}/reject")
def reject(code: str, n: int, body: CommentBody, user=Depends(current_user)):
    return _act(code, n, "reject", body.comment, user)


def _version(code: str, n: int) -> dict:
    conn = db.connect()
    try:
        events = _events(conn, code.upper())
    finally:
        conn.close()
    versions = workflow.replay(events)
    if n not in versions:
        raise HTTPException(404, "No such version")
    return versions[n]


@app.get("/api/artworks/{code}/versions/{n}/image")
def version_image(code: str, n: int):
    v = _version(code, n)
    return FileResponse(FILES_DIR / v["file"], headers={"Cache-Control": "no-store"})


@app.get("/api/artworks/{code}/versions/{n}/report.csv")
def report_csv(code: str, n: int):
    v = _version(code, n)
    name = f"{code.upper()}_v{n}"
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["artwork", "error_type", "detail"])
    fails = [f for f in v["check"]["findings"] if f["severity"] == "FAIL"]
    if not fails:
        w.writerow([name, "NONE", "No problems found by the automated check"])
    for f in fails:
        w.writerow([name, f["error_type"], f["detail"]])
    return Response(buf.getvalue(), media_type="text/csv", headers={"Content-Disposition": f'attachment; filename="{name}_check_report.csv"'})


@app.get("/api/artworks/{code}/versions/{n}/report.json")
def report_json(code: str, n: int):
    v = _version(code, n)
    return JSONResponse(
        {"artwork": code.upper(), "version": n, "uploaded_at": v["uploaded_at"], "file_sha256": v["sha256"], "check": v["check"]},
        headers={"Content-Disposition": f'attachment; filename="{code.upper()}_v{n}_check_report.json"'},
    )


# ------------------------------------------------------------------ audit
@app.get("/api/audit/verify")
def audit_verify():
    conn = db.connect()
    try:
        return audit.verify_chain(conn)
    finally:
        conn.close()


@app.get("/")
def index():
    return FileResponse(ROOT / "app" / "static" / "index.html", headers={"Cache-Control": "no-store"})


app.mount("/static", StaticFiles(directory=ROOT / "app" / "static"), name="static")
