"""Write a sample edit page for the browser-like UI test (tests/ui/edit_ui.test.js)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent / "src"))

from render import render_page  # noqa: E402

ENTRIES = [
    {"key": "truenas:scrutiny", "name": "Scrutiny", "original_name": "Scrutiny", "state": "RUNNING",
     "source": "truenas", "server_name": "Home", "server": "home", "hidden": False, "uis": [{"name": "Web UI", "url": "http://nas:30054/", "port": None}]},
    {"key": "docker:nas:mcp", "name": "MCP", "original_name": "MCP", "state": "RUNNING",
     "source": "docker", "server_name": "Home", "server": "home", "hidden": True, "uis": [{"name": "Web UI", "url": "http://nas:8811/", "port": 8811}]},
    {"key": "manual:m1", "name": "Router", "original_name": "Router", "state": "UP", "source": "manual",
     "hidden": False, "note": "main", "check": "port", "uis": [{"name": "Web UI", "url": "http://r:80/", "port": None}]},
    {"key": "srv:dgx:docker:dgx:r", "name": "Alpha remote", "original_name": "Alpha remote", "state": "RUNNING",
     "source": "docker", "server_name": "DGX", "server": "dgx", "stale": True, "hidden": False,
     "uis": [{"name": "Web UI", "url": "http://dgx:5001/", "port": 5001}]},
]
SERVERS = [{"id": "dgx", "name": "DGX", "url": "http://192.168.1.101:8890"}]
SCAN = {"generated_at": "now", "servers": [{"id": "dgx", "name": "DGX", "ok": False, "stale": True, "error": "timed out"}]}
out = Path(sys.argv[1])
out.write_text(render_page(ENTRIES, SCAN, True, False, False, SERVERS), encoding="utf-8")
