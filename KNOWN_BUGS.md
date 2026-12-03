# Known bugs

## 1. Entries shown as "Web UI" that are not a usable web UI

- Reported: 2026-12-03
- Status: open, accepted for now
- Version: 2.2.0

**Problem:** DockAccess detects container connections and lists them as a Web UI even when they are not active or cannot be accessed. This is mainly relevant for internal containers, or containers that are part of an internal container group. Some entries marked as a Web UI are not really one: the port returns JSON or similar.

**Why:** there is no practical check of what the port actually serves. By design, any HTTP or HTTPS answer to a published port counts as a web UI, including error answers such as 401, 403 or 404. The content of the answer is not read.

**Workaround:** hide the entry in edit mode, or set the container label `dashboard.hide=true`.
