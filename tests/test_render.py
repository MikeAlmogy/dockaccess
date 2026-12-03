import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from render import render_page  # noqa: E402

ENTRIES = [
    {"key": "truenas:a", "name": "A <b>", "original_name": "A", "state": "RUNNING", "source": "truenas",
     "hidden": False, "uis": [{"name": "Web UI", "url": "http://nas:1/", "port": None}]},
    {"key": "docker:nas:h", "name": "H", "original_name": "H", "state": "RUNNING", "source": "docker",
     "hidden": True, "uis": [{"name": "Web UI", "url": "http://nas:2/", "port": 2}]},
    {"key": "manual:m1", "name": "Router", "original_name": "Router", "state": "UNREACHABLE",
     "source": "manual", "hidden": False, "note": "main", "check": "port",
     "uis": [{"name": "Web UI", "url": "http://r:80/", "port": None}]},
]


class RenderTests(unittest.TestCase):
    def page(self, can_edit=True, edit_locked=False):
        return render_page(ENTRIES, {"generated_at": "x"}, can_edit, edit_locked, False)

    def test_editor_gets_edit_controls_and_hidden_entries(self):
        html = self.page()
        for needle in ('id="edit-btn"', 'id="add-btn"', 'id="manual-dialog"', "dashboardEdit",
                       'data-key="docker:nas:h"', 'data-id="m1"', 'data-check="port"'):
            self.assertIn(needle, html)

    def test_viewer_gets_no_edit_code_and_no_hidden_entries(self):
        html = self.page(can_edit=False, edit_locked=True)
        for needle in ("edit-btn", "manual-dialog", "dashboardEdit", "docker:nas:h", "/api/edit"):
            self.assertNotIn(needle, html)
        self.assertIn("/login?role=edit", html)

    def test_user_text_never_lands_inside_the_script(self):
        html = self.page()
        script = "".join(re.findall(r"<script>(.*?)</script>", html, re.S))
        for text in ("A <b>", "Router", "nas:1", "main"):
            self.assertNotIn(text, script)
        self.assertIn("A &lt;b&gt;", html)

    def test_add_button_says_custom_and_dialog_is_dimmed(self):
        html = self.page()
        self.assertIn(">Add custom</button>", html)
        self.assertIn("Add custom entry", html)
        self.assertNotIn("Add web UI", html)
        self.assertIn("dialog::backdrop", html)
        self.assertIn("rgba(0, 0, 0, 0.65)", html)


if __name__ == "__main__":
    unittest.main()
