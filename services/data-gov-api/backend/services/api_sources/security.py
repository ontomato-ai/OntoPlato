"""Outbound URL validation for declarative API connectors."""
from __future__ import annotations

import ipaddress
import socket
from dataclasses import dataclass, field
from typing import Callable, Iterable
from urllib.parse import SplitResult, urlsplit, urlunsplit


AddressResolver = Callable[[str], Iterable[str]]

_RFC1918_NETWORKS = (
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
)
_ULA_NETWORK = ipaddress.ip_network("fc00::/7")


def normalize_address(value: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address:
    address = ipaddress.ip_address(value)
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
        return address.ipv4_mapped
    return address


def _is_approved_private_address(
    address: ipaddress.IPv4Address | ipaddress.IPv6Address,
) -> bool:
    if isinstance(address, ipaddress.IPv4Address):
        return any(address in network for network in _RFC1918_NETWORKS)
    return address in _ULA_NETWORK


def _replace_url_host(parsed: SplitResult, address: str) -> str:
    rendered_host = f"[{address}]" if ":" in address else address
    port = parsed.port
    netloc = rendered_host if port is None else f"{rendered_host}:{port}"
    return urlunsplit((parsed.scheme, netloc, parsed.path, parsed.query, parsed.fragment))


def _host_header(parsed: SplitResult) -> str:
    host = str(parsed.hostname or "")
    rendered_host = f"[{host}]" if ":" in host else host
    port = parsed.port
    default_port = 443 if parsed.scheme.lower() == "https" else 80
    return rendered_host if port is None or port == default_port else f"{rendered_host}:{port}"


@dataclass(frozen=True)
class PreparedOutboundRequest:
    url: str
    host_header: str
    sni_hostname: str
    resolved_address: str


def resolve_host_addresses(host: str) -> set[str]:
    try:
        return {str(normalize_address(host))}
    except ValueError:
        try:
            return {
                str(normalize_address(item[4][0]))
                for item in socket.getaddrinfo(host, None)
            }
        except (OSError, ValueError) as exc:
            raise ValueError("outbound host cannot be resolved") from exc


@dataclass(frozen=True)
class OutboundSecurityPolicy:
    allowed_hosts: set[str] = field(default_factory=set)
    allow_private_hosts: set[str] = field(default_factory=set)
    require_tls: bool = True
    address_resolver: AddressResolver = field(
        default=resolve_host_addresses,
        repr=False,
        compare=False,
    )

    def prepare_request(self, url: str) -> PreparedOutboundRequest:
        parsed = urlsplit(str(url or ""))
        host = str(parsed.hostname or "").lower().rstrip(".")
        scheme = str(parsed.scheme or "").lower()
        allowed = {str(item).lower().rstrip(".") for item in self.allowed_hosts}
        private_allowed = {
            str(item).lower().rstrip(".") for item in self.allow_private_hosts
        }
        if scheme not in ({"https"} if self.require_tls else {"http", "https"}):
            raise ValueError("outbound URL scheme is not allowed")
        if not host or host not in allowed:
            raise ValueError(f"outbound host is not allowed: {host or '<missing>'}")
        if parsed.username is not None or parsed.password is not None:
            raise ValueError("outbound URL credentials are not allowed")
        try:
            addresses = {
                normalize_address(value)
                for value in self.address_resolver(host)
            }
        except (OSError, ValueError) as exc:
            raise ValueError("outbound host cannot be resolved") from exc
        if not addresses:
            raise ValueError("outbound host cannot be resolved")
        for address in addresses:
            if (
                address.is_loopback
                or address.is_link_local
                or (
                    isinstance(address, ipaddress.IPv6Address)
                    and address.is_site_local
                )
                or address.is_reserved
                or address.is_unspecified
                or address.is_multicast
            ):
                raise ValueError("outbound host resolves to a private or local address")
            if address.is_global:
                continue
            if _is_approved_private_address(address) and host in private_allowed:
                continue
            raise ValueError("outbound host resolves to a private or local address")
        selected = min(
            addresses,
            key=lambda address: (address.version != 4, int(address)),
        )
        return PreparedOutboundRequest(
            url=_replace_url_host(parsed, str(selected)),
            host_header=_host_header(parsed),
            sni_hostname=host,
            resolved_address=str(selected),
        )

    def validate_url(self, url: str) -> None:
        self.prepare_request(url)
