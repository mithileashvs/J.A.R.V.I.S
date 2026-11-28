#!/usr/bin/env python3
"""
scripts/check_remote_setup.py - Remote Endpoint Verification & Health Probe (Phase 4 Task 4).

Validates connectivity, response latency, TLS configuration, and Bearer token authentication
for off-LAN setups (Tailscale, Cloudflare Tunnel, or LAN).
"""

import argparse
import json
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Dict, Any, Tuple


def probe_endpoint(
    base_url: str,
    token: str = "",
    timeout: float = 3.0,
) -> Tuple[bool, Dict[str, Any]]:
    """
    Probe the specified J.A.R.V.I.S. backend endpoint.
    Returns (success, report_dict).
    """
    clean_url = base_url.rstrip("/")
    report: Dict[str, Any] = {
        "url": clean_url,
        "is_tls": clean_url.startswith("https://"),
        "latency_ms": None,
        "status_code": None,
        "authenticated": False,
        "tls_version": None,
        "error": None,
    }

    parsed = urllib.parse.urlparse(clean_url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        report["error"] = f"Invalid URL scheme or format: {clean_url}"
        return False, report

    # 1. Probe /status
    status_url = f"{clean_url}/status"
    headers = {"User-Agent": "JARVIS-RemoteCheck/1.0"}
    if token:
        headers["Authorization"] = f"Bearer {token}"

    req = urllib.request.Request(status_url, headers=headers)
    ssl_ctx = ssl.create_default_context() if report["is_tls"] else None

    t0 = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=ssl_ctx) as response:
            latency = (time.perf_counter() - t0) * 1000
            report["latency_ms"] = round(latency, 2)
            report["status_code"] = response.getcode()

            if report["is_tls"] and hasattr(response, "version"):
                report["tls_version"] = response.version

            body = response.read().decode("utf-8", errors="replace")
            try:
                data = json.loads(body)
                report["server_info"] = data
                report["authenticated"] = data.get("authenticated", True)
            except Exception:
                pass

    except urllib.error.HTTPError as e:
        latency = (time.perf_counter() - t0) * 1000
        report["latency_ms"] = round(latency, 2)
        report["status_code"] = e.code
        report["error"] = f"HTTP Error {e.code}: {e.reason}"
        if e.code == 401:
            report["error"] = "Authentication failed: Bearer token rejected by workstation."
        return False, report

    except urllib.error.URLError as e:
        latency = (time.perf_counter() - t0) * 1000
        report["latency_ms"] = round(latency, 2)
        report["error"] = f"Connection failed: {e.reason}"
        return False, report

    except Exception as e:
        report["error"] = f"Unexpected error: {str(e)}"
        return False, report

    return True, report


def main():
    parser = argparse.ArgumentParser(description="Verify remote J.A.R.V.I.S. access and TLS setup.")
    parser.add_argument("url", nargs="?", default="http://127.0.0.1:8000", help="Backend base URL")
    parser.add_argument("--token", default="", help="Optional Bearer token for authentication")
    parser.add_argument("--timeout", type=float, default=4.0, help="Timeout in seconds")
    parser.add_argument("--json", action="store_true", help="Output raw JSON")
    args = parser.parse_args()

    success, report = probe_endpoint(args.url, token=args.token, timeout=args.timeout)

    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print("=" * 64)
        print("  J.A.R.V.I.S. REMOTE ACCESS DIAGNOSTIC")
        print("=" * 64)
        print(f"Target URL:    {report['url']}")
        print(f"TLS Active:    {'Yes (HTTPS)' if report['is_tls'] else 'No (Cleartext HTTP)'}")
        if report['status_code'] is not None:
            print(f"HTTP Status:   {report['status_code']}")
        if report['latency_ms'] is not None:
            print(f"Latency:       {report['latency_ms']} ms")
        if report['error']:
            print(f"Result:        FAILED — {report['error']}")
        else:
            print(f"Result:        PASSED — Connection healthy and responsive.")
        print("=" * 64)

    sys.exit(0 if success else 1)


if __name__ == "__main__":
    main()
