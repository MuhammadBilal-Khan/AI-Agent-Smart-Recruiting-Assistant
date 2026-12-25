"""Limits for the unauthenticated application form.

Two limits apply per hour: one per applicant network address, and one per
organization that still holds if an attacker spreads requests over many addresses.
"""

from __future__ import annotations

import ipaddress
import os
from dataclasses import dataclass
from typing import Union

WINDOW_SECONDS = 3600
DEFAULT_TRUSTED_PROXIES = "127.0.0.0/8,::1/128"

_Address = Union[ipaddress.IPv4Address, ipaddress.IPv6Address]
_Network = Union[ipaddress.IPv4Network, ipaddress.IPv6Network]


@dataclass(frozen=True)
class PublicFormLimits:
    per_client: int
    per_organization: int
    trusted_proxies: tuple[_Network, ...]


def _limit(name: str, default: int) -> int:
    raw = os.getenv(name, "").strip() or str(default)
    if not raw.isascii() or not raw.isdigit() or int(raw) > 1_000_000:
        raise RuntimeError(f"{name} must be a whole number from 0 (disabled) to 1000000.")
    return int(raw)


def limits_from_environment() -> PublicFormLimits:
    raw = os.getenv("TRUSTED_PROXY_CIDRS", "").strip() or DEFAULT_TRUSTED_PROXIES
    try:
        proxies = tuple(ipaddress.ip_network(value.strip()) for value in raw.split(",") if value.strip())
    except ValueError as error:
        raise RuntimeError("TRUSTED_PROXY_CIDRS must be a comma-separated list of networks.") from error
    return PublicFormLimits(
        _limit("PUBLIC_APPLICATIONS_PER_CLIENT_HOUR", 10),
        _limit("PUBLIC_APPLICATIONS_PER_ORGANIZATION_HOUR", 300),
        proxies,
    )


def _parse(value: str) -> _Address | None:
    value = value.strip()
    if value.count(":") == 1:  # some proxies append the port to an IPv4 address
        value = value.split(":")[0]
    try:
        address = ipaddress.ip_address(value.strip("[]"))
    except ValueError:
        return None
    return getattr(address, "ipv4_mapped", None) or address


def client_address(peer: str | None, forwarded_for: str, trusted: tuple[_Network, ...]) -> str | None:
    """The applicant's address, or None when only a proxy's own address is known.

    X-Forwarded-For is believed only when the connection comes from a trusted
    proxy, and is read from the right because earlier entries can be forged.
    """
    def is_trusted(address: _Address) -> bool:
        return any(address in network for network in trusted)

    address = _parse(peer or "")
    if address is None:
        return None
    if is_trusted(address):
        # Only an untrusted hop is an applicant; if all are proxies, the client is unknown.
        for value in reversed(forwarded_for.split(",")):
            address = _parse(value)
            if address is None:
                return None
            if not is_trusted(address):
                break
        else:
            return None
    if address.version == 6:
        # One subscriber normally controls a whole /64.
        return str(ipaddress.ip_network((address, 64), strict=False))
    return str(address)
