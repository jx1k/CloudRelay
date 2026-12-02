"""URL trust checks shared by the client and the downloader."""

from __future__ import annotations

import ipaddress


def forbidden_host(host: str) -> bool:
    """True for localhost and literal addresses that must not be fetched."""
    host = host.lower().rstrip(".")
    if host == "localhost" or host.endswith(".localhost"):
        return True
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return False
    return (
        address.is_private
        or address.is_loopback
        or address.is_link_local
        or address.is_reserved
        or address.is_multicast
        or address.is_unspecified
    )
