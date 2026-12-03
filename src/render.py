"""Draw the dashboard page, including the edit-mode script for people who may edit."""
import html
from urllib.parse import urlparse

from sources import token_env_name

SOURCE_LABELS = {"truenas": "TrueNAS app", "docker": "Docker", "manual": "Manual"}
GOOD_STATES = {"RUNNING", "UP"}
BAD_STATES = {"STOPPED", "ERROR", "FAILED", "UNREACHABLE", "EXITED", "DEAD"}

STYLE = """
:root { color-scheme: light dark; }
body { margin: 0; font-family: system-ui, -apple-system, Segoe UI, Roboto, Arial, sans-serif; background: #f4f6f8; color: #1f2937; }
.container { max-width: 1200px; margin: 0 auto; padding: 24px; }
.header { display: flex; flex-wrap: wrap; gap: 16px; align-items: center; justify-content: space-between; margin-bottom: 24px; }
.title { font-size: 1.75rem; font-weight: 700; margin: 0; }
.subtitle { color: #6b7280; margin: 4px 0 0; font-size: 0.95rem; }
.toolbar { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }
.btn { border: 0; border-radius: 8px; background: #2563eb; color: white; padding: 10px 16px; font-size: 1rem; cursor: pointer; text-decoration: none; display: inline-block; }
.btn:hover { background: #1d4ed8; }
.btn.secondary { background: #6b7280; }
.btn.secondary:hover { background: #4b5563; }
.btn:disabled { opacity: 0.6; cursor: wait; }
.grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(280px, 1fr)); gap: 16px; }
.card { background: white; border-radius: 12px; padding: 16px; box-shadow: 0 1px 3px rgba(0, 0, 0, 0.12); }
.card-header { display: flex; align-items: flex-start; justify-content: space-between; gap: 12px; margin-bottom: 12px; }
.card h2 { margin: 0; font-size: 1.15rem; line-height: 1.3; overflow-wrap: anywhere; }
.badge { display: inline-block; padding: 4px 10px; border-radius: 999px; font-size: 0.75rem; font-weight: 700; text-transform: uppercase; white-space: nowrap; }
.status-running { background: #dcfce7; color: #166534; }
.status-stopped { background: #fee2e2; color: #991b1b; }
.status-other { background: #fef9c3; color: #854d0e; }
.portal-links { display: flex; flex-wrap: wrap; gap: 8px; margin-bottom: 12px; }
.portal-link { display: inline-block; padding: 8px 12px; border-radius: 8px; background: #eef2ff; color: #3730a3; text-decoration: none; font-size: 0.9rem; }
.portal-link:hover { background: #e0e7ff; }
.note { margin: 0 0 8px; font-size: 0.9rem; overflow-wrap: anywhere; }
.meta { margin: 0; color: #6b7280; font-size: 0.85rem; }
.empty-state { background: white; border-radius: 12px; padding: 24px; text-align: center; color: #6b7280; box-shadow: 0 1px 3px rgba(0, 0, 0, 0.12); }
.warning { background: #fef9c3; color: #854d0e; border-radius: 8px; padding: 10px 14px; margin-bottom: 16px; font-size: 0.9rem; overflow-wrap: anywhere; }
.footer { margin-top: 24px; color: #6b7280; font-size: 0.85rem; }
.is-hidden { display: none; }
form.inline { display: inline; margin: 0; }
[hidden] { display: none !important; }
.btn.small { padding: 6px 10px; font-size: 0.85rem; }
.edit-tools { display: none; flex-wrap: wrap; gap: 6px; margin-top: 12px; }
body.edit .edit-tools { display: flex; }
body.edit .is-hidden { display: block; opacity: 0.5; }
dialog { border: 2px solid #2563eb; border-radius: 12px; padding: 20px; width: min(420px, 92vw); box-shadow: 0 0 0 4px rgba(37, 99, 235, 0.25), 0 12px 40px rgba(0, 0, 0, 0.5); }
dialog::backdrop { background: rgba(0, 0, 0, 0.65); backdrop-filter: blur(2px); }
dialog label { display: block; margin-top: 12px; font-size: 0.9rem; }
dialog input, dialog select { width: 100%; box-sizing: border-box; margin-top: 4px; padding: 8px; font-size: 1rem; }
dialog .actions { display: flex; gap: 8px; margin-top: 16px; justify-content: flex-end; }
#form-error { color: #b91c1c; margin-top: 12px; font-size: 0.9rem; min-height: 1em; }
.group-title { grid-column: 1 / -1; margin: 8px 0 0; font-size: 1.05rem; color: #6b7280; }
.card.stale { opacity: 0.65; }
.group-select { border: 0; border-radius: 8px; background: #6b7280; color: white; padding: 10px 12px; font-size: 1rem; cursor: pointer; }
.srv-row { border-bottom: 1px solid #e5e7eb; padding: 10px 0; font-size: 0.9rem; overflow-wrap: anywhere; }
.srv-tools { display: flex; gap: 6px; margin-top: 8px; }
.err { color: #b91c1c; margin-top: 12px; font-size: 0.9rem; min-height: 1em; }
dialog#servers-dialog { width: min(560px, 94vw); }
@media (prefers-color-scheme: dark) { body { background: #111827; color: #f9fafb; } .card, .empty-state { background: #1f2937; } .portal-link { background: #312e81; color: #e0e7ff; } .portal-link:hover { background: #3730a3; } .warning { background: #422006; color: #fde68a; } }
"""

REFRESH_SCRIPT = """
document.getElementById('refresh-btn').addEventListener('click', async function () {
  var btn = this;
  btn.disabled = true;
  btn.textContent = 'Refreshing...';
  try {
    var r = await fetch('/refresh', {method: 'POST'});
    if (!r.ok) {
      var d = await r.json().catch(function () { return {}; });
      alert(d.message || ('Refresh failed (' + r.status + ')'));
    }
  } catch (e) {
    alert('Refresh failed: no answer from the server');
  }
  location.reload();
});
"""

GROUP_SCRIPT = """
(function () {
  var grid = document.getElementById('grid');
  var sel = document.getElementById('group-by');
  if (!grid || !sel) { return; }
  var cards = Array.prototype.slice.call(grid.querySelectorAll('.card'));
  cards.forEach(function (c, i) { c.dataset.idx = String(i); });
  function apply(mode) {
    grid.querySelectorAll('.group-title').forEach(function (h) { h.remove(); });
    if (mode === 'name') {
      cards.slice().sort(function (a, b) {
        return a.dataset.name.toLowerCase().localeCompare(b.dataset.name.toLowerCase()) || (a.dataset.idx - b.dataset.idx);
      }).forEach(function (c) { grid.appendChild(c); });
      return;
    }
    var groups = new Map();
    cards.forEach(function (c) {
      var g = c.dataset.server || '\u0000custom';
      if (!groups.has(g)) { groups.set(g, []); }
      groups.get(g).push(c);
    });
    groups.forEach(function (list) {
      if (groups.size > 1) {
        var h = document.createElement('h3');
        h.className = 'group-title';
        h.textContent = list[0].dataset.serverName || 'Custom';
        if (list.every(function (c) { return c.dataset.hidden === 'true'; })) { h.classList.add('is-hidden'); }
        grid.appendChild(h);
      }
      list.forEach(function (c) { grid.appendChild(c); });
    });
  }
  var saved = 'server';
  try { saved = localStorage.getItem('dockaccessGroup') || 'server'; } catch (e) {}
  sel.value = saved === 'name' ? 'name' : 'server';
  apply(sel.value);
  sel.addEventListener('change', function () {
    try { localStorage.setItem('dockaccessGroup', sel.value); } catch (e) {}
    apply(sel.value);
  });
})();
"""

EDIT_DIALOG = (
    '<dialog id="manual-dialog"><form id="manual-form">'
    '<h2 id="dialog-title" style="margin:0 0 4px">Add custom entry</h2>'
    '<label>Name<input id="f-name" maxlength="60" required></label>'
    '<label>Address (http or https)<input id="f-url" type="url" maxlength="500" required placeholder="http://192.168.68.50:8080/"></label>'
    '<label>Note (optional)<input id="f-note" maxlength="200"></label>'
    '<label>Check that it answers by<select id="f-check">'
    '<option value="http">HTTP answer</option><option value="port">Open port only</option></select></label>'
    '<div id="form-error" role="alert"></div>'
    '<div class="actions"><button type="button" id="f-cancel" class="btn secondary">Cancel</button>'
    '<button type="submit" class="btn">Save</button></div>'
    "</form></dialog>"
)

EDIT_SCRIPT = """
(function () {
  var editBtn = document.getElementById('edit-btn');
  var addBtn = document.getElementById('add-btn');
  var dlg = document.getElementById('manual-dialog');
  var form = document.getElementById('manual-form');
  var errBox = document.getElementById('form-error');
  var editingId = '';

  async function api(method, path, body) {
    var r = await fetch(path, {
      method: method,
      headers: {'Content-Type': 'application/json'},
      body: body ? JSON.stringify(body) : undefined
    });
    var d = await r.json().catch(function () { return {}; });
    if (!r.ok) { throw new Error(d.message || ('Error ' + r.status)); }
    return d;
  }
  function done() { location.reload(); }
  function fail(e) { alert(e.message); }
  function button(text, fn) {
    var b = document.createElement('button');
    b.type = 'button';
    b.className = 'btn small secondary';
    b.textContent = text;
    b.addEventListener('click', fn);
    return b;
  }

  function openDialog(data) {
    editingId = data ? data.id : '';
    document.getElementById('dialog-title').textContent = data ? 'Edit custom entry' : 'Add custom entry';
    document.getElementById('f-name').value = data ? data.name : '';
    document.getElementById('f-url').value = data ? data.url : '';
    document.getElementById('f-note').value = data ? data.note : '';
    document.getElementById('f-check').value = data ? data.check : 'http';
    errBox.textContent = '';
    dlg.showModal();
  }

  form.addEventListener('submit', function (ev) {
    ev.preventDefault();
    var body = {
      name: document.getElementById('f-name').value.trim(),
      url: document.getElementById('f-url').value.trim(),
      note: document.getElementById('f-note').value.trim(),
      check: document.getElementById('f-check').value
    };
    var path = editingId ? '/api/edit/manual/' + encodeURIComponent(editingId) : '/api/edit/manual';
    api('POST', path, body).then(function () { dlg.close(); done(); },
                                 function (e) { errBox.textContent = e.message; });
  });
  document.getElementById('f-cancel').addEventListener('click', function () { dlg.close(); });
  addBtn.addEventListener('click', function () { openDialog(null); });

  function decorate(card) {
    if (card.querySelector('.edit-tools')) { return; }
    var tools = document.createElement('div');
    tools.className = 'edit-tools';
    var key = card.dataset.key;
    var hidden = card.dataset.hidden === 'true';
    tools.appendChild(button(hidden ? 'Show' : 'Hide', function () {
      api('POST', '/api/edit/entry', {key: key, hidden: !hidden}).then(done, fail);
    }));
    if (card.dataset.source === 'manual') {
      tools.appendChild(button('Edit', function () { openDialog(card.dataset); }));
      tools.appendChild(button('Delete', function () {
        if (!confirm('Delete "' + card.dataset.name + '"?')) { return; }
        api('DELETE', '/api/edit/manual/' + encodeURIComponent(card.dataset.id)).then(done, fail);
      }));
    } else {
      tools.appendChild(button('Rename', function () {
        var n = prompt('New name (leave empty to restore "' + card.dataset.originalName + '"):', card.dataset.name);
        if (n === null) { return; }
        api('POST', '/api/edit/entry', {key: key, name: n.trim() || null}).then(done, fail);
      }));
    }
    card.appendChild(tools);
  }

  var srvBtn = document.getElementById('servers-btn');
  var sdlg = document.getElementById('servers-dialog');
  var sform = document.getElementById('server-form');
  var serr = document.getElementById('server-error');
  var srvEditing = '';
  function srvReset() {
    srvEditing = '';
    document.getElementById('server-form-title').textContent = 'Add a server';
    document.getElementById('s-name').value = '';
    document.getElementById('s-url').value = '';
    serr.textContent = '';
  }
  srvBtn.addEventListener('click', function () { srvReset(); sdlg.showModal(); });
  document.getElementById('s-close').addEventListener('click', function () { sdlg.close(); });
  sdlg.querySelectorAll('.srv-row').forEach(function (row) {
    var tools = document.createElement('div');
    tools.className = 'srv-tools';
    tools.appendChild(button('Edit', function () {
      srvEditing = row.dataset.id;
      document.getElementById('server-form-title').textContent = 'Edit server';
      document.getElementById('s-name').value = row.dataset.name;
      document.getElementById('s-url').value = row.dataset.url;
      serr.textContent = '';
    }));
    tools.appendChild(button('Delete', function () {
      if (!confirm('Remove the server "' + row.dataset.name + '" from this page?')) { return; }
      api('DELETE', '/api/edit/server/' + encodeURIComponent(row.dataset.id)).then(done, fail);
    }));
    row.appendChild(tools);
  });
  sform.addEventListener('submit', function (ev) {
    ev.preventDefault();
    var body = {name: document.getElementById('s-name').value.trim(), url: document.getElementById('s-url').value.trim()};
    var path = srvEditing ? '/api/edit/server/' + encodeURIComponent(srvEditing) : '/api/edit/server';
    api('POST', path, body).then(function () { sdlg.close(); done(); },
                                 function (e) { serr.textContent = e.message; });
  });

  function setEdit(on) {
    document.body.classList.toggle('edit', on);
    editBtn.textContent = on ? 'Done' : 'Edit';
    addBtn.hidden = !on;
    srvBtn.hidden = !on;
    document.querySelectorAll('#grid .card').forEach(function (card) {
      if (on) { decorate(card); }
      else { var t = card.querySelector('.edit-tools'); if (t) { t.remove(); } }
    });
    try { sessionStorage.setItem('dashboardEdit', on ? '1' : ''); } catch (e) {}
  }
  editBtn.addEventListener('click', function () { setEdit(!document.body.classList.contains('edit')); });
  var remembered = false;
  try { remembered = sessionStorage.getItem('dashboardEdit') === '1'; } catch (e) {}
  setEdit(remembered);
})();
"""


def safe_href(url) -> str | None:
    """Only http/https links with a host become buttons (blocks javascript: and similar)."""
    try:
        parsed = urlparse(str(url).strip())
    except ValueError:
        return None
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return None
    return str(url).strip()


def _badge(state: str) -> str:
    state = str(state or "UNKNOWN").upper()
    if state in GOOD_STATES:
        css = "status-running"
    elif state in BAD_STATES:
        css = "status-stopped"
    else:
        css = "status-other"
    return f'<span class="badge {css}">{html.escape(state)}</span>'


def _attr(name: str, value) -> str:
    return f' data-{name}="{html.escape(str(value), quote=True)}"'


def _meta(entry: dict, source: str) -> str:
    parts = [SOURCE_LABELS.get(source, source)]
    if entry.get("server_name"):
        parts.append(entry["server_name"])
    if entry.get("stale"):
        parts.append("old data, server not answering")
    return " · ".join(parts)


def _servers_dialog(servers: list[dict], statuses: list[dict]) -> str:
    by_id = {s.get("id"): s for s in statuses or []}
    rows = []
    for server in servers:
        status = by_id.get(server["id"])
        error = ""
        if status is None:
            label, css = "NOT READ YET", "status-other"
        elif status.get("ok"):
            label, css = "OK", "status-running"
        else:
            label = "NOT ANSWERING" + (" (OLD DATA)" if status.get("stale") else "")
            css = "status-stopped"
            error = f' <span class="meta">{html.escape(str(status.get("error", "")))}</span>'
        rows.append(
            '<div class="srv-row"' + _attr("id", server["id"]) + _attr("name", server["name"])
            + _attr("url", server["url"]) + ">"
            f"<strong>{html.escape(server['name'])}</strong> "
            f'<span class="badge {css}">{html.escape(label)}</span>{error}'
            f'<div class="meta">{html.escape(server["url"])} · token variable: '
            f"{html.escape(token_env_name(server['id']))}</div></div>"
        )
    listing = "".join(rows) or '<p class="meta">No other servers yet.</p>'
    return (
        '<dialog id="servers-dialog"><h2 style="margin:0 0 4px">Servers</h2>'
        '<p class="meta">Other computers running DockAccess in agent mode. The connection is plain '
        "HTTP, so use it on a trusted network only. A token variable added to .env needs a save and a restart of the stack in Dockge.</p>"
        f'<div id="servers-list">{listing}</div>'
        '<form id="server-form"><h3 id="server-form-title" style="margin:16px 0 0">Add a server</h3>'
        '<label>Name<input id="s-name" maxlength="60" required></label>'
        '<label>Agent address<input id="s-url" type="url" maxlength="500" required '
        'placeholder="http://192.168.68.101:8890"></label>'
        '<div id="server-error" class="err" role="alert"></div>'
        '<div class="actions"><button type="button" id="s-close" class="btn secondary">Close</button>'
        '<button type="submit" class="btn">Save</button></div></form></dialog>'
    )


def _card(entry: dict) -> str:
    links = []
    first_url = ""
    for ui in entry.get("uis") or []:
        href = safe_href(ui.get("url"))
        if href is None:
            continue
        first_url = first_url or href
        links.append(
            '<a class="portal-link" href="' + html.escape(href, quote=True)
            + '" target="_blank" rel="noopener noreferrer">'
            + html.escape(str(ui.get("name") or "Web UI")) + "</a>"
        )
    source = entry.get("source", "")
    attrs = (
        _attr("key", entry["key"])
        + _attr("source", source)
        + _attr("name", entry["name"])
        + _attr("original-name", entry.get("original_name", entry["name"]))
        + _attr("hidden", "true" if entry.get("hidden") else "false")
        + _attr("server-name", entry.get("server_name", ""))
        + _attr("server", entry.get("server", ""))
    )
    if source == "manual":
        attrs += (
            _attr("id", entry["key"].split(":", 1)[1])
            + _attr("url", first_url)
            + _attr("note", entry.get("note", ""))
            + _attr("check", entry.get("check", "http"))
        )
    css = "card is-hidden" if entry.get("hidden") else "card"
    if entry.get("stale"):
        css += " stale"
    note = f'<p class="note">{html.escape(entry["note"])}</p>' if entry.get("note") else ""
    return (
        f'<article class="{css}"{attrs}>'
        '<div class="card-header"><h2>' + html.escape(entry["name"]) + "</h2>"
        + _badge(entry.get("state")) + "</div>"
        '<div class="portal-links">' + "".join(links) + "</div>"
        + note
        + '<p class="meta">' + html.escape(_meta(entry, source)) + "</p>"
        "</article>"
    )


def render_page(
    entries: list[dict],
    scan: dict | None,
    can_edit: bool,
    edit_locked: bool,
    show_logout: bool,
    servers: list[dict] | None = None,
) -> str:
    """can_edit: this visitor may edit (gets hidden entries in the page, hidden by CSS).
    edit_locked: an edit password exists and the visitor has not entered it yet."""
    scan = scan or {}
    info = scan.get("system_info") or {}
    subtitle = " | ".join(part for part in (info.get("hostname"), info.get("version")) if part)

    visible = [
        e for e in entries
        if any(safe_href(ui.get("url")) for ui in e.get("uis") or [])
        and (can_edit or not e.get("hidden"))
    ]
    if visible:
        body = "".join(_card(e) for e in visible)
    elif scan:
        body = '<p class="empty-state">No web UIs were found.</p>'
    else:
        body = '<p class="empty-state">No scan yet. Press Refresh.</p>'

    warnings = "".join(
        f'<div class="warning">{html.escape(str(w))}</div>' for w in scan.get("warnings") or []
    )

    toolbar = '<button type="button" id="refresh-btn" class="btn">Refresh</button>'
    if visible:
        toolbar += (
            '<select id="group-by" class="group-select" aria-label="Order of the cards">'
            '<option value="server">Group by server</option><option value="name">A-Z</option></select>'
        )
    if can_edit:
        toolbar += (
            '<button type="button" id="edit-btn" class="btn secondary">Edit</button>'
            '<button type="button" id="add-btn" class="btn" hidden>Add custom</button>'
            '<button type="button" id="servers-btn" class="btn" hidden>Servers</button>'
        )
    elif edit_locked:
        toolbar += '<a class="btn secondary" href="/login?role=edit&amp;next=/">Edit</a>'
    if show_logout:
        toolbar += (
            '<form class="inline" method="post" action="/logout">'
            '<button type="submit" class="btn secondary">Sign out</button></form>'
        )

    generated = scan.get("generated_at") or "never"
    return (
        "<!doctype html>"
        '<html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        "<title>DockAccess</title><style>" + STYLE + "</style></head>"
        '<body><div class="container">'
        '<div class="header"><div><h1 class="title">DockAccess</h1>'
        f'<p class="subtitle">{html.escape(subtitle)}</p></div>'
        f'<div class="toolbar">{toolbar}</div></div>'
        + warnings
        + f'<main class="grid" id="grid">{body}</main>'
        f'<footer class="footer">Last scan: {html.escape(str(generated))}</footer>'
        "</div>"
        + (EDIT_DIALOG + _servers_dialog(servers or [], scan.get("servers") or [] ) if can_edit else "")
        + "<script>" + REFRESH_SCRIPT + GROUP_SCRIPT + (EDIT_SCRIPT if can_edit else "") + "</script></body></html>"
    )
