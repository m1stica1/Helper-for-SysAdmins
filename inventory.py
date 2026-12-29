"""Inventory identity, user edits and observation reconciliation. No network I/O."""
from __future__ import annotations

import ipaddress
import re
from datetime import datetime

FIELDS = ("device_name", "category", "owner", "location", "status", "notes")
STATUSES = ("", "active", "reserved", "maintenance", "retired")


class ConflictError(ValueError):
    """The submitted card no longer matches the current inventory."""


def normalize_mac(value: str | None) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError("Проверьте MAC-адрес.")
    mac = value.strip().replace("-", ":").upper()
    if mac in ("", "NONE"):  # A previous version serialized Python None as "NONE".
        return None
    if not re.fullmatch(r"[A-F0-9]{2}(:[A-F0-9]{2}){5}", mac):
        raise ValueError("Введите MAC-адрес в формате AA:BB:CC:DD:EE:FF.")
    return mac


def inventory_key(ip: str, mac: str | None = None) -> str:
    return f"mac:{mac}" if mac else f"ip:{ip}"


def normalize_records(records: dict) -> dict:
    """Adapt old cards in memory. Refuse ambiguous keys instead of dropping a record."""
    normalized = {}
    for raw_key, card in records.items():
        if not isinstance(card.get("ip"), str):
            raise ValueError
        ip = str(ipaddress.ip_address(card["ip"]))
        mac = normalize_mac(card.get("mac"))
        if raw_key.startswith("mac:"):
            key_mac = normalize_mac(raw_key[4:])
            if mac and key_mac and mac != key_mac:
                raise ValueError
            mac = mac or key_mac
        if any(card.get(field) is not None and not isinstance(card[field], str)
               for field in (*FIELDS, "hostname", "manual_name", "name_ip", "name_source")):
            raise ValueError
        key = inventory_key(ip, mac)
        if key in normalized:
            raise ValueError
        card.update(key=key, ip=ip, mac=mac)
        # Older edits changed device_name without updating its original source.
        source = card.get("name_source")
        name = card.get("device_name")
        dns_name = (card.get("hostname") or "").split(".")[0]
        if name and "manual_name" not in card and (
            source in (None, "", "manual_ip", "manual_mac") or
            (source == "dns" and dns_name and name != dns_name)
        ):
            card["manual_name"] = name
        if "manual_name" in card:
            card.setdefault("name_ip", ip)
        normalized[key] = card
    return normalized


def new_record(ip: str, mac: str | None, now: str) -> dict:
    return {
        "key": inventory_key(ip, mac), "ip": ip, "mac": mac,
        "first_seen": None, "seen_count": 0, "created_at": now,
        **dict.fromkeys(FIELDS, ""),
    }


def name_index(legacy: dict, records: dict) -> dict:
    """Overlay inventory labels on old device_names.json without rewriting it."""
    # Remove obsolete legacy aliases before applying explicit IP-only labels.
    for card in records.values():
        if card.get("mac") and "manual_name" in card:
            legacy["by_ip"].pop(card.get("name_ip", card["ip"]), None)
    for card in records.values():
        if "manual_name" not in card:
            continue
        name = card["manual_name"]
        mac = card.get("mac")
        index, key = ("by_mac", mac) if mac else ("by_ip", card["ip"])
        if name:
            legacy[index][key] = name
        else:
            legacy[index].pop(key, None)
    return legacy


def _check_fields(payload: dict, record: dict) -> None:
    base = payload.get("base", {})
    if not isinstance(base, dict):
        raise ValueError("Некорректная исходная карточка.")
    for field in FIELDS:
        if field not in payload:
            continue
        value = payload[field]
        if not isinstance(value, str) or len(value.strip()) > 500:
            raise ValueError("Поля карточки должны содержать не более 500 символов.")
        value = value.strip()
        current = record.get(field) or ""
        if field in base and (base[field] or "") != current and value != current:
            raise ConflictError("Карточка изменилась в другом окне. Обновите данные перед сохранением.")
        if field == "status" and value not in STATUSES and value != current:
            raise ValueError("Неизвестный статус устройства.")
        record[field] = value
        if field == "device_name":
            record["manual_name"] = value
            record.setdefault("name_ip", record["ip"])
            record["name_source"] = ("manual_mac" if record["mac"] else "manual_ip") if value else None


def edit_record(records: dict, payload: dict) -> dict:
    """An explicit key edits a card. Never replace newer network facts from a stale form."""
    key = payload.get("key")
    if key is not None and not isinstance(key, str):
        raise ValueError("Некорректный ключ карточки.")
    now = datetime.now().isoformat(timespec="seconds")
    if key:
        if payload.get("create"):
            raise ConflictError("При создании карточки ключ назначается автоматически.")
        if key not in records:
            raise ConflictError("Карточка изменилась. Обновите инвентарь.")
        record = records[key].copy()
    else:
        try:
            ip = str(ipaddress.ip_address(str(payload.get("ip", "")).strip()))
        except ValueError as exc:
            raise ValueError("Укажите корректный IP-адрес.") from exc
        mac = normalize_mac(payload.get("mac"))
        key = inventory_key(ip, mac)
        existing = records.get(key)
        if payload.get("create") and (existing or any(r["ip"] == ip for r in records.values())):
            raise ConflictError("Устройство с таким IP или MAC уже есть в инвентаре.")
        if not existing and not mac:
            matches = [r for r in records.values() if r.get("ip") == ip]
            if len(matches) > 1:
                raise ConflictError("Уточните устройство по MAC-адресу в инвентаре.")
            if matches:
                existing = matches[0]
                key = existing["key"]
        record = existing.copy() if existing else new_record(ip, mac, now)

    _check_fields(payload, record)
    record["updated_at"] = now
    records[key] = record
    return record


def merge_observations(records: dict, devices: list) -> None:
    now = datetime.now().isoformat(timespec="seconds")
    by_ip = {}
    for key, record in records.items():
        by_ip.setdefault(record["ip"], set()).add(key)

    for device in devices:
        ip, mac = device.ip, normalize_mac(device.mac)
        key = inventory_key(ip, mac)
        at_ip = by_ip.setdefault(ip, set())
        fallback = inventory_key(ip)
        if mac and key not in records and at_ip == {fallback}:
            # Upgrade an IP-only card. Never discard an independent conflicting card.
            records[key] = records.pop(fallback)
            at_ip.remove(fallback)
        elif not mac and key not in records and len(at_ip) == 1:
            key = next(iter(at_ip))

        record = records.get(key) or new_record(ip, mac, now)
        if record["ip"] != ip:
            by_ip[record["ip"]].discard(key)
        at_ip.add(key)
        record.update({
            "key": key, "ip": ip, "mac": mac or record.get("mac"),
            "hostname": device.hostname, "last_latency_ms": device.latency_ms,
            "open_ports": device.open_ports, "last_seen": device.last_seen, "updated_at": now,
        })
        if record.get("manual_name"):
            record["device_name"] = record["manual_name"]
            record["name_source"] = "manual_mac" if record["mac"] else "manual_ip"
        elif not ("manual_name" in record and device.name_source in ("manual_ip", "manual_mac")):
            record["device_name"] = device.device_name
            record["name_source"] = device.name_source
        record["first_seen"] = record.get("first_seen") or device.last_seen
        record["seen_count"] = int(record.get("seen_count", 0)) + 1
        records[key] = record
