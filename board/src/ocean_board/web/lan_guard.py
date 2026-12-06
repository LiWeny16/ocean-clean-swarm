from __future__ import annotations

import ipaddress
from typing import Iterable


def normalize_ip(raw_ip: str | None) -> str:
    """Extract a bare IPv4/IPv6 address string from a peer/header value."""
    if not raw_ip:
        return ""
    value = raw_ip.strip().strip('"').strip("'")
    if value.startswith("[") and "]" in value:
        value = value[1 : value.index("]")]
    elif value.count(":") == 1 and "." in value:
        # IPv4 with port, e.g. 192.168.1.50:51234
        value = value.split(":", 1)[0]
    if "%" in value:
        value = value.split("%", 1)[0]
    return value


def is_lan_ip(raw_ip: str | None) -> bool:
    """Return True if raw_ip belongs to loopback, private RFC1918/ULA, or link-local LAN."""
    cleaned = normalize_ip(raw_ip)
    if not cleaned:
        return False
    try:
        addr = ipaddress.ip_address(cleaned)
    except ValueError:
        return False
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        addr = addr.ipv4_mapped
    return bool(addr.is_loopback or addr.is_private or addr.is_link_local)


def is_lan_client(
    peer_ip: str | None,
    forwarded_values: Iterable[str] = (),
) -> bool:
    """Validate that both the TCP peer and any forwarding headers are LAN addresses."""
    if not is_lan_ip(peer_ip):
        return False
    for raw in forwarded_values:
        for part in raw.split(","):
            token = part.strip()
            if not token:
                continue
            if token.lower().startswith("for="):
                token = token[4:].strip()
            if not is_lan_ip(token):
                return False
    return True
