import unittest
from copy import deepcopy
from types import SimpleNamespace

from inventory import ConflictError, edit_record, merge_observations, name_index, normalize_records


IP = "192.0.2.10"
MOVED = "192.0.2.11"
MAC = "02:AA:BB:CC:DD:01"


def observation(ip=IP, mac=MAC, seen="2026-01-02", source="dns"):
    return SimpleNamespace(
        ip=ip, mac=mac, last_seen=seen, name_source=source, device_name="observed",
        hostname="observed.example", latency_ms=3, open_ports=[],
    )


class InventoryTests(unittest.TestCase):
    def setUp(self):
        self.records = {}

    def create(self, **fields):
        return edit_record(self.records, {"create": True, "ip": IP, **fields})

    def test_manual_name_and_metadata_follow_mac_to_new_ip(self):
        card = self.create(mac=MAC, device_name="Принтер", owner="Ира", notes="Лазерный")
        merge_observations(self.records, [observation(), observation(MOVED, seen="2026-01-03")])
        self.assertEqual(len(self.records), 1)
        current = self.records[card["key"]]
        self.assertEqual((current["ip"], current["name_source"]), (MOVED, "manual_mac"))
        self.assertEqual((current["device_name"], current["owner"], current["notes"]),
                         ("Принтер", "Ира", "Лазерный"))
        self.assertEqual((current["first_seen"], current["last_seen"], current["seen_count"]),
                         ("2026-01-02", "2026-01-03", 2))
        names = name_index({"by_ip": {}, "by_mac": {}}, self.records)
        self.assertEqual(names["by_mac"], {MAC: "Принтер"})

    def test_null_mac_then_upgrade_then_missing_mac(self):
        original = self.create(mac=None, location="Склад", status="reserved")
        self.assertIsNone(original["mac"])
        self.assertEqual(original["key"], f"ip:{IP}")
        merge_observations(self.records, [observation(mac=MAC.lower().replace(":", "-")),
                                          observation(mac=None)])
        self.assertEqual(list(self.records), [f"mac:{MAC}"])
        card = self.records[f"mac:{MAC}"]
        self.assertEqual((card["mac"], card["location"], card["status"]), (MAC, "Склад", "reserved"))
        with self.assertRaises(ConflictError):
            edit_record(self.records, {"key": f"ip:{IP}", "owner": "stale"})

    def test_independent_ip_card_survives_mac_collision(self):
        self.create(owner="first")
        self.create(ip=MOVED, mac=MAC, owner="second")
        merge_observations(self.records, [observation()])
        self.assertEqual(self.records[f"ip:{IP}"]["owner"], "first")
        self.assertEqual(self.records[f"mac:{MAC}"]["owner"], "second")

    def test_ip_and_mac_labels_survive_in_either_record_order(self):
        self.create(device_name="IP label")
        self.create(ip=MOVED, mac=MAC, device_name="MAC label")
        merge_observations(self.records, [observation()])
        for records in (self.records, dict(reversed(self.records.items()))):
            names = name_index({"by_ip": {IP: "legacy"}, "by_mac": {}}, records)
            self.assertEqual(names, {"by_ip": {IP: "IP label"}, "by_mac": {MAC: "MAC label"}})

    def test_partial_edit_ignores_stale_address_and_unedited_base_fields(self):
        card = self.create(mac=MAC, owner="first", notes="text")
        merge_observations(self.records, [observation(MOVED)])
        updated = edit_record(self.records, {
            "key": card["key"], "ip": IP, "mac": None, "notes": " updated ",
            "base": {"notes": "text", "owner": "stale"},
        })
        self.assertEqual((updated["ip"], updated["mac"]), (MOVED, MAC))
        self.assertEqual((updated["owner"], updated["notes"]), ("first", "updated"))

    def test_conflict_rejects_entire_patch(self):
        card = self.create(owner="current")
        before = deepcopy(self.records)
        with self.assertRaises(ConflictError):
            edit_record(self.records, {
                "key": card["key"], "category": "ПК", "owner": "new", "base": {"owner": "stale"},
            })
        self.assertEqual(self.records, before)

    def test_clearing_label_suppresses_legacy_names_but_allows_dns(self):
        card = self.create(mac=MAC, device_name="legacy")
        edit_record(self.records, {"key": card["key"], "device_name": ""})
        names = name_index({"by_ip": {IP: "legacy"}, "by_mac": {MAC: "legacy"}}, self.records)
        self.assertEqual(names, {"by_ip": {}, "by_mac": {}})
        merge_observations(self.records, [observation(source="manual_mac")])
        self.assertFalse(self.records[card["key"]]["device_name"])
        merge_observations(self.records, [observation()])
        self.assertEqual(self.records[card["key"]]["device_name"], "observed")

    def test_invalid_creation_does_not_insert_partial_records(self):
        for fields in ({"ip": "not-an-ip"}, {"mac": "invalid"}, {"notes": "x" * 501},
                       {"status": "invalid"}, {"owner": None}):
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                self.create(**fields)
        self.assertEqual(self.records, {})

    def test_duplicate_ip_or_mac_cannot_overwrite_existing_card(self):
        self.create(mac=MAC, owner="original")
        before = deepcopy(self.records)
        for fields in ({"mac": None}, {"mac": "02:AA:BB:CC:DD:02"}, {"ip": MOVED, "mac": MAC.lower()}):
            with self.subTest(fields=fields), self.assertRaises(ConflictError):
                self.create(**fields, owner="new")
        self.assertEqual(self.records, before)

    def test_create_with_existing_key_cannot_turn_into_edit(self):
        card = self.create(owner="original")
        with self.assertRaises(ConflictError):
            self.create(key=card["key"], owner="new")
        self.assertEqual(self.records[card["key"]]["owner"], "original")

    def test_old_inventory_only_names_survive_new_observations(self):
        for source in (None, "dns"):
            with self.subTest(source=source):
                old = {"ip": IP, "mac": "NONE", "device_name": "Принтер",
                       "hostname": "printer.example", "name_source": source}
                records = normalize_records({f"ip:{IP}": old})
                merge_observations(records, [observation()])
                self.assertEqual(records[f"mac:{MAC}"]["device_name"], "Принтер")

    def test_genuine_dns_name_can_still_change(self):
        old = {"ip": IP, "device_name": "printer", "hostname": "printer.example", "name_source": "dns"}
        records = normalize_records({f"ip:{IP}": old})
        merge_observations(records, [observation()])
        self.assertEqual(records[f"mac:{MAC}"]["device_name"], "observed")

    def test_old_name_does_not_return_after_rename_and_move(self):
        card = self.create(mac=MAC, device_name="Старое")
        edit_record(self.records, {"key": card["key"], "device_name": "Новое"})
        merge_observations(self.records, [observation(MOVED)])
        legacy = {"by_ip": {IP: "Старое", MOVED: "Другое"}, "by_mac": {MAC: "Старое"}}
        self.assertEqual(name_index(legacy, self.records),
                         {"by_ip": {MOVED: "Другое"}, "by_mac": {MAC: "Новое"}})

    def test_hyphenated_mac_is_normalized_and_ambiguity_is_rejected(self):
        old = MAC.lower().replace(":", "-")
        card = {"ip": IP, "mac": old, "owner": "Ира"}
        records = normalize_records({f"mac:{old}": card.copy()})
        merge_observations(records, [observation(MOVED)])
        self.assertEqual(list(records), [f"mac:{MAC}"])
        self.assertEqual(records[f"mac:{MAC}"]["owner"], "Ира")
        with self.assertRaises(ValueError):
            normalize_records({f"mac:{old}": card.copy(), f"mac:{MAC}": card.copy()})
