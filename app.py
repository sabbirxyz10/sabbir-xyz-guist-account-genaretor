import asyncio
import io
import json
import os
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
GEN_LOCK = threading.Lock()


def _check_key(req) -> bool:
    data = req.get_json(silent=True) or {}
    return (data.get("key") or "").strip() == ACCESS_KEY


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

    gen.QUIET_MODE = True
    gen.STYLED_NAME_MODE = True
    gen.STYLED_NAME_BASE = custom_name or "SABBIR"

    # Reset event-loop bound state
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
                    name_prefix=gen.STYLED_NAME_BASE,
                    threads=4,
                )
            )
        except Exception as e:
            return jsonify({"ok": False, "error": f"{type(e).__name__}: {e}"}), 500

    LIVE_ACCOUNTS.extend(accounts)

    return jsonify({
        "ok": True,
        "count": len(accounts),
        "requested": count,
        "accounts": accounts,
    })


@app.route("/api/accounts")
def api_accounts():
    return jsonify({"accounts": LIVE_ACCOUNTS})


@app.route("/api/download")
def api_download():
    if LIVE_ACCOUNTS:
        payload = LIVE_ACCOUNTS
    elif os.path.exists(gen.ACCOUNTS_FILE):
        try:
            with open(gen.ACCOUNTS_FILE, "r", encoding="utf-8") as f:
                payload = json.load(f)
        except Exception:
            payload = []
    else:
        payload = []

    buf = io.BytesIO()
    buf.write(json.dumps(payload, indent=2, ensure_ascii=False).encode("utf-8"))
    buf.seek(0)
    fname = f"accounts_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
    return send_file(
        buf,
        mimetype="application/json",
        as_attachment=True,
        download_name=fname,
    )


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)), threaded=True)