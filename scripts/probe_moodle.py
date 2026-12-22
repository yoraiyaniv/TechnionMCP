#!/usr/bin/env python3
"""Measure how reliably THIS machine can reach Technion's Moodle. Run it on a candidate host before deploying.

Technion's Moodle drops a share of new connections, so every attempt here opens a brand-new connection (like the
hosted server does) and records what happened. No installs needed, Python 3.9+ standard library only.

    python3 scripts/probe_moodle.py                    # 30 attempts against the default site
    python3 scripts/probe_moodle.py --attempts 100 --site https://moodle26.technion.ac.il
"""
import argparse
import json
import socket
import ssl
import statistics
import sys
import time
import urllib.error
import urllib.request
from urllib.parse import urlparse

DEFAULT_SITE = "https://moodle26.technion.ac.il"
# The hosted server's client (client.py) allows 8 s to connect and retries 3 times.
CLIENT_CONNECT_TIMEOUT_S, CLIENT_RETRIES = 8, 3


def ssl_context() -> ssl.SSLContext:
    """Use certifi's CA bundle when it is installed, otherwise Python's default."""
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except ImportError:
        return ssl.create_default_context()


CONTEXT = ssl_context()
CERT_HELP = (
    "This machine's Python cannot verify HTTPS certificates, so the probe says nothing about Moodle yet.\n"
    "Fix it with one of: `pip install certifi`; on macOS python.org builds run \"Install Certificates.command\";\n"
    "or point at the system bundle, e.g. `SSL_CERT_FILE=/etc/ssl/cert.pem python3 scripts/probe_moodle.py`."
)


def classify(exc: BaseException) -> str:
    reason = exc.reason if isinstance(exc, urllib.error.URLError) else exc
    if isinstance(reason, ssl.SSLCertVerificationError):
        return "cert-verify"
    if isinstance(reason, (socket.timeout, TimeoutError)):
        return "timeout"
    if isinstance(reason, ConnectionRefusedError):
        return "refused"
    if isinstance(reason, ConnectionResetError):
        return "reset"
    if isinstance(reason, ssl.SSLError):
        return "tls"
    if isinstance(reason, socket.gaierror):
        return "dns"
    return type(reason).__name__


def probe_once(site: str, timeout: float) -> dict:
    """One fresh connection: TCP connect time, then a real request that Moodle answers without a login."""
    host = urlparse(site).hostname
    port = urlparse(site).port or (443 if site.startswith("https") else 80)
    started = time.monotonic()
    try:
        with socket.create_connection((host, port), timeout=timeout):
            connect_ms = (time.monotonic() - started) * 1000
    except OSError as e:
        return {"ok": False, "error": classify(e), "stage": "connect"}
    body = json.dumps([{"index": 0, "methodname": "tool_mobile_get_public_config", "args": {}}]).encode()
    req = urllib.request.Request(
        f"{site}/lib/ajax/service-nologin.php?info=tool_mobile_get_public_config",
        data=body, headers={"Content-Type": "application/json", "Connection": "close"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=CONTEXT) as r:
            ok = r.status == 200 and b'"typeoflogin"' in r.read()
        return {"ok": ok, "error": None if ok else "unexpected-response", "stage": "request",
                "connect_ms": connect_ms, "total_ms": (time.monotonic() - started) * 1000}
    except (urllib.error.URLError, OSError) as e:
        return {"ok": False, "error": classify(e), "stage": "request"}


def summarize(results: list[dict]) -> dict:
    n = len(results)
    good = [r for r in results if r["ok"]]
    fail_rate = 1 - len(good) / n if n else 1.0
    errors: dict[str, int] = {}
    for r in results:
        if not r["ok"]:
            key = f"{r['error']} (at {r['stage']})"
            errors[key] = errors.get(key, 0) + 1
    totals = sorted(r["total_ms"] for r in good)
    p95 = totals[min(len(totals) - 1, int(len(totals) * 0.95))] if totals else None
    # Chance one of our calls still fails after the client's retries, assuming attempts are independent.
    after_retries = fail_rate ** (CLIENT_RETRIES + 1)
    if fail_rate <= 0.05:
        verdict = "GOOD: reachable, retries are barely needed."
    elif after_retries <= 0.01:
        verdict = "OK: flaky, but the client's retries cover it (under 1% of calls would still fail)."
    elif fail_rate < 0.6:
        verdict = "POOR: expect visible failures. Try another host or region before deploying."
    else:
        verdict = "BAD: this machine can barely reach Moodle. Do not deploy here."
    return {
        "attempts": n, "ok": len(good), "success_rate": round(100 * (1 - fail_rate), 1), "errors": errors,
        "median_ms": round(statistics.median(totals)) if totals else None, "p95_ms": round(p95) if p95 else None,
        "fail_after_retries_pct": round(100 * after_retries, 2), "verdict": verdict,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--site", default=DEFAULT_SITE)
    ap.add_argument("--attempts", type=int, default=30)
    ap.add_argument("--delay", type=float, default=0.3, help="seconds between attempts")
    args = ap.parse_args()
    site = args.site.rstrip("/")
    host = urlparse(site).hostname
    try:
        ips = sorted({a[4][0] for a in socket.getaddrinfo(host, None)})
    except socket.gaierror as e:
        print(f"DNS lookup for {host} failed: {e}")
        return 2
    print(f"Probing {site}  ({host} -> {', '.join(ips)})  from {socket.gethostname()}")
    results = []
    for i in range(args.attempts):
        results.append(probe_once(site, CLIENT_CONNECT_TIMEOUT_S))
        print("." if results[-1]["ok"] else "x", end="", flush=True)
        time.sleep(args.delay)
    print()
    failures = [r for r in results if not r["ok"]]
    if failures and all(r["error"] == "cert-verify" for r in failures):
        print(CERT_HELP)
        return 2
    s = summarize(results)
    print(f"success: {s['ok']}/{s['attempts']} ({s['success_rate']}%)   median {s['median_ms']} ms   p95 {s['p95_ms']} ms")
    for err, count in sorted(s["errors"].items(), key=lambda kv: -kv[1]):
        print(f"  failed {count}x: {err}")
    print(f"after the client's {CLIENT_RETRIES} retries, about {s['fail_after_retries_pct']}% of calls would still fail")
    print(s["verdict"])
    return 0 if s["verdict"].startswith(("GOOD", "OK")) else 1


if __name__ == "__main__":
    sys.exit(main())
