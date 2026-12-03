import asyncio
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from sources import RemoteError, clean_entries, collect_remote, token_env_name

SERVERS = [{"id": "a", "name": "Alpha", "url": "http://a:8890/"}, {"id": "b-1", "name": "Beta", "url": "http://b:8890"}]


def good(name="web"):
    return {"key": f"docker:x:{name}", "name": name, "state": "running", "source": "docker", "hidden": False,
            "uis": [{"name": "Web UI", "url": f"http://a:80/{name}", "port": 80}]}


class CleanTests(unittest.TestCase):
    def test_keeps_good_and_drops_bad(self):
        raw = [good(), "x", {"key": "k"}, {"name": "n"}, {**good("w2"), "uis": [{"url": "javascript:alert(1)"}, {"url": "http://h:1", "port": "1"}]}]
        out = clean_entries(raw)
        self.assertEqual([e["name"] for e in out], ["web", "w2"])
        self.assertEqual(out[0]["state"], "RUNNING")
        self.assertEqual(out[1]["uis"], [{"name": "Web UI", "url": "http://h:1", "port": None}])

    def test_unknown_fields_are_dropped_and_limits_hold(self):
        out = clean_entries([{**good(), "evil": "x", "name": "n" * 500}])
        self.assertNotIn("evil", out[0])
        self.assertEqual(len(out[0]["name"]), 120)
        self.assertEqual(len(clean_entries([good()] * 2000)), 1000)

    def test_not_a_list(self):
        with self.assertRaises(ValueError):
            clean_entries({"a": 1})


class CollectTests(unittest.IsolatedAsyncioTestCase):
    async def test_prefixes_keys_and_marks_server(self):
        async def fetch(url, token, timeout):
            return {"generated_at": "t", "entries": [good()]}
        entries, status = await collect_remote(SERVERS, fetch=fetch, environ={})
        self.assertEqual(entries[0]["key"], "srv:a:docker:x:web")
        self.assertEqual((entries[0]["server"], entries[0]["server_name"], entries[0]["stale"]), ("a", "Alpha", False))
        self.assertTrue(all(s["ok"] for s in status))
        self.assertEqual(len(entries), 2)

    async def test_url_and_token(self):
        seen = {}
        async def fetch(url, token, timeout):
            seen[url] = token
            return {"entries": []}
        await collect_remote(SERVERS, fetch=fetch, environ={"AGENT_TOKEN_B_1": " sek "}, refresh=True)
        self.assertEqual(seen, {"http://a:8890/api/entries?refresh=1": "", "http://b:8890/api/entries?refresh=1": "sek"})
        seen.clear()
        await collect_remote(SERVERS[:1], fetch=fetch, environ={}, refresh=False)
        self.assertEqual(list(seen), ["http://a:8890/api/entries"])

    def test_token_env_name(self):
        self.assertEqual(token_env_name("office-nas"), "AGENT_TOKEN_OFFICE_NAS")

    async def test_failure_keeps_old_entries_stale(self):
        old = {"a": [{"key": "srv:a:docker:x:web", "name": "web", "server": "a", "server_name": "Alpha", "stale": False, "uis": []}]}
        async def fetch(url, token, timeout):
            if "a:8890" in url:
                raise RemoteError("access refused (check the agent token)")
            raise asyncio.TimeoutError()
        entries, status = await collect_remote(SERVERS, previous=old, fetch=fetch, environ={})
        self.assertEqual(len(entries), 1)
        self.assertTrue(entries[0]["stale"])
        self.assertEqual([s["ok"] for s in status], [False, False])
        self.assertEqual(status[0]["error"], "access refused (check the agent token)")
        self.assertTrue(status[0]["stale"])
        self.assertEqual((status[1]["error"], status[1]["stale"]), ("timed out", False))

    async def test_one_bad_server_does_not_hide_the_others(self):
        async def fetch(url, token, timeout):
            if "a:8890" in url:
                return {"entries": "nope"}
            return {"entries": [good()]}
        entries, status = await collect_remote(SERVERS, fetch=fetch, environ={})
        self.assertEqual([e["server"] for e in entries], ["b-1"])
        self.assertEqual(status[0]["error"], "unreadable answer")

    async def test_non_dict_answer(self):
        async def fetch(url, token, timeout):
            return []
        _, status = await collect_remote(SERVERS[:1], fetch=fetch, environ={})
        self.assertFalse(status[0]["ok"])


if __name__ == "__main__":
    unittest.main()