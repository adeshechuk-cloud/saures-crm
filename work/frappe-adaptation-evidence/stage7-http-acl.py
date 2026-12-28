"""Test HTTP access on the disposable browser QA backend, with temporary Sales Users.
Read a private JSON file mapping the two seeded test emails to their random passwords.
"""
import json
from pathlib import Path
import re
import sys

from playwright.sync_api import sync_playwright


def verify(ctx, user, password, name, assigned):
    ping = ctx.get("/api/method/ping")
    if ping.headers.get("x-saures-qa") != "stage7-offline":
        raise RuntimeError("Isolated QA backend required")
    headers = {}
    if password:
        assert ctx.post("/api/method/login", form={"usr": user, "pwd": password}).ok
        assert ctx.get("/api/method/frappe.auth.get_logged_user").json()["message"] == user
        html = ctx.get("/saures").text()
        headers["X-Frappe-CSRF-Token"] = re.search('data-csrf="([^"]+)"', html)[1]

    def post(method, data):
        return ctx.post("/api/method/saures_crm." + method, headers=headers, data=data)

    detail = post("telephony.detail", dict(name=name))
    wav = ctx.get("/api/method/saures_crm.telephony.audio?name=" + name, headers={"Range": "bytes=0-11"})
    config = post("telephony.config", {})
    speech = post("speech.request", dict(name=name, language="en-US", confirm=1))
    role = "assigned" if assigned else "other" if password else "guest"
    print(role, detail.status, wav.status, config.status, speech.status, flush=True)
    for reply in (config, speech) if assigned else (config, speech, detail):
        assert "CSRFTokenError" not in reply.text()
        if password:
            assert reply.json()["exc_type"] == "PermissionError"
    if assigned:
        assert detail.ok and wav.status == 206 and len(wav.body()) == 12 and wav.body().startswith(b"RIFF")
        data = detail.json()["message"]
        assert not data["can_edit"] and not data["speech"]["can_request"] and data["speech"]["usage"] is None
        assert data["speech"]["history"] and all(
            row["estimate"] is None and row["operation_id"] is None for row in data["speech"]["history"]
        )
    else:
        assert detail.status in (401, 403) and wav.status in (401, 403)
        assert "Тестовая фраза" not in detail.text() and b"RIFF" not in wav.body()
    assert config.status in (401, 403) and speech.status in (401, 403)


if __name__ == "__main__":
    filename, tag, name = sys.argv[1:]
    auth = Path(filename)
    assert auth.stat().st_mode & 0o077 == 0 and re.fullmatch("tel[a-f0-9]{8}", tag)
    users = json.loads(auth.read_text())
    assigned, other = [tag + suffix + "@example.test" for suffix in ("a", "b")]
    assert set(users) == {assigned, other} and all(users.values())
    with sync_playwright() as pw:
        for user in (assigned, other, "Guest"):
            ctx = pw.request.new_context(base_url="http://127.0.0.1:18807", timeout=150000, max_redirects=0)
            try:
                verify(ctx, user, users.get(user), name, user == assigned)
            finally:
                ctx.dispose()
