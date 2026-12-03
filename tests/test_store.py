import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import store as store_module  # noqa: E402
from store import Store  # noqa: E402


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "data", "dashboard_data.json")

    def tearDown(self):
        self.tmp.cleanup()

    def test_missing_file_starts_empty(self):
        s = Store(self.path)
        self.assertEqual(s.list_manual(), [])
        self.assertEqual(s.overrides(), {})

    def test_everything_survives_a_restart(self):
        s = Store(self.path)
        entry = s.add_manual("Old NAS", "http://192.168.1.50:5000/", "backup box", "port")
        s.set_hidden("docker:nas:dozzle", True)
        s.set_name("truenas:scrutiny", "Disks")

        again = Store(self.path)  # new object = restart
        self.assertEqual(again.list_manual(), [entry])
        self.assertEqual(again.overrides()["docker:nas:dozzle"], {"hidden": True})
        self.assertEqual(again.overrides()["truenas:scrutiny"], {"name": "Disks"})

    def test_update_and_delete_manual(self):
        s = Store(self.path)
        entry = s.add_manual("A", "http://a.lan/")
        s.set_hidden(f"manual:{entry['id']}", True)
        updated = s.update_manual(entry["id"], name="B", check="port")
        self.assertEqual((updated["name"], updated["check"]), ("B", "port"))
        s.delete_manual(entry["id"])
        self.assertEqual(Store(self.path).list_manual(), [])
        self.assertEqual(Store(self.path).overrides(), {})  # its override is gone too
        with self.assertRaises(KeyError):
            s.delete_manual(entry["id"])
        with self.assertRaises(KeyError):
            s.update_manual("nope", name="x")

    def test_validation(self):
        s = Store(self.path)
        bad = [
            dict(name="", url="http://a/"),
            dict(name="x" * 61, url="http://a/"),
            dict(name="ok", url="javascript:alert(1)"),
            dict(name="ok", url="ftp://a/"),
            dict(name="ok", url="http://"),
            dict(name="ok", url="http://a/" + "x" * 500),
            dict(name="ok", url="http://a/", note="n" * 201),
            dict(name="ok", url="http://a/", check="ping"),
        ]
        for kwargs in bad:
            with self.assertRaises(ValueError, msg=str(kwargs)):
                s.add_manual(**kwargs)
        self.assertEqual(s.list_manual(), [])
        self.assertFalse(os.path.exists(self.path))  # nothing invalid was ever written
        with self.assertRaises(ValueError):
            s.update_manual(s.add_manual("a", "http://a/")["id"], colour="red")

    def test_override_set_and_clear(self):
        s = Store(self.path)
        s.set_hidden("k", True)
        s.set_name("k", "Nice")
        s.set_hidden("k", None)
        self.assertEqual(s.overrides(), {"k": {"name": "Nice"}})
        s.set_name("k", None)
        self.assertEqual(s.overrides(), {})
        s.set_hidden("k", False)  # explicit "show"
        self.assertEqual(s.overrides(), {"k": {"hidden": False}})
        with self.assertRaises(ValueError):
            s.set_hidden("", True)

    def test_apply_hide_show_rename_without_touching_the_input(self):
        s = Store(self.path)
        s.set_hidden("docker:nas:a", True)
        s.set_hidden("docker:nas:b", False)  # shows something hidden by label
        s.set_name("docker:nas:a", "Renamed")
        entries = [
            {"key": "docker:nas:a", "name": "a", "hidden": False, "uis": []},
            {"key": "docker:nas:b", "name": "b", "hidden": True, "uis": []},
            {"key": "docker:nas:c", "name": "c", "hidden": False, "uis": []},
        ]
        result = s.apply(entries)
        self.assertEqual([(e["name"], e["hidden"]) for e in result],
                         [("Renamed", True), ("b", False), ("c", False)])
        self.assertEqual(result[0]["original_name"], "a")
        self.assertEqual(entries[0]["name"], "a")  # input unchanged

    def test_overrides_for_missing_entries_are_kept(self):
        s = Store(self.path)
        s.set_hidden("docker:nas:stopped", True)
        s.apply([])  # the container is not running right now
        self.assertIn("docker:nas:stopped", Store(self.path).overrides())

    def test_manual_entries_shape(self):
        s = Store(self.path)
        e = s.add_manual("Cam", "https://cam.lan:8443/", "garage", "http")
        item = s.manual_entries()[0]
        self.assertEqual(item["key"], f"manual:{e['id']}")
        self.assertEqual(item["source"], "manual")
        self.assertEqual(item["uis"][0]["url"], "https://cam.lan:8443/")
        self.assertEqual(item["check"], "http")

    def test_corrupt_file_is_kept_aside_not_lost(self):
        os.makedirs(os.path.dirname(self.path))
        Path(self.path).write_text("{ this is not json", encoding="utf-8")
        s = Store(self.path)
        self.assertEqual(s.list_manual(), [])
        kept = [f for f in os.listdir(os.path.dirname(self.path)) if ".corrupt-" in f]
        self.assertEqual(len(kept), 1)
        s.add_manual("A", "http://a/")  # normal use works afterwards
        self.assertEqual(len(Store(self.path).list_manual()), 1)

    def test_failed_write_keeps_old_file_and_memory(self):
        s = Store(self.path)
        s.add_manual("A", "http://a/")
        before = Path(self.path).read_text(encoding="utf-8")
        with mock.patch.object(store_module.os, "replace", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                s.add_manual("B", "http://b/")
        self.assertEqual(Path(self.path).read_text(encoding="utf-8"), before)
        self.assertEqual([e["name"] for e in s.list_manual()], ["A"])  # memory rolled back
        leftovers = [f for f in os.listdir(os.path.dirname(self.path)) if f.endswith(".tmp")]
        self.assertEqual(leftovers, [])

    def test_file_is_valid_json_and_utf8(self):
        s = Store(self.path)
        s.add_manual("מצלמה", "http://cam.lan/")
        data = json.loads(Path(self.path).read_text(encoding="utf-8"))
        self.assertEqual(data["manual"][0]["name"], "מצלמה")
        self.assertEqual(data["version"], 1)

    def test_path_from_environment(self):
        with mock.patch.dict(os.environ, {"DASHBOARD_DATA_PATH": self.path}):
            self.assertEqual(store_module.resolve_store_path(), self.path)


if __name__ == "__main__":
    unittest.main()
