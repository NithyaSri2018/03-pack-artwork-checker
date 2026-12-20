"""Tamper-evident audit log.

Each event stores prev_hash (the hash of the event before it) and its own hash, an HMAC-SHA256 over its content and
prev_hash. Editing any past event, deleting one, inserting one, or reordering them breaks the chain, and
`verify_chain` reports exactly where. The HMAC key lives in store/audit.key (or $AUDIT_KEY), so someone who can only
edit the database file cannot recompute a valid chain. Uploaded files are hashed at upload and re-checked on verify.
"""
import hashlib
import hmac
import json
import os
import secrets
from datetime import datetime, timezone

from .config import AUDIT_KEY_PATH, FILES_DIR

GENESIS = "GENESIS"


def _key() -> bytes:
    env = os.environ.get("AUDIT_KEY")
    if env:
        return env.encode()
    if not AUDIT_KEY_PATH.exists():
        AUDIT_KEY_PATH.write_text(secrets.token_hex(32))
    return AUDIT_KEY_PATH.read_text().strip().encode()


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")


def compute_hash(rec: dict, prev_hash: str) -> str:
    body = {k: rec[k] for k in ("seq", "ts", "type", "artwork", "version", "actor_id", "actor_name", "actor_role", "payload")}
    msg = prev_hash + json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hmac.new(_key(), msg.encode(), hashlib.sha256).hexdigest()


def append_event(conn, type_, artwork, version, actor, payload) -> dict:
    """Caller must hold db.write_lock. Appends one event to the end of the chain."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        last = conn.execute("SELECT seq, hash FROM events ORDER BY seq DESC LIMIT 1").fetchone()
        seq = (last["seq"] + 1) if last else 1
        prev = last["hash"] if last else GENESIS
        rec = {
            "seq": seq, "ts": now_iso(), "type": type_, "artwork": artwork, "version": version,
            "actor_id": actor["id"], "actor_name": actor["name"], "actor_role": actor["role"],
            "payload": json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True),
        }
        rec["prev_hash"] = prev
        rec["hash"] = compute_hash(rec, prev)
        conn.execute(
            "INSERT INTO events(seq,ts,type,artwork,version,actor_id,actor_name,actor_role,payload,prev_hash,hash) "
            "VALUES (:seq,:ts,:type,:artwork,:version,:actor_id,:actor_name,:actor_role,:payload,:prev_hash,:hash)", rec)
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    return rec


def verify_chain(conn) -> dict:
    problems = []
    prev, expected_seq, n = GENESIS, 1, 0
    for row in conn.execute("SELECT * FROM events ORDER BY seq"):
        n += 1
        rec = dict(row)
        if rec["seq"] != expected_seq:
            problems.append({"seq": rec["seq"], "problem": f"sequence gap: expected event #{expected_seq} (an event was removed or inserted)"})
            expected_seq = rec["seq"]
        if rec["prev_hash"] != prev:
            problems.append({"seq": rec["seq"], "problem": "link to the previous event is broken"})
        if not hmac.compare_digest(compute_hash(rec, rec["prev_hash"]), rec["hash"]):
            problems.append({"seq": rec["seq"], "problem": "content does not match its hash (the event was edited)"})
        if rec["type"] == "UPLOADED":
            payload = json.loads(rec["payload"])
            path = FILES_DIR / payload["file"]
            if not path.exists():
                problems.append({"seq": rec["seq"], "problem": f"artwork file {payload['file']} is missing"})
            elif hashlib.sha256(path.read_bytes()).hexdigest() != payload["sha256"]:
                problems.append({"seq": rec["seq"], "problem": f"artwork file {payload['file']} was changed after upload"})
        prev, expected_seq = rec["hash"], expected_seq + 1
    return {"ok": not problems, "events_checked": n, "head": prev, "problems": problems}
