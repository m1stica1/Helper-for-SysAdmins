"""Offline IPv4 and IPv6 subnet arithmetic for the web calculator."""
from __future__ import annotations

import ipaddress


def _json_count(value: int) -> int | str:
    """Keep small counts numeric and preserve large integers in JavaScript."""
    return value if value < 2**53 else str(value)


def tool_subnet(cidr: str) -> dict:
    if not isinstance(cidr, str) or not cidr.strip():
        raise ValueError("Введите IPv4- или IPv6-адрес с префиксом сети.")
    try:
        network = ipaddress.ip_network(cidr.strip(), strict=False)
    except ValueError as exc:
        raise ValueError(
            "Проверьте адрес и длину префикса. Примеры сетей — 192.168.1.0/24 и 2001:db8::/64."
        ) from exc

    # Match ipaddress.hosts() without enumerating the network. A point-to-point
    # link and a single-address route can use every address in the prefix.
    total = network.num_addresses
    first_address = network.network_address
    last_address = network.broadcast_address
    has_broadcast = network.version == 4 and total > 2
    first_host = first_address + 1 if total > 2 else first_address
    last_host = last_address - 1 if has_broadcast else last_address
    usable = int(last_host) - int(first_host) + 1

    return {
        "ipVersion": network.version,
        "cidr": str(network),
        "network": str(first_address),
        "lastAddress": str(last_address),
        "broadcast": str(last_address) if has_broadcast else None,
        "netmask": str(network.netmask),
        "wildcard": str(network.hostmask),
        "prefixLength": network.prefixlen,
        "totalAddresses": _json_count(total),
        "usableHosts": _json_count(usable),
        "firstHost": str(first_host),
        "lastHost": str(last_host),
        "isPrivate": network.is_private,
    }
