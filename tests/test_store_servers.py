import json
import tempfile
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from store import Store


class ServerStoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = str(Path(self.tmp.name) / "d.json")
        self.store = Store(self.path)

    def tearDown(self):
        self.tmp.cleanup()

    def test_add_list_and_persist(self):
        s = self.store.add_server("Office NAS", "http://10.0.0.5:8890/")
        self.assertEqual(s, {"id": "office-nas", "name": "Office NAS", "url": "http://10.0.0.5:8890"})
        self.assertEqual(Store(self.path).list_servers(), [s])

    def test_ids_are_unique_and_safe(self):
        a = self.store.add_server("Box", "http://a")
        b = self.store.add_server("Box", "http://b")
        c = self.store.add_server("!!!", "http://c")
        self.assertEqual([a["id"], b["id"], c["id"]], ["box", "box-2", "server"])

    def test_validation(self):
        for name, url in (("", "http://a"), ("x" * 61, "http://a"), ("ok", "ftp://a"), ("ok", "a:1")):
            with self.assertRaises(ValueError):
                self.store.add_server(name, url)
        self.assertEqual(self.store.list_servers(), [])

    def test_limit(self):
        for i in range(50):
            self.store.add_server(f"s{i}", "http://a")
        with self.assertRaises(ValueError):
            self.store.add_server("more", "http://a")

    def test_update(self):
        s = self.store.add_server("A", "http://a")
        u = self.store.update_server(s["id"], name="B", url="http://b/")
        self.assertEqual((u["id"], u["name"], u["url"]), ("a", "B", "http://b"))
        with self.assertRaises(ValueError):
            self.store.update_server("a", id="x")
        with self.assertRaises(KeyError):
            self.store.update_server("nope", name="x")

    def test_delete_removes_overrides_of_that_server_only(self):
        s = self.store.add_server("A", "http://a")
        self.store.set_hidden("srv:a:docker:nas:web", True)
        self.store.set_hidden("srv:ab:docker:nas:web", True)
        self.store.delete_server(s["id"])
        self.assertEqual(self.store.list_servers(), [])
        self.assertEqual(list(self.store.overrides()), ["srv:ab:docker:nas:web"])
        with self.assertRaises(KeyError):
            self.store.delete_server("a")

    def test_old_file_without_servers_loads(self):
        Path(self.path).write_text(json.dumps({"version": 1, "manual": [], "overrides": {}}))
        self.assertEqual(Store(self.path).list_servers(), [])

    def test_malformed_server_items_are_dropped_on_load(self):
        good = {"id": "a", "name": "A", "url": "http://a"}
        Path(self.path).write_text(json.dumps({"version": 1, "servers": [good, {"id": "b"}, "x", {"id": "", "name": "n", "url": "u"}]}))
        self.assertEqual(Store(self.path).list_servers(), [good])

    def test_bad_servers_field_is_treated_as_corrupt(self):
        Path(self.path).write_text(json.dumps({"version": 1, "servers": "x"}))
        self.assertEqual(Store(self.path).list_servers(), [])
        self.assertTrue(list(Path(self.tmp.name).glob("d.json.corrupt-*")))


if __name__ == "__main__":
    unittest.main()