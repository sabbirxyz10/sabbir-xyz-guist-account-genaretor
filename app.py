import asyncio
import io
import json
import os
import queue
import re
import threading
import time
import uuid
from datetime import datetime

from flask import Flask, render_template, request, jsonify, send_file, session

import gen

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", "sabbir-xyz-panel-secret-2026")
app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
)

ACCESS_KEY = "@SABBIR_XYZ10"
ADMIN_TG = "https://t.me/Sabuu_x10"
PANEL_NAME = "SABBIR XYZ"
LOGO_URL = "https://i.ibb.co/Z66BCXjS/file-000000003310820b919dbe7417023d31.png"

MAX_PER_REQUEST = 10
MAX_ACTIVE_JOBS = 2
MAX_BATCHES = 200
USER_COOLDOWN_SEC = 6
GEN_THREADS = 2
GEN_RETRIES = 2
GEN_RETRY_WAIT = 2.5

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
USERS_FILE = os.path.join(BASE_DIR, "users.json")

DEFAULT_USERS = {
    "devxyz": {"password": "SABBIR@#12AHMED", "admin": True},
    "sabbir": {"password": "Sabbir@123", "admin": False},
    "guest": {"password": "guest123", "admin": False},
}


def _load_users():
    if os.path.exists(USERS_FILE):
        try:
            with open(USERS_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict) and data:
                return data
        except Exception:
            pass
    return dict(DEFAULT_USERS)


USERS = _load_users()

# ---------- Jobs / Batches ----------
JOBS = {}
JOBS_LOCK = threading.Lock()
JOB_QUEUE = queue.Queue()

BATCHES = []
BATCH_LOCK = threading.Lock()
_BATCH_SEQ = 0


def _prune_jobs() -> None:
    with JOBS_LOCK:
        if len(JOBS) <= 300:
            return
        finished = sorted(
            ((j.get("finished_at") or 0.0, jid)
             for jid, j in JOBS.items()
             if j.get("status") in ("done", "error"))
        )
        for _, jid in finished[: max(0, len(JOBS) - 200)]:
            JOBS.pop(jid, None)


def _run_gen(count: int, region: str, name_prefix: str):
    """Run gen in quiet mode and capture the real last error reason."""
    captured = {"err": ""}
    orig_bar = gen._render_live_bar

    def hook(*a, **k):
        try:
            if len(a) > 5 and a[5]:
                captured["err"] = str(a[5])
        except Exception:
            pass
        return None

    gen._render_live_bar = hook
    try:
        gen.QUIET_MODE = True
        gen.STYLED_NAME_MODE = True
        gen.STYLED_NAME_BASE = name_prefix
        gen._DIRECT_PACE_LOCK = None
        gen._LAST_DIRECT_AT = 0.0
        gen._DIRECT_PACE_PENALTY = 0.0
        gen._WIN_VARIANT.clear()
        gen._WIN_LOGIN_HOST.clear()

        accounts = asyncio.run(
            gen.auto_generate_accounts(
                count=int(count),
                region=region,
                name_prefix=name_prefix,
                threads=GEN_THREADS,
            )
        )
    finally:
        gen._render_live_bar = orig_bar

    return list(accounts or []), captured["err"]


def _job_worker() -> None:
    global _BATCH_SEQ
    while True:
        job_id = JOB_QUEUE.get()
        try:
            with JOBS_LOCK:
                job = JOBS.get(job_id)
                if not job or job.get("status") != "queued":
                    continue
                job["status"] = "running"
                job["started_at"] = time.time()
                cfg = {
                    "count": job["count"],
                    "region": job["region"],
                    "name_prefix": job["name_prefix"],
                }

            try:
                accounts, last_err = [], ""
                for attempt in range(GEN_RETRIES):
                    accounts, last_err = _run_gen(
                        cfg["count"], cfg["region"], cfg["name_prefix"]
                    )
                    if accounts:
                        break
                    if attempt + 1 < GEN_RETRIES:
                        time.sleep(GEN_RETRY_WAIT)

                if not accounts:
                    raise RuntimeError(
                        last_err
                        or "No accounts generated — server IP may be rate-limited by Garena. Add proxies (proxy.txt) or try later."
                    )

                with BATCH_LOCK:
                    _BATCH_SEQ += 1
                    bid = _BATCH_SEQ
                    batch = {
                        "id": bid,
                        "owner": job["owner"],
                        "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                        "region": cfg["region"],
                        "name_prefix": cfg["name_prefix"],
                        "requested": cfg["count"],
                        "count": len(accounts),
                        "accounts": accounts,
                    }
                    BATCHES.append(batch)
                    if len(BATCHES) > MAX_BATCHES:
                        del BATCHES[: len(BATCHES) - MAX_BATCHES]

                with JOBS_LOCK:
                    job["status"] = "done"
                    job["batch_id"] = bid
                    job["accounts"] = accounts
                    job["error"] = ""
                    job["finished_at"] = time.time()
            except Exception as e:
                with JOBS_LOCK:
                    job["status"] = "error"
                    job["error"] = str(e)[:240] if isinstance(e, RuntimeError) else f"{type(e).__name__}: {str(e)[:200]}"
                    job["finished_at"] = time.time()
        finally:
            JOB_QUEUE.task_done()


threading.Thread(target=_job_worker, daemon=True).start()


# ---------- Helpers ----------
def _cur_user():
    u = session.get("user")
    if isinstance(u, str) and u in USERS:
        return u
    return None


def _is_admin() -> bool:
    u = _cur_user()
    return bool(u and USERS[u].get("admin"))


def _sanitize_filename(name: str, default: str) -> str:
    raw = (name or "").strip()
    if not raw:
        return default
    raw = re.sub(r"\.json$", "", raw, flags=re.IGNORECASE)
    raw = re.sub(r"[^A-Za-z0-9._\- ]+", "_", raw).strip(" ._")
    if not raw:
        return default
    return raw[:60]


# ---------- Routes ----------
@app.route("/")
def index():
    return render_template(
        "index.html",
        admin_tg=ADMIN_TG,
        panel_name=PANEL_NAME,
        logo_url=LOGO_URL,
        max_per=MAX_PER_REQUEST,
    )


@app.route("/health")
def health():
    return jsonify({"ok": True})


@app.route("/api/me")
def api_me():
    user = _cur_user()
    if not user:
        return jsonify({"ok": False, "username": None})
    return jsonify({
        "ok": True,
        "username": user,
        "is_admin": bool(USERS[user].get("admin")),
        "unlocked": bool(session.get("unlocked")),
    })


@app.route("/api/login", methods=["POST"])
def api_login():
    data = request.get_json(silent=True) or {}
    username = str(data.get("username") or "").strip()
    password = str(data.get("password") or "")

    key = None
    for u in USERS:
        if u.lower() == username.lower():
            key = u
            break

    if not key or USERS[key].get("password") != password:
        return jsonify({"ok": False, "error": "Invalid username or password"}), 401

    session.clear()
    session["user"] = key
    session["unlocked"] = False
    return jsonify({
        "ok": True,
        "username": key,
        "is_admin": bool(USERS[key].get("admin")),
        "unlocked": False,
    })


@app.route("/api/logout", methods=["POST"])
def api_logout():
    session.clear()
    return jsonify({"ok": True})


@app.route("/api/auth", methods=["POST"])
def api_auth():
    user = _cur_user()
    if not user:
        return jsonify({"ok": False, "error": "login_required"}), 401
    data = request.get_json(silent=True) or {}
    key = (data.get("key") or "").strip()
    if key == ACCESS_KEY:
        session["unlocked"] = True
        return jsonify({"ok": True})
    return jsonify({"ok": False, "error": "Invalid access password"}), 401


@app.route("/api/diag")
def api_diag():
    user = _cur_user()
    if not user:
        return jsonify({"ok": False, "error": "login_required"}), 401

    proxies = []
    try:
        proxies = gen.load_proxies()
    except Exception:
        proxies = []

    last_err = ""
    active_jobs = 0
    with JOBS_LOCK:
        for j in JOBS.values():
            if j.get("status") in ("queued", "running"):
                active_jobs += 1
            if j["owner"] == user and j.get("error"):
                last_err = j["error"]

    return jsonify({
        "ok": True,
        "proxies": len(proxies),
        "queue": JOB_QUEUE.qsize(),
        "active_jobs": active_jobs,
        "last_error": last_err,
    })


@app.route("/api/generate", methods=["POST"])
def api_generate():
    user = _cur_user()
    if not user:
        return jsonify({"ok": False, "error": "login_required"}), 401
    if not session.get("unlocked"):
        return jsonify({"ok": False, "error": "access_required"}), 403

    data = request.get_json(silent=True) or {}
    try:
        count = int(data.get("count") or 1)
    except Exception:
        count = 1
    if count < 1:
        count = 1
    if count > MAX_PER_REQUEST:
        return jsonify({"ok": False, "error": f"max_count:{MAX_PER_REQUEST}"}), 400

    region = (data.get("region") or "BD").upper().strip()
    custom_name = (data.get("name") or "").strip()
    display_base = custom_name or "SABBIR"

    now = time.time()
    with JOBS_LOCK:
        for j in JOBS.values():
            if j["owner"] == user and j["status"] in ("queued", "running"):
                return jsonify({"ok": False, "error": "job_running"}), 409

        last_fin = 0.0
        for j in JOBS.values():
            if j["owner"] == user and j.get("finished_at"):
                last_fin = max(last_fin, j["finished_at"])
        if last_fin and (now - last_fin) < USER_COOLDOWN_SEC:
            wait = int(USER_COOLDOWN_SEC - (now - last_fin)) + 1
            return jsonify({"ok": False, "error": "cooldown", "wait": wait}), 429

        active_total = sum(1 for j in JOBS.values() if j["status"] in ("queued", "running"))
        if active_total >= MAX_ACTIVE_JOBS:
            return jsonify({"ok": False, "error": "server_busy"}), 503

        job_id = uuid.uuid4().hex[:12]
        JOBS[job_id] = {
            "id": job_id,
            "owner": user,
            "count": count,
            "region": region,
            "name_prefix": display_base,
            "status": "queued",
            "queued_at": now,
            "started_at": 0.0,
            "finished_at": 0.0,
            "accounts": [],
            "batch_id": None,
            "error": "",
        }

    _prune_jobs()
    JOB_QUEUE.put(job_id)
    return jsonify({"ok": True, "job_id": job_id, "requested": count})


@app.route("/api/job/<job_id>")
def api_job(job_id):
    user = _cur_user()
    if not user:
        return jsonify({"ok": False, "error": "login_required"}), 401

    with JOBS_LOCK:
        job = JOBS.get(job_id)
        if not job:
            return jsonify({"ok": False, "error": "not_found"}), 404
        if job["owner"] != user and not _is_admin():
            return jsonify({"ok": False, "error": "forbidden"}), 403

        queued = sorted(
            (j for j in JOBS.values() if j["status"] == "queued"),
            key=lambda j: j["queued_at"],
        )
        pos = 0
        if job["status"] == "queued":
            for i, j in enumerate(queued):
                if j["id"] == job_id:
                    pos = i + 1
                    break

        end_t = job.get("finished_at") or time.time()
        resp = {
            "ok": True,
            "job_id": job_id,
            "status": job["status"],
            "requested": job["count"],
            "region": job["region"],
            "name_prefix": job["name_prefix"],
            "position": pos,
            "queue_size": len(queued),
            "error": job["error"],
            "batch_id": job["batch_id"],
            "count": len(job["accounts"]) if job["status"] == "done" else 0,
            "elapsed": round(max(0.0, end_t - job["queued_at"]), 1),
        }
        if job["status"] == "done":
            resp["accounts"] = job["accounts"]
        return jsonify(resp)


@app.route("/api/history")
def api_history():
    user = _cur_user()
    if not user:
        return jsonify({"ok": False, "error": "login_required"}), 401
    if not session.get("unlocked"):
        return jsonify({"ok": False, "error": "access_required"}), 403

    admin = _is_admin()
    with BATCH_LOCK:
        items = []
        for b in BATCHES:
            if admin or b["owner"] == user:
                items.append({
                    "id": b["id"],
                    "owner": b["owner"] if admin else "",
                    "created_at": b["created_at"],
                    "region": b["region"],
                    "name_prefix": b["name_prefix"],
                    "requested": b["requested"],
                    "count": b["count"],
                })
    total = sum(x["count"] for x in items)
    return jsonify({
        "ok": True,
        "is_admin": admin,
        "batches": items,
        "total_accounts": total,
    })


@app.route("/api/download")
def api_download():
    user = _cur_user()
    if not user:
        return jsonify({"ok": False, "error": "login_required"}), 401
    if not session.get("unlocked"):
        return jsonify({"ok": False, "error": "access_required"}), 403

    admin = _is_admin()
    scope = (request.args.get("scope") or "batch").strip().lower()
    batch_param = (request.args.get("batch") or "").strip()
    name_param = request.args.get("name") or ""

    payload = []
    with BATCH_LOCK:
        if scope == "all":
            for b in BATCHES:
                if admin or b["owner"] == user:
                    payload.extend(b["accounts"])
        else:
            target = None
            if batch_param.isdigit():
                bid = int(batch_param)
                for b in BATCHES:
                    if b["id"] == bid:
                        target = b
                        break
            if target is None:
                for b in reversed(BATCHES):
                    if admin or b["owner"] == user:
                        target = b
                        break
            if target is not None:
                if not admin and target["owner"] != user:
                    return jsonify({"ok": False, "error": "forbidden"}), 403
                payload = list(target["accounts"])

    default_name = f"accounts_{datetime.now().strftime('%Y%m%d_%H%M%S')}"
    fname = _sanitize_filename(name_param, default_name)
    if not fname.lower().endswith(".json"):
        fname += ".json"

    buf = io.BytesIO()
    buf.write(json.dumps(payload, indent=2, ensure_ascii=False).encode("utf-8"))
    buf.seek(0)
    return send_file(
        buf,
        mimetype="application/json",
        as_attachment=True,
        download_name=fname,
    )


@app.after_request
def _no_cache(resp):
    if request.path.startswith("/api/"):
        resp.headers["Cache-Control"] = "no-store"
    return resp


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)), threaded=True)
