"""Loopback HTTP integration tests with isolated JSON stores."""
import json
import tempfile
import unittest
from contextlib import closing
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from unittest.mock import patch

import app
from demo import seed_demo


IP = "192.0.2.15"
ITEM = "/api/inventory-item"


class ApiTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        for name in ("NAMES_FILE", "INVENTORY_FILE", "HISTORY_FILE", "PROFILES_FILE"):
            self.addCleanup(setattr, app, name, getattr(app, name))
        app.set_data_directory(self.root)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
        self.addCleanup(self.server.server_close)
        thread = Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.01})
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(self.server.shutdown)

    def request(self, path, payload=None, *, status=200, headers=None):
        body = payload
        if payload is not None and not isinstance(payload, bytes):
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        fields = {"Content-Type": "application/json", **(headers or {})}
        with closing(HTTPConnection(*self.server.server_address, timeout=5)) as client:
            client.request("GET" if body is None else "POST", path, body=body, headers=fields)
            with client.getresponse() as response:
                self.assertEqual(response.headers.get_content_type(), "application/json")
                data = json.loads(response.read())
                self.assertEqual(response.status, status, data)
                if status >= 400:
                    self.assertTrue(data["error"])
                return data

    def test_create_and_partial_edit_preserve_other_fields(self):
        origin = f"http://127.0.0.1:{self.server.server_port}"
        card = self.request(ITEM, {"create": True, "ip": IP, "mac": None, "owner": "Ира",
                                   "device_name": "Принтер"}, headers={"Origin": origin})["device"]
        self.assertEqual(card["key"], f"ip:{IP}")
        updated = self.request(ITEM, {"key": card["key"], "notes": "Этаж 2"})["device"]
        self.assertIsNone(updated["mac"])
        self.assertEqual(updated["owner"], "Ира")
        self.assertEqual(updated["notes"], "Этаж 2")
        self.assertEqual(self.request("/api/inventory")["devices"], [updated])
        self.assertEqual(self.request("/api/names")["by_ip"], {IP: "Принтер"})

    def test_legacy_null_name_and_mac_can_be_edited(self):
        key = f"ip:{IP}"
        old = {"devices": {key: {"ip": IP, "device_name": None, "mac": None}}}
        app.INVENTORY_FILE.write_text(json.dumps(old), encoding="utf-8")
        self.assertIsNone(self.request("/api/inventory")["devices"][0]["device_name"])
        self.request(ITEM, {"key": key, "base": {"device_name": None}, "device_name": "МФУ"})
        self.assertEqual(self.request("/api/inventory")["devices"][0]["device_name"], "МФУ")

    def test_duplicate_and_stale_edits_return_conflict_without_overwriting(self):
        new = {"create": True, "ip": IP, "owner": "Ира"}
        card = self.request(ITEM, new)["device"]
        self.request(ITEM, {"key": card["key"], "owner": "Лев"})
        current = app.INVENTORY_FILE.read_bytes()
        self.request(ITEM, new, status=409)
        self.request(ITEM, {"key": card["key"], "base": card, "owner": "Олег"}, status=409)
        self.assertEqual(app.INVENTORY_FILE.read_bytes(), current)

    def test_history_clear_keeps_inventory(self):
        self.request(ITEM, {"create": True, "ip": IP})
        before = app.INVENTORY_FILE.read_bytes()
        history = {"scans": [{"id": "sample", "devices": [{"ip": IP}]}]}
        app.save_history(history)
        self.assertEqual(self.request("/api/history"), history)
        self.request("/api/history-clear", {})
        self.assertEqual(self.request("/api/history")["scans"], [])
        self.assertEqual(app.INVENTORY_FILE.read_bytes(), before)

    def test_damaged_store_blocks_reads_and_writes_without_leaking_data(self):
        for file, read, write, payload in (
            (app.INVENTORY_FILE, "/api/inventory", ITEM, {"create": True, "ip": IP}),
            (app.HISTORY_FILE, "/api/history", "/api/history-clear", {}),
        ):
            with self.subTest(path=read):
                damaged = b'{"private":'
                file.write_bytes(damaged)
                self.request(read, status=500)
                error = self.request(write, payload, status=500)["error"]
                self.assertNotIn("private", error)
                self.assertNotIn(str(self.root), error)
                self.assertEqual(file.read_bytes(), damaged)

    def test_invalid_json_and_wrong_content_type_do_not_create_records(self):
        for raw in (b"{", b"[]", b"null", b'{"a":1,"a":2}', b'{"a":NaN}', b'{"a":1e999}'):
            self.request(ITEM, raw, status=400)
        self.request(ITEM, {"ip": IP}, status=400, headers={"Content-Type": "text/plain"})
        self.assertFalse(app.INVENTORY_FILE.exists())

    def test_device_name_failure_does_not_change_inventory(self):
        self.request(ITEM, {"create": True, "ip": IP, "device_name": "МФУ"})
        before = app.INVENTORY_FILE.read_bytes()
        app.NAMES_FILE.write_bytes(b"{")
        self.request("/api/device-name", {"ip": IP, "name": "Принтер"}, status=500)
        self.assertEqual(app.INVENTORY_FILE.read_bytes(), before)

    def test_profile_create_edit_and_stale_delete(self):
        app.save_profiles({"profiles": []})
        payload = {"name": "Этаж 1", "cidr": "192.168.10.0/24", "ports": "80"}
        first = self.request("/api/profile", payload)["profile"]
        second = self.request("/api/profile", {**payload, "name": "Этаж 2"})["profile"]
        self.request("/api/profile", payload, status=409)
        self.request("/api/profile", {**first, "name": second["name"]}, status=409)
        profile = self.request("/api/profile", {**first, "name": "Архив"})["profile"]
        self.assertEqual(profile["id"], first["id"])
        self.request("/api/profile-delete", {"id": first["id"]})
        self.request("/api/profile-delete", {"id": first["id"]}, status=409)
        self.request("/api/profile", first, status=409)
        self.assertEqual(self.request("/api/profiles")["profiles"], [second])

    def test_invalid_host_and_cross_origin_requests_are_refused(self):
        for headers in ({"Host": "invalid.example"}, {"Origin": "https://invalid.example"},
                        {"Origin": "null"}, {"Sec-Fetch-Site": "cross-site"}):
            with self.subTest(headers=headers):
                self.request("/api/inventory", status=403, headers=headers)
                self.request(ITEM, {"create": True, "ip": IP}, status=403, headers=headers)
        self.assertFalse(app.INVENTORY_FILE.exists())

    def test_subnet_large_counts_survive_http_json(self):
        result = self.request("/api/tools/subnet", {"cidr": "2001:db8::1/64"})
        self.assertEqual(result["usableHosts"], "18446744073709551615")
        self.assertIsNone(result["broadcast"])
        self.request("/api/tools/subnet", {"cidr": "bad"}, status=400)

    def test_demo_uses_fixtures_and_never_calls_diagnostics(self):
        seed_demo(self.root)
        self.server.demo = True
        with patch("app.guess_local_cidr") as detect, patch("app.local_system_info") as system, \
                patch("app.tool_dns") as dns:
            self.assertTrue(self.request("/api/defaults")["demo"])
            self.assertTrue(self.request("/api/inventory")["devices"])
            self.assertTrue(self.request("/api/history")["scans"])
            self.request("/api/tools/system", status=400)
            self.request("/api/tools/dns", {"host": "localhost"}, status=400)
            detect.assert_not_called()
            system.assert_not_called()
            dns.assert_not_called()
