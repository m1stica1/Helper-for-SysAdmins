import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from storage import StorageError, locked, read_store, write_store


class StorageTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)
        self.path = self.directory / "inventory.json"

    def test_missing_file_returns_independent_defaults_without_writing(self):
        default = {"devices": {}}
        read_store(self.path, default)["devices"]["new"] = {}
        self.assertEqual(read_store(self.path, default), {"devices": {}})
        self.assertFalse(self.path.exists())

    def test_legacy_records_and_extensions_survive_round_trip(self):
        data = {"devices": {"ip:127.0.0.1": {"owner": "Ирина"}}, "extra": 1}
        self.path.write_text(json.dumps(data), encoding="utf-8-sig")
        restored = read_store(self.path, {"devices": {}})
        self.assertEqual(restored, data)
        write_store(self.path, restored)
        self.assertIn("Ирина", self.path.read_text(encoding="utf-8"))
        self.assertEqual(read_store(self.path, {"devices": {}}), data)

    def test_names_can_have_only_one_legacy_index(self):
        names = {"by_ip": {"127.0.0.1": "Локальный"}}
        write_store(self.path, names)
        self.assertEqual(
            read_store(self.path, {"by_ip": {}, "by_mac": {}}),
            {**names, "by_mac": {}},
        )

    def test_invalid_store_is_not_reset_or_exposed(self):
        cases = [
            ({"devices": {}}, b'{"private":'),
            ({"devices": {}}, b"\xff"),
            ({"devices": {}}, b'[]'),
            ({"devices": {}}, b'{"other":{}}'),
            ({"devices": {}}, b'{"devices":[]}'),
            ({"devices": {}}, b'{"devices":{"private":null}}'),
            ({"devices": {}}, b'{"devices":{"a":{"owner":"private"},"a":{}}}'),
            ({"devices": {}}, b'{"devices":{"a":{"latency":NaN}}}'),
            ({"by_ip": {}, "by_mac": {}}, b'{"by_ip":{"private":42}}'),
            ({"profiles": []}, b'{"profiles":[null]}'),
            ({"scans": []}, b'{"scans":{}}'),
            ({"scans": []}, b'{"scans":[{"devices":["private"]}]}'),
        ]
        for default, raw in cases:
            with self.subTest(raw=raw):
                self.path.write_bytes(raw)
                with self.assertRaises(StorageError) as caught:
                    read_store(self.path, default)
                message = str(caught.exception)
                self.assertIn(self.path.name, message)
                self.assertNotIn(str(self.directory), message)
                self.assertNotIn("private", message)
                self.assertEqual(self.path.read_bytes(), raw)

    def test_read_error_is_distinct_from_missing_file(self):
        with patch.object(Path, "open", side_effect=PermissionError("private")):
            with self.assertRaises(StorageError) as caught:
                read_store(self.path, {"devices": {}})
        self.assertNotIn("private", str(caught.exception))

    def test_failed_flush_or_replace_preserves_original_and_removes_temp(self):
        original = b'{"devices":{}}'
        self.path.write_bytes(original)
        for method in ("fsync", "replace"):
            with self.subTest(method=method):
                with patch("storage.os." + method, side_effect=OSError("private")):
                    with self.assertRaises(StorageError) as caught:
                        write_store(self.path, {"devices": {"new": {}}})
                self.assertNotIn("private", str(caught.exception))
                self.assertNotIn(str(self.directory), str(caught.exception))
                self.assertEqual(self.path.read_bytes(), original)
                self.assertEqual(list(self.directory.iterdir()), [self.path])

    def test_nonserializable_value_does_not_create_store_or_leave_temp(self):
        with self.assertRaises(StorageError):
            write_store(self.path, {"devices": {"bad": object()}})
        self.assertFalse(list(self.directory.iterdir()))

    def test_concurrent_nested_mutations_preserve_every_entry(self):
        @locked
        def append(index):
            data = read_store(self.path, {"scans": []})
            data["scans"].append({"id": index})
            write_store(self.path, data)

        self.assertEqual(append.__name__, "append")
        with ThreadPoolExecutor(max_workers=8) as pool:
            list(pool.map(append, range(24)))
        records = read_store(self.path, {"scans": []})["scans"]
        self.assertCountEqual([row["id"] for row in records], range(24))
