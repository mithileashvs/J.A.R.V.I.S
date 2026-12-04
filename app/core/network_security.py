"""

app/core/network_security.py - Loopback detection, origin validation, and authentication verification.

"""



import os


import re

import hmac

import ipaddress

from typing import Any, Dict, Optional, Tuple, Callable

from urllib.parse import urlparse

from fastapi import Request



try:

    import app.config as config

except ImportError:

    config = None



_loopback_validator: Optional[Callable[[str, str], bool]] = None
_host_validator: Optional[Callable[[Optional[str]], bool]] = None


def set_loopback_validator(fn: Optional[Callable[[str, str], bool]]) -> None:
    """Dependency injection for loopback connection testing without inspecting mock objects."""
    global _loopback_validator
    _loopback_validator = fn


def set_host_validator(fn: Optional[Callable[[Optional[str]], bool]]) -> None:
    """Dependency injection for Host header validation testing."""
    global _host_validator
    _host_validator = fn


def _is_loopback_connection(client_host: Optional[str], forwarded_for: str = "") -> bool:
    """Determine whether a connection is genuinely from loopback.
    Fails closed: missing, empty, or unknown client addresses are never treated as loopback.
    """
    if _loopback_validator is not None:
        return _loopback_validator(client_host or "", forwarded_for)

    if not client_host or not client_host.strip():
        return False

    # Genuine loopback addresses only (JAR-047: zero test-specific exemptions in production)
    loopback_hosts = ("127.0.0.1", "::1", "localhost")
    clean_host = client_host.strip().lower()

    is_client_loopback = False
    if clean_host in loopback_hosts:
        is_client_loopback = True
    else:
        try:
            ip = ipaddress.ip_address(clean_host)
            if ip.is_loopback:
                is_client_loopback = True
        except ValueError:
            pass

    if not is_client_loopback:
        return False

    if forwarded_for:
        hops = [h.strip().lower() for h in forwarded_for.split(",") if h.strip()]
        for hop in hops:
            if hop in loopback_hosts:
                continue
            try:
                ip = ipaddress.ip_address(hop)
                if not ip.is_loopback:
                    return False
            except ValueError:
                return False

    return True





def _is_host_allowed(host_header: Optional[str]) -> bool:
    """
    Validate Host header against allowed loopback, LAN, and configured hosts.
    Prevents DNS rebinding and Host header poisoning attacks.
    """
    if _host_validator is not None:
        return _host_validator(host_header)

    if not host_header:
        return False

    clean = host_header.strip().lower()
    if clean.startswith("["):
        end_bracket = clean.find("]")
        host_part = clean[:end_bracket + 1] if end_bracket != -1 else clean
    else:
        host_part = clean.split(":", 1)[0]

    # Standard loopback hosts (JAR-047: zero test-specific exemptions in production)
    if host_part in ("localhost", "127.0.0.1", "::1", "[::1]"):
        return True



    # Configured allowed hosts / origins

    allowed_hosts = getattr(config, "ALLOWED_HOSTS", []) if config else []

    if any(host_part == h.lower() for h in allowed_hosts):

        return True



    # Configured LAN IP or tunnel host

    lan_ip = (getattr(config, "LAN_HOST", "") or getattr(config, "LAN_IP", "")) if config else ""

    if lan_ip and host_part == lan_ip.lower():

        return True



    # If ENABLE_LAN is True, allow private IP host headers

    if config and getattr(config, "ENABLE_LAN", False):

        try:

            ip = ipaddress.ip_address(host_part)

            if ip.is_private or ip.is_loopback:

                return True

        except Exception:

            pass



    return False





def _is_auth_always_required() -> bool:

    """Determine whether authentication is strictly required on all requests."""

    env_val = os.getenv("JARVIS_REQUIRE_AUTH_ALWAYS")

    if env_val is not None:

        return env_val.lower() in ("true", "1", "yes")



    # Default to True when LAN or a tunnel is enabled

    if config and getattr(config, "ENABLE_LAN", False):

        return True

    if os.getenv("JARVIS_TUNNEL_ENABLED", "").lower() in ("true", "1", "yes"):

        return True

    return False





def verify_token_constant_time(tok: Optional[str], key: Optional[str]) -> bool:
    """Constant-time token verification. Never leaks token length or values."""
    if not tok or not key:
        return False
    return hmac.compare_digest(tok.encode("utf-8"), key.encode("utf-8"))


def _is_reverse_proxy_deployment() -> bool:
    """True when operator explicitly runs J.A.R.V.I.S behind a local reverse proxy."""
    return (
        os.getenv("JARVIS_BEHIND_REVERSE_PROXY", "").lower() in ("true", "1", "yes")
        or bool(os.getenv("JARVIS_TRUSTED_PROXIES", "").strip())
    )


def _has_desktop_admin_capability(headers: Any) -> bool:
    """
    When deployed behind a reverse proxy, an operator may optionally set JARVIS_DESKTOP_ADMIN_TOKEN
    and supply X-Jarvis-Desktop-Token so direct unproxied desktop actions remain explicitly authenticated.
    """
    expected = os.getenv("JARVIS_DESKTOP_ADMIN_TOKEN", "").strip()
    if not expected or headers is None:
        return False
    supplied = (headers.get("x-jarvis-desktop-token") or "").strip()
    return verify_token_constant_time(supplied, expected)


def extract_proxy_context(client_host: Optional[str], headers: Any) -> Dict[str, Any]:
    """
    Uniformly inspect TCP peer and forwarding headers across HTTP and WebSocket connections.
    Prevents proxied traffic arriving over 127.0.0.1 from inheriting desktop:loopback privilege.
    """
    hdrs = headers or {}
    forwarded = (
        hdrs.get("x-forwarded-for")
        or hdrs.get("x-real-ip")
        or hdrs.get("cf-connecting-ip")
        or ""
    )
    if not forwarded:
        forwarded_hdr = hdrs.get("forwarded", "")
        if forwarded_hdr:
            m = re.search(r'for="?([^";,\s]+)', forwarded_hdr, re.IGNORECASE)
            if m:
                forwarded = m.group(1)

    has_proxy_headers = bool(
        forwarded
        or hdrs.get("forwarded")
        or hdrs.get("via")
        or hdrs.get("x-forwarded-host")
        or hdrs.get("x-forwarded-proto")
    )
    behind_proxy = _is_reverse_proxy_deployment()
    raw_loopback = _is_loopback_connection(client_host, forwarded)
    is_direct_loopback = bool(raw_loopback and not has_proxy_headers and (not behind_proxy or _has_desktop_admin_capability(hdrs)))
    return {
        "client_host": client_host or "",
        "forwarded_for": forwarded,
        "has_proxy_headers": has_proxy_headers,
        "behind_reverse_proxy": behind_proxy,
        "raw_loopback": raw_loopback,
        "is_direct_loopback": is_direct_loopback,
    }


def _extract_client_network_info(request: Request) -> Tuple[str, str, bool]:
    """Extract (client_host, forwarded, is_direct_loopback) safely from an HTTP request."""
    client_host = getattr(request.client, "host", "") if request.client else ""
    ctx = extract_proxy_context(client_host, request.headers)
    return ctx["client_host"], ctx["forwarded_for"], ctx["is_direct_loopback"]


def resolve_request_principal(request: Request) -> Dict[str, Any]:
    """
    Resolve authoritative authentication state and principal identity for an HTTP request.

    Never trusts a self-reported device ID alone without valid auth and checks device
    revocation unconditionally.
    """
    client_host, forwarded, is_loopback = _extract_client_network_info(request)
    always_require = _is_auth_always_required()

    auth_header = request.headers.get("Authorization", "").strip()
    token: Optional[str] = None
    malformed_auth = False
    if auth_header.startswith("Bearer "):
        token = auth_header[7:].strip()
    elif auth_header:
        malformed_auth = True

    hdr_device_id = (
        request.headers.get("x-jarvis-device-id")
        or request.headers.get("x-device-id")
        or request.headers.get("x-client-id")
        or ""
    ).strip()

    from app.core import device_trust

    sanitized_hdr_id = device_trust.sanitize_device_id(hdr_device_id) if hdr_device_id else None
    header_revoked = bool(sanitized_hdr_id and device_trust.is_device_revoked(sanitized_hdr_id))

    current_api_key = getattr(config, "API_KEY", "") if config else ""
    api_key_valid = bool(token and current_api_key and verify_token_constant_time(token, current_api_key))

    device_record = None
    if token and not api_key_valid and not malformed_auth:
        device_record = device_trust.verify_device_token(
            token,
            device_id=sanitized_hdr_id if hdr_device_id else None,
            touch=False,
        )

    # Check if explicit header claims a device_id that doesn't exist in registry when using device token auth
    if malformed_auth or header_revoked:
        return {
            "authenticated": False,
            "is_loopback": is_loopback,
            "principal_id": "",
            "device_id": sanitized_hdr_id,
            "device_record": None,
            "auth_method": "revoked" if header_revoked else "malformed",
            "client_host": client_host,
        }

    # If a client passed an unparseable/overlong device id header alongside non-loopback request, reject
    if hdr_device_id and not sanitized_hdr_id and not is_loopback:
        return {
            "authenticated": False,
            "is_loopback": is_loopback,
            "principal_id": "",
            "device_id": None,
            "device_record": None,
            "auth_method": "invalid_device_id",
            "client_host": client_host,
        }

    if request.url.path == "/api/auth/verify":
        authed = bool(api_key_valid or device_record is not None)
    elif always_require or sanitized_hdr_id:
        # Companion device identities MUST present valid credentials even on loopback
        authed = bool(api_key_valid or device_record is not None)
    elif is_loopback:
        if token is not None:
            authed = bool(api_key_valid or device_record is not None)
        else:
            authed = True
    else:
        authed = bool(api_key_valid or device_record is not None)

    if not authed:
        principal_id = ""
        resolved_device_id = None
        auth_method = "none"
    elif device_record is not None:
        principal_id = device_record.principal_id
        resolved_device_id = device_record.device_id
        auth_method = "device_token"
    elif sanitized_hdr_id:
        # Never escalate a companion-identified request to desktop:loopback even on loopback
        resolved_device_id = sanitized_hdr_id
        principal_id = f"device:companion:{resolved_device_id}"
        auth_method = "api_key"
    elif is_loopback:
        principal_id = "desktop:loopback"
        resolved_device_id = None
        auth_method = "api_key" if api_key_valid else "loopback"
    elif api_key_valid:
        resolved_device_id = None
        principal_id = "device:companion"
        auth_method = "api_key"
    else:
        principal_id = ""
        resolved_device_id = None
        auth_method = "none"

    return {
        "authenticated": authed,
        "is_loopback": is_loopback,
        "principal_id": principal_id,
        "device_id": resolved_device_id,
        "device_record": device_record,
        "auth_method": auth_method,
        "client_host": client_host,
    }


def _is_request_authenticated(request: Request) -> bool:
    """Verify whether an incoming HTTP request has valid authentication."""
    auth_hdr = request.headers.get("Authorization", "").strip()
    if auth_hdr.startswith("Bearer "):
        _ = auth_hdr[7:].strip().encode("utf-8")
    return bool(resolve_request_principal(request)["authenticated"])


def authorize_session_request(
    request: Optional[Request],
    session_id: Optional[str],
    *,
    required_scope: Optional[str] = None,
    register_if_new: bool = False,
) -> Tuple[bool, str, str]:
    """
    Authorize an HTTP request against a session_id using unified principal/device policy.

    Returns (allowed, principal_id, reason). When request is None (e.g., direct Python
    function call in unit tests), defaults to internal desktop:loopback principal.
    """
    if request is None:
        return True, "desktop:loopback", "internal"

    info = resolve_request_principal(request)
    if not info["authenticated"]:
        return False, info.get("principal_id", ""), info.get("auth_method", "unauthenticated")

    principal_id = info["principal_id"]
    from app.core import device_trust

    owner_info = device_trust.get_session_owner(session_id) if session_id else None
    target_owner = owner_info[0] if owner_info else None
    target_isolated = owner_info[1] if owner_info else False

    allowed, reason = device_trust.check_principal_device_policy(
        principal_id,
        target_owner=target_owner,
        session_id=session_id,
        required_scope=required_scope,
        target_isolated=target_isolated,
    )
    if allowed and register_if_new and session_id and owner_info is None:
        device_trust.register_session_owner(session_id, principal_id)
    return allowed, principal_id, reason





def _is_origin_allowed(origin: Optional[str], host_header: Optional[str] = None) -> bool:

    """Validate whether an Origin header is permitted."""

    if not origin:

        return True



    allowed = getattr(config, "ALLOWED_ORIGINS", []) if config else []

    if origin in allowed:

        return True



    # Origin == Host is ONLY accepted if the Host header itself is allowlisted

    if host_header and _is_host_allowed(host_header):

        host_clean = host_header.strip()

        if origin.rstrip("/") == f"http://{host_clean}".rstrip("/") or origin.rstrip("/") == f"https://{host_clean}".rstrip("/"):

            return True



    if config and getattr(config, "ENABLE_LAN", False):

        try:

            parsed = urlparse(origin)

            hostname = parsed.hostname

            port = parsed.port or (443 if parsed.scheme == "https" else 80)

            if hostname:

                ip = ipaddress.ip_address(hostname)

                if ip.is_private or ip.is_loopback:

                    allowed_ports = {

                        getattr(config, "BACKEND_PORT", 8000),

                        getattr(config, "FRONTEND_PORT", 3000),

                        5500,

                    }

                    if port in allowed_ports:

                        return True

        except Exception:

            return False



    return False





# ── SSRF Prevention & Safe Network Destination Validation ─────────



_BLOCKED_NETWORKS = [

    # IPv4 Loopback

    ipaddress.ip_network("127.0.0.0/8"),

    # IPv4 RFC1918 Private

    ipaddress.ip_network("10.0.0.0/8"),

    ipaddress.ip_network("172.16.0.0/12"),

    ipaddress.ip_network("192.168.0.0/16"),

    # IPv4 Link-Local & Cloud Metadata (AWS, GCP, Azure, DigitalOcean)

    ipaddress.ip_network("169.254.0.0/16"),

    # IPv4 Carrier-Grade NAT (RFC 6598)

    ipaddress.ip_network("100.64.0.0/10"),

    # IPv4 Current network & broadcast

    ipaddress.ip_network("0.0.0.0/8"),

    ipaddress.ip_network("255.255.255.255/32"),

    # IPv4 Multicast

    ipaddress.ip_network("224.0.0.0/4"),

    # IPv4 Reserved

    ipaddress.ip_network("240.0.0.0/4"),

    # IPv6 Loopback

    ipaddress.ip_network("::1/128"),

    # IPv6 Unspecified

    ipaddress.ip_network("::/128"),

    # IPv6 Unique Local (ULA)

    ipaddress.ip_network("fc00::/7"),

    # IPv6 Link-Local

    ipaddress.ip_network("fe80::/10"),

    # IPv6 Multicast

    ipaddress.ip_network("ff00::/8"),

]



_BLOCKED_HOSTNAMES = {

    "localhost", "127.0.0.1", "0.0.0.0", "::1",

    "metadata.google.internal", "metadata", "instance-data",

    "169.254.169.254",

}





def is_ip_blocked(ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address) -> Tuple[bool, str]:

    """Check if an IP address falls within prohibited private, loopback, or metadata ranges."""

    # Unwrap IPv4-mapped IPv6 address (::ffff:127.0.0.1 -> 127.0.0.1)

    if isinstance(ip_obj, ipaddress.IPv6Address) and ip_obj.ipv4_mapped:

        ip_obj = ip_obj.ipv4_mapped



    if ip_obj.is_loopback:

        return True, "Loopback address is prohibited"

    if ip_obj.is_private:

        return True, "Private RFC1918 address is prohibited"

    if ip_obj.is_link_local:

        return True, "Link-local / cloud metadata address is prohibited"

    if ip_obj.is_multicast:

        return True, "Multicast address is prohibited"

    if ip_obj.is_reserved:

        return True, "Reserved address space is prohibited"

    if ip_obj.is_unspecified:

        return True, "Unspecified address space is prohibited"

    for net in _BLOCKED_NETWORKS:

        if ip_obj in net:

            return True, f"Blocked subnet range {net}"

    return False, ""





def _parse_nonstandard_ip(host: str) -> Optional[ipaddress.IPv4Address]:

    """Parse decimal integer, hex, or octal IPv4 forms."""

    if not host or not isinstance(host, str):

        return None

    clean = host.strip().lower()

    if clean.isdigit():

        try:

            val = int(clean)

            if 0 <= val <= 0xFFFFFFFF:

                return ipaddress.IPv4Address(val)

        except Exception:

            pass

    if clean.startswith("0x"):

        try:

            val = int(clean, 16)

            if 0 <= val <= 0xFFFFFFFF:

                return ipaddress.IPv4Address(val)

        except Exception:

            pass

    parts = clean.split(".")

    if len(parts) == 4:

        try:

            int_parts = []

            for p in parts:

                if p.startswith("0x"):

                    int_parts.append(int(p, 16))

                elif p.startswith("0") and len(p) > 1 and p.isdigit():

                    int_parts.append(int(p, 8))

                elif p.isdigit():

                    int_parts.append(int(p, 10))

                else:

                    return None

            if all(0 <= p <= 255 for p in int_parts):

                val = (int_parts[0] << 24) | (int_parts[1] << 16) | (int_parts[2] << 8) | int_parts[3]

                return ipaddress.IPv4Address(val)

        except Exception:

            pass

    return None





def validate_safe_url(url: str, resolve_dns: bool = True) -> Tuple[bool, str, Optional[str]]:

    """

    Validates a URL for SSRF vulnerabilities and returns (safe, reason, validated_ip):

    - Enforces http/https schemes.

    - Blocks localhost, private IPv4/IPv6, and cloud metadata.

    - Blocks nonstandard decimal, hex, and octal IP address forms.

    - Fails closed on DNS resolution failures.

    - Inspects all resolved IP addresses.

    - Returns the first validated IP address for anti-DNS-rebinding pinning.

    """

    if not url or not isinstance(url, str):

        return False, "Empty or invalid URL.", None



    import urllib.parse

    try:

        parsed = urllib.parse.urlparse(url.strip())

    except Exception as e:

        return False, f"URL parse error: {e}", None



    scheme = parsed.scheme.lower()

    if scheme not in ("http", "https"):

        return False, f"Disallowed scheme '{scheme}'. Only HTTP and HTTPS are permitted.", None



    hostname = parsed.hostname

    if not hostname:

        return False, "Missing hostname in URL.", None



    lower_host = hostname.lower().strip("[]")



    if lower_host in _BLOCKED_HOSTNAMES:

        return False, f"Access to internal host '{lower_host}' is prohibited.", None



    # Check for decimal/hex/octal nonstandard IP representations

    nonstandard = _parse_nonstandard_ip(lower_host)

    if nonstandard is not None:

        blocked, reason = is_ip_blocked(nonstandard)

        if blocked:

            return False, f"Nonstandard IP '{lower_host}' is blocked: {reason}.", None

        return False, f"Nonstandard IP format '{lower_host}' is prohibited.", None



    # Direct IP literal check

    try:

        ip_obj = ipaddress.ip_address(lower_host)

        blocked, reason = is_ip_blocked(ip_obj)

        if blocked:

            return False, f"Direct IP '{lower_host}' is blocked: {reason}.", None

        return True, "Safe", str(ip_obj)

    except ValueError:

        pass  # Domain name



    if resolve_dns:

        import socket

        try:

            port = parsed.port or (443 if scheme == "https" else 80)

            addr_info = socket.getaddrinfo(hostname, port, socket.AF_UNSPEC, socket.SOCK_STREAM)

            if not addr_info:

                return False, f"DNS resolution returned no records for '{hostname}'.", None

            first_safe_ip = None

            for family, socktype, proto, canonname, sockaddr in addr_info:

                ip_str = sockaddr[0]

                ip_obj = ipaddress.ip_address(ip_str)

                blocked, reason = is_ip_blocked(ip_obj)

                if blocked:

                    return False, f"Host '{hostname}' resolved to blocked IP '{ip_str}': {reason}.", None

                if first_safe_ip is None:

                    first_safe_ip = ip_str

            return True, "Safe", first_safe_ip

        except (socket.gaierror, socket.herror, OSError) as e:

            return False, f"DNS resolution failed for '{hostname}': {e}.", None



    return True, "Safe", None





def is_safe_url(url: str, resolve_dns: bool = True) -> Tuple[bool, str]:

    """Backward-compatible wrapper returning (safe, reason)."""

    safe, reason, _ = validate_safe_url(url, resolve_dns=resolve_dns)

    return safe, reason
