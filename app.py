import asyncio
import io
import json
import os
import re
import threading
from datetime import datetime

from flask import Flask, render_template, request, jsonify, send_file

import gen

app = Flask(__name__)

ACCESS_KEY = "@SABBIR_XYZ10"
ADMIN_TG = "https://t.me/Sabuu_x10"
PANEL_NAME = "SABBIR XYZ"
LOGO_URL = "https://i.ibb.co/Z66BCXjS/file-000000003310820b919dbe7417023d31.png"

LIVE_ACCOUNTS = []
HISTORY_BATCHES = []
GEN_LOCK = threading.Lock()
_BATCH_SEQ = 0


def _check_key(req) -> bool:
    data = req.get_json(silent=True) or {}
    return (data.get("key") or "").strip() == ACCESS_KEY


def _next_batch_id() -> int:
    global _BATCH_SEQ
    _BATCH_SEQ += 1
    return _BATCH_SEQ


def _sanitize_filename(name: str, default: str) -> str:
    raw = (name or "").strip()
    if not raw:
        return default
    raw = re.sub(r"\.json$", "", raw, flags=re.IGNORECASE)
    raw = re.sub(r"[^A-Za-z0-9._\- ]+", "_", raw).strip(" ._")
    if not raw:
        return default
    return raw[:60]


@app.route("/")
def index():
    return render_template(
        "index.html",
        admin_tg=ADMIN_TG,
        panel_name=PANEL_NAME,
        logo_url=LOGO_URL,
    )


@app.route("/health")
def health():
    return jsonify({"ok": True})


@app.route("/api/auth", methods=["POST"])
def api_auth():
    if _check_key(request):
        return jsonify({"ok": True})
    return jsonify({"ok": False, "error": "Invalid password"}), 401


@app.route("/api/generate", methods=["POST"])
def api_generate():
    if not _check_key(request):
        return jsonify({"ok": False, "error": "Unauthorized"}), 401

    data = request.get_json(silent=True) or {}
    try:
        count = int(data.get("count") or 1)
    except Exception:
        count = 1
    count = max(1, min(count, 50))

    region = (data.get("region") or "BD").upper().strip()
    custom_name = (data.get("name") or "").strip()
    display_base = custom_name or "SABBIR"

    gen.QUIET_MODE = True
    gen.STYLED_NAME_MODE = True
    gen.STYLED_NAME_BASE = display_base

    gen._DIRECT_PACE_LOCK = None
    gen._LAST_DIRECT_AT = 0.0
    gen._DIRECT_PACE_PENALTY = 0.0
    gen._WIN_VARIANT.clear()
    gen._WIN_LOGIN_HOST.clear()

    with GEN_LOCK:
        try:
            accounts = asyncio.run(
                gen.auto_generate_accounts(
                    count=count,
                    region=region,
                    name_prefix=display_base,
                    threads=4,
                )
            )
        except Exception as e:
            return jsonify({"ok": False, "error": f"{type(e).__name__}: {e}"}), 500

    batch_id = _next_batch_id()
    batch = {
        "id": batch_id,
        "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "region": region,
        "name_prefix": display_base,
        "requested": count,
        "count": len(accounts),
        "accounts": accounts,
    }
    HISTORY_BATCHES.append(batch)
    LIVE_ACCOUNTS.extend(accounts)

    return jsonify({
        "ok": True,
        "batch_id": batch_id,
        "count": len(accounts),
        "requested": count,
        "accounts": accounts,
        "created_at": batch["created_at"],
        "region": region,
        "name_prefix": display_base,
    })


@app.route("/api/history")
def api_history():
    batches = []
    for b in HISTORY_BATCHES:
        batches.append({
            "id": b["id"],
            "created_at": b["created_at"],
            "region": b["region"],
            "name_prefix": b["name_prefix"],
            "requested": b["requested"],
            "count": b["count"],
        })
    return jsonify({
        "ok": True,
        "batches": batches,
        "total_accounts": sum(b["count"] for b in HISTORY_BATCHES),
    })


@app.route("/api/download")
def api_download():
    batch_param = (request.args.get("batch") or "").strip()
    scope = (request.args.get("scope") or "batch").strip().lower()
    name_param = request.args.get("name") or ""

    payload = []
    if scope == "all":
        for b in HISTORY_BATCHES:
            payload.extend(b["accounts"])
    else:
        if batch_param and batch_param.isdigit():
            bid = int(batch_param)
            for b in HISTORY_BATCHES:
                if b["id"] == bid:
                    payload = list(b["accounts"])
                    break
        if not payload and HISTORY_BATCHES:
            payload = list(HISTORY_BATCHES[-1]["accounts"])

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


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)), threaded=True)
