"""Read-only E0-33 smoke test for the new synthetic B01, without Docker access.

From SAURES-CRM-frappe run python -B "$E/e1-connector-http.py" "$W/gateway".
Use the build report, b01.py status and a fresh e1-connector-check.py result
from that backend as build.json, site.json and connector.json respectively.
"""
import base64
import fcntl
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "SAURES-CRM-frappe" / "infra"))
import local

REVISION = "ebb25f77734bc4f5dabe1329bcf77c0c2942235e"
TREE = "4cc5d9d02e522c0f712be4b88e44ff11e1959621"
ORIGIN = "https://127.0.0.1:18811"
ROUTES = {
    "ping": "/api/method/ping",
    "return": "/api/method/crm.api.connector.return_to_connector",
    "continue": "/api/method/crm.api.connector.continue_to_connector",
    "discovery": "/.well-known/oauth-protected-resource",
}
DENIALS = {
    "crm.api.connector.return_to_connector", "crm.api.connector.continue_to_connector",
    "frappe.integrations.oauth2.authorize", "frappe.integrations.oauth2.approve",
    "frappe.integrations.oauth2.get_token", "frappe.integrations.oauth2.register_client",
    "frappe.integrations.oauth2.openid_profile", "frappe.integrations.oauth2.introspect_token",
}


class Refused(ValueError):
    """Safe diagnostics only. Never print HTTP payloads, headers or file contents."""


def require(ok, reason):
    if not ok:
        raise Refused(reason)


def unique(pairs):
    obj = dict(pairs)
    require(len(obj) == len(pairs), "duplicate JSON key")
    return obj


def preflight(folder):
    def read(name):
        path = local.checked(folder / name)
        require(path.is_file() and 0 < path.stat().st_size <= 2**20, "invalid input")
        return json.loads(path.read_bytes(), object_pairs_hook=unique)

    build, status, probe = map(read, ("build.json", "site.json", "connector.json"))
    app = build["local_build"]
    image = app["image"]
    tests = app["tests"]
    require(build["revision"] == REVISION and build["tree"] == TREE
            and re.fullmatch("sha256:[0-9a-f]{64}", image) and app["network"] == "none"
            and app["pip_check"] is True and type(tests["passed"]) is int and tests["passed"] > 0
            and type(tests["skipped"]) is int and tests["skipped"] == 0, "unexpected build")
    ids = status["containers"]
    require(status["image"] == image and re.fullmatch("saures-frappe-[0-9a-f]{12}", status["project"])
            and set(ids) == {"backend", "frontend", "scheduler", "websocket", "worker",
                             "db", "redis-cache", "redis-queue"}
            and len(set(ids.values())) == 8 and all(re.fullmatch("[0-9a-f]{64}", i) for i in ids.values())
            and probe["backend"] == ids["backend"][:12], "unexpected B01 inventory")
    counts = probe["counts"]
    require(probe["scope"] == "synthetic B01 OAuth Client metadata and effective hooks"
            and probe.get("gateway_configured") is False and probe["gateway_observed"] is False
            and probe["authorization_tested"] is False
            and probe["security_verdict"] is None
            and all(type(counts[k]) is int and counts[k] == 0 for k in (
                "gateway_id", "gateway_all_scopes", "gateway_skip_authorization",
                "gateway_default_callback", "gateway_indicators")), "require verified gateway absence")
    for name in ("after_install", "after_migrate"):
        lifecycle = probe["hooks"].get(name)
        require(isinstance(lifecycle, dict) and lifecycle.get("ordered") is True
                and all(type(lifecycle.get(key)) is int and lifecycle[key] == 1
                        for key in ("gateway_registrations", "saures_handlers")),
                "require exact lifecycle hooks")
    overrides = probe["hooks"]["override_counts"]
    denials = probe["hooks"].get("denial_overrides", {})
    guards = probe["hooks"].get("guards", {})
    require(set(overrides) == {"return_to_connector", "continue_to_connector"}
            and all(type(v) is int and v == 1 for v in overrides.values())
            and set(denials) == DENIALS and all(v is True for v in denials.values())
            and set(guards) == {"before_request", "before_migrate", "oauth_client_validate"}
            and all(v is True for v in guards.values()), "require all SAURES gateway hooks")
    require(type(counts["total"]) is int and counts["total"] == 0,
            "fresh B01 requires zero OAuth clients")
    cert = local.checked(local.STATE / ("b01-" + image[7:19]) / "server.crt")
    require(cert.is_file() and 0 < cert.stat().st_size <= 8192, "missing B01 certificate")
    return image, probe["observed_at"], cert


def public_pin(cert):
    def openssl(args, data):
        return local.run(["/usr/bin/openssl", *args], payload=data, raw=True,
                         timeout=5, env={"LC_ALL": "C"})

    key = openssl(["x509", "-pubkey", "-noout"], cert.read_bytes())
    der = openssl(["pkey", "-pubin", "-outform", "DER"], key)
    require(der, "missing certificate key")
    return "sha256//" + base64.b64encode(hashlib.sha256(der).digest()).decode("ascii")


def request(name, cert, pin):
    result = subprocess.run([
        "/usr/bin/curl", "-q", "--silent", "--proxy", "", "--noproxy", "*", "--proto", "=https",
        "--no-location", "--max-redirs", "0", "--http1.1", "--cacert", str(cert), "--pinnedpubkey", pin,
        "--connect-timeout", "3", "--max-time", "10", "--max-filesize", "65536",
        "--include", "--header", "Accept: application/json", ORIGIN + ROUTES[name]],
        env={"LC_ALL": "C"}, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL, timeout=12)
    if name == "ping" and result.returncode in (7, 28, 52, 56):
        return None
    require(result.returncode == 0, f"{name} curl error {result.returncode}")
    head, sep, body = result.stdout.partition(b"\r\n\r\n")
    status, *headers = head.split(b"\r\n")
    require(sep and len(head) <= 16384 and len(body) <= 65536
            and re.fullmatch(rb"HTTP/1\.1 \d{3}(?: [^\r\n]*)?", status), "bad HTTP envelope")
    code = int(status[9:12])
    content = []
    for line in headers:
        field, colon, value = line.partition(b":")
        require(colon and re.fullmatch(rb"[a-zA-Z0-9_-]+", field)
                and field.lower() not in (b"location", b"refresh"), f"{name} redirect or malformed header")
        if field.lower() == b"content-type":
            content.append(value.split(b";")[0].strip().lower())
    if name == "ping" and code in (502, 503, 504):
        return None
    require(content == [b"application/json"], f"{name} HTTP {code} expected JSON")
    data = json.loads(body, object_pairs_hook=unique)
    if name == "ping":
        require(code == 200 and data == {"message": "pong"}, "unexpected ping")
    else:
        require(code == 403 and data.get("exc_type") == "PermissionError"
                and not set(data).intersection(("code", "access_token", "redirect", "redirect_to", "location")),
                f"{name} HTTP {code} expected a permission denial")
    return code


def require_fresh(observed):
    require(type(observed) is int and 0 <= time.time() - observed <= 120, "stale probe")


def check(folder):
    image, observed, cert = preflight(folder)
    pin = public_pin(cert)
    results = {}
    for name in ROUTES:
        for attempt in range(6 if name == "ping" else 1):
            require_fresh(observed)
            code = request(name, cert, pin)
            require_fresh(observed)
            if code is not None:
                results[name] = code
                break
            if attempt < 5:
                time.sleep(2)
        require(name in results, "B01 unavailable")
    return dict(revision=REVISION, image=image, probe_time=observed, status=results,
                location=False, authorization_tested=False, security_verdict=None)


if __name__ == "__main__":
    try:
        require(len(sys.argv) == 2, "expected one evidence directory")
        with local.checked(local.STATE / "operation.lock").open("rb") as lock:
            fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
            report = check(Path(sys.argv[1]))
    except Exception as exc:
        reason = str(exc) if isinstance(exc, Refused) else type(exc).__name__
        print(json.dumps({"probe_failed": reason, "security_verdict": None}))
        raise SystemExit(2) from None
    print(json.dumps(report, sort_keys=True))
