import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from entries import (  # noqa: E402
    belongs_to_truenas_app,
    collect_docker_entries,
    merge_entries,
    truenas_entries,
)

APPS = [
    {"name": "scrutiny", "id": "scrutiny", "state": "running",
     "portals": [{"name": "Web UI", "url": "http://nas:31054/"},
                 {"name": "InfluxDB", "url": "http://nas:31055/"}]},
    {"name": "n8n", "id": "n8n", "state": "RUNNING",
     "portals": [{"name": "Web UI", "url": "http://nas:40000/"}]},
    {"name": "tailscale", "id": "tailscale", "state": "RUNNING", "portals": []},
]


def c(name, project="", ports=(), labels=None, state="running"):
    return {
        "name": name, "project": project, "state": state, "labels": labels or {},
        "ports": [{"public": p, "private": p} for p in ports],
    }


CONTAINERS = [
    c("ix-scrutiny-scrutiny-1", "ix-scrutiny", [31054, 31055]),
    c("ix-n8n-n8n-1", "ix-n8n", [40000]),
    c("ix-n8n-postgres-1", "ix-n8n", [5432]),
    c("ix-oldapp-x-1", "ix-oldapp", [9000]),
    c("dozzle", "dozzle", [8080]),
    c("dockge", "dockge", [5001]),
    c("turnstone-postgres-1", "turnstone", [5432]),
    c("phraserai", "phraserai", [8788]),
    c("helper", "", []),
    c("secret-ui", "x", [7000], {"dashboard.hide": "true"}),
]

WEB_PORTS = {8080, 5001, 8788, 9000, 7000}


async def fake_fetch(url):
    port = int(url.split(":")[2].split("/")[0])
    return 200 if url.startswith("http://") and port in WEB_PORTS else None


class EntriesTests(unittest.IsolatedAsyncioTestCase):
    def test_truenas_entries_keep_api_names_and_uppercase_state(self):
        entries = truenas_entries(APPS)
        self.assertEqual([e["key"] for e in entries],
                         ["truenas:scrutiny", "truenas:n8n", "truenas:tailscale"])
        self.assertEqual(entries[0]["state"], "RUNNING")
        self.assertEqual([u["name"] for u in entries[0]["uis"]], ["Web UI", "InfluxDB"])
        self.assertEqual(entries[2]["uis"], [])

    def test_ix_project_of_a_known_app_belongs_to_truenas(self):
        ids = {"scrutiny", "n8n"}
        self.assertTrue(belongs_to_truenas_app(c("a", "ix-n8n"), ids))
        self.assertFalse(belongs_to_truenas_app(c("a", "ix-oldapp"), ids))
        self.assertFalse(belongs_to_truenas_app(c("a", "n8n"), ids))
        self.assertFalse(belongs_to_truenas_app(c("a", ""), ids))

    async def test_docker_entries_have_no_truenas_duplicates_and_no_non_web(self):
        entries = await collect_docker_entries(CONTAINERS, APPS, "nas", fetch=fake_fetch)
        keys = [e["key"] for e in entries]
        self.assertEqual(
            keys,
            ["docker:nas:dockge", "docker:nas:dozzle", "docker:nas:ix-oldapp-x-1",
             "docker:nas:phraserai", "docker:nas:secret-ui"],
        )  # sorted by name; scrutiny/n8n/postgres/helper/turnstone-postgres are gone

    async def test_hidden_label_keeps_the_entry_marked_hidden(self):
        entries = await collect_docker_entries(CONTAINERS, APPS, "nas", fetch=fake_fetch)
        hidden = {e["key"]: e["hidden"] for e in entries}
        self.assertTrue(hidden["docker:nas:secret-ui"])
        self.assertFalse(hidden["docker:nas:dozzle"])

    async def test_urls_use_the_given_host_and_state_is_uppercase(self):
        entries = await collect_docker_entries(CONTAINERS, APPS, "nas", fetch=fake_fetch)
        dozzle = next(e for e in entries if e["name"] == "dozzle")
        self.assertEqual(dozzle["uis"][0]["url"], "http://nas:8080/")
        self.assertEqual(dozzle["state"], "RUNNING")

    async def test_merge_order_and_unique_keys(self):
        docker = await collect_docker_entries(CONTAINERS, APPS, "nas", fetch=fake_fetch)
        merged = merge_entries(truenas_entries(APPS), docker)
        self.assertEqual([e["source"] for e in merged[:3]], ["truenas"] * 3)
        keys = [e["key"] for e in merged]
        self.assertEqual(len(keys), len(set(keys)))

    def test_merge_drops_a_duplicate_key(self):
        e = {"key": "docker:nas:a", "name": "a", "state": "RUNNING",
             "source": "docker", "hidden": False, "uis": []}
        self.assertEqual(len(merge_entries([], [e, dict(e)])), 1)

    async def test_same_name_on_two_hosts_gets_different_keys(self):
        one = await collect_docker_entries([c("dozzle", "d", [8080])], [], "nas", "nas", fake_fetch)
        two = await collect_docker_entries([c("dozzle", "d", [8080])], [], "nuc", "nuc", fake_fetch)
        self.assertNotEqual(one[0]["key"], two[0]["key"])


if __name__ == "__main__":
    unittest.main()
