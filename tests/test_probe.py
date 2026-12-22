import importlib.util
import socket
import urllib.error
from pathlib import Path

spec = importlib.util.spec_from_file_location("probe_moodle", Path(__file__).parent.parent / "scripts" / "probe_moodle.py")
probe = importlib.util.module_from_spec(spec)
spec.loader.exec_module(probe)


def results(ok: int, bad: int, error="timeout"):
    return [{"ok": True, "total_ms": 100.0 + i} for i in range(ok)] + [{"ok": False, "error": error, "stage": "connect"}] * bad


def test_healthy_host_is_good():
    s = probe.summarize(results(30, 0))
    assert s["success_rate"] == 100.0 and s["verdict"].startswith("GOOD") and s["errors"] == {}


def test_flaky_host_verdicts_follow_the_retry_math():
    s = probe.summarize(results(20, 10))  # one in three fails: what Technion's site did from this laptop
    assert round(s["success_rate"]) == 67
    assert s["verdict"].startswith("POOR")  # 0.33^4 is about 1.2%, over the 1% bar
    assert s["errors"] == {"timeout (at connect)": 10}
    s = probe.summarize(results(26, 4))  # 13% fail: 0.13^4 is about 0.03%
    assert s["verdict"].startswith("OK")


def test_host_that_cannot_reach_moodle_is_bad():
    assert probe.summarize(results(2, 28))["verdict"].startswith("BAD")


def test_error_classification():
    assert probe.classify(socket.timeout()) == "timeout"
    assert probe.classify(urllib.error.URLError(ConnectionRefusedError())) == "refused"
    assert probe.classify(urllib.error.URLError(socket.gaierror())) == "dns"


def test_certificate_problems_are_not_blamed_on_moodle():
    import ssl
    err = urllib.error.URLError(ssl.SSLCertVerificationError(1, "unable to get local issuer certificate"))
    assert probe.classify(err) == "cert-verify"
    assert "cannot verify HTTPS certificates" in probe.CERT_HELP
