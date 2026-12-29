"""Synthetic data for a temporary, offline walkthrough."""
from datetime import datetime, timedelta
from pathlib import Path

from inventory import edit_record
from storage import write_store


def seed_demo(directory: Path) -> None:
    records = {}
    now = datetime.now().replace(microsecond=0)
    samples = [
        ("АРМ бухгалтерии", "ПК", "Анна Белова", "Кабинет 203", "active"),
        ("МФУ приёмной", "МФУ", "Иван Соколов", "Приёмная", "maintenance"),
        ("Сервер документов", "Сервер", "ИТ-отдел", "Серверная", "active"),
        ("Ноутбук отдела продаж", "Ноутбук", "Олег Смирнов", "Кабинет 105", "active"),
        ("Резервный ноутбук", "Ноутбук", "", "Склад", "reserved"),
        ("Проектор", "Проектор", "", "Переговорная", "retired"),
    ]
    snapshots = []
    for i, (name, category, owner, location, status) in enumerate(samples, 1):
        card = edit_record(records, dict(
            create=True, ip=f"192.168.10.{10+i}", mac=f"02:00:00:00:00:{i:02X}",
            device_name=name, category=category, owner=owner, location=location, status=status,
        ))
        if i < 5:
            card.update(seen_count=2, first_seen=(now - timedelta(days=1)).isoformat(),
                        last_seen=now.isoformat())
            snapshots.append({k: card[k] for k in ("ip", "mac", "device_name")})
    write_store(directory / "inventory.json", {"devices": records})
    write_store(directory / "scan_profiles.json", {"profiles": []})
    write_store(directory / "scan_history.json", {"scans": [
        {"id": f"example-{i}", "cidr": "192.168.10.0/24", "hostCount": 254,
         "activeCount": len(snapshots), "devices": snapshots, "durationSeconds": 4 + i,
         "ports": [], "openPortTotal": 0, "scannedAt": (now - timedelta(days=i)).isoformat()}
        for i in range(2)
    ]})
