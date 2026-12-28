"""Read-only HTTPS ping of the qualification TLS listener. No redirects or proxy."""
import argparse
import http.client
import json
import socket
import ssl
import time

from environment import PROFILES

SITE = PROFILES["qualification"][0]
PATH = "/api/method/ping"


def check_ping(response):
    if response.status != 200:
        raise ValueError("Unexpected ping status")
    body = response.read(1025)
    if response.length not in (0, None) or len(body) > 1024 or json.loads(body) != {"message": "pong"}:
        raise ValueError("Unexpected ping response")


def probe(ca, port):
    if not 1 <= port <= 65535:
        raise ValueError("Invalid TLS port")
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.hostname_checks_common_name = False
    context.load_verify_locations(cafile=ca)
    with socket.create_connection(("127.0.0.1", port), timeout=5) as sock:
        with context.wrap_socket(sock, server_hostname=SITE) as tls:
            protocol = tls.version()
            expires = ssl.cert_time_to_seconds(tls.getpeercert()["notAfter"])
            tls.sendall(f"GET {PATH} HTTP/1.1\r\nHost: {SITE}:{port}\r\nConnection: close\r\n\r\n".encode())
            with http.client.HTTPResponse(tls) as response:
                response.begin()
                check_ping(response)
            remaining = expires - time.time()
            return {"site": SITE, "port": port, "tls": protocol, "ping": "pong",
                    "expires_epoch": expires, "tls_lt_14d": remaining < 14 * 86400}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ca", required=True, help="Trusted local qualification CA PEM")
    parser.add_argument("--port", required=True, type=int, help="Loopback TLS listener port")
    args = parser.parse_args()
    try:
        result = probe(args.ca, args.port)
    except (OSError, ValueError, http.client.HTTPException, RecursionError) as error:
        print(json.dumps({"error": type(error).__name__}))
        raise SystemExit(2)
    print(json.dumps(result))
    raise SystemExit(1 if result["tls_lt_14d"] else 0)
