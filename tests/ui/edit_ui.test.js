// Browser-like test of the edit mode (jsdom). Run: see PLAN.md "UI test".
const { JSDOM, VirtualConsole } = require('jsdom');
const fs = require('fs');
const assert = require('assert');

const html = fs.readFileSync(process.argv[2], 'utf8');
const tick = () => new Promise((r) => setTimeout(r, 15));

function open(opts = {}) {
  const calls = [];
  const vc = new VirtualConsole();
  const dom = new JSDOM(html, {
    runScripts: 'dangerously',
    url: 'http://nas:8080/',
    virtualConsole: vc,
    beforeParse(w) {
      w.fetch = async (path, o) => {
        calls.push({ path, method: o.method, body: o.body ? JSON.parse(o.body) : null });
        if (opts.fail) return { ok: false, status: 400, json: async () => ({ message: 'name must be 1 to 60 characters' }) };
        return { ok: true, status: 200, json: async () => ({ status: 'ok' }) };
      };
      w.alert = (m) => calls.push({ alert: m });
      w.confirm = () => true;
      w.prompt = () => (opts.prompt === undefined ? ' New name ' : opts.prompt);
      w.HTMLDialogElement.prototype.showModal = function () { this.open = true; };
      w.HTMLDialogElement.prototype.close = function () { this.open = false; };
    },
  });
  const d = dom.window.document;
  const card = (key) => d.querySelector(`.card[data-key="${key}"]`);
  const tool = (key, text) => [...card(key).querySelectorAll('.edit-tools button')].find((b) => b.textContent === text);
  const toolTexts = (key) => [...card(key).querySelectorAll('.edit-tools button')].map((b) => b.textContent);
  return { dom, d, calls, card, tool, toolTexts };
}

async function run(name, fn) {
  try { await fn(); console.log('ok   ' + name); }
  catch (e) { console.log('FAIL ' + name + ': ' + e.message); process.exitCode = 1; }
}

(async () => {
  await run('starts in read mode', async () => {
    const { d } = open();
    assert(!d.body.classList.contains('edit'));
    assert(d.getElementById('add-btn').hidden);
    assert.strictEqual(d.querySelectorAll('.edit-tools').length, 0);
  });

  await run('edit button shows tools; manual has Edit/Delete, others Rename', async () => {
    const { d, toolTexts } = open();
    d.getElementById('edit-btn').click();
    assert(d.body.classList.contains('edit'));
    assert(!d.getElementById('add-btn').hidden);
    assert.deepStrictEqual(toolTexts('truenas:scrutiny'), ['Hide', 'Rename']);
    assert.deepStrictEqual(toolTexts('docker:nas:mcp'), ['Show', 'Rename']);
    assert.deepStrictEqual(toolTexts('manual:m1'), ['Hide', 'Edit', 'Delete']);
    d.getElementById('edit-btn').click();
    assert.strictEqual(d.querySelectorAll('.edit-tools').length, 0);
    assert(d.getElementById('add-btn').hidden);
  });

  await run('hide and show send the right request', async () => {
    const { d, calls, tool } = open();
    d.getElementById('edit-btn').click();
    tool('truenas:scrutiny', 'Hide').click();
    tool('docker:nas:mcp', 'Show').click();
    await tick();
    assert.deepStrictEqual(calls[0], { path: '/api/edit/entry', method: 'POST', body: { key: 'truenas:scrutiny', hidden: true } });
    assert.deepStrictEqual(calls[1].body, { key: 'docker:nas:mcp', hidden: false });
  });

  await run('rename trims; empty restores the original', async () => {
    let t = open();
    t.d.getElementById('edit-btn').click();
    t.tool('truenas:scrutiny', 'Rename').click();
    await tick();
    assert.deepStrictEqual(t.calls[0].body, { key: 'truenas:scrutiny', name: 'New name' });
    t = open({ prompt: '' });
    t.d.getElementById('edit-btn').click();
    t.tool('truenas:scrutiny', 'Rename').click();
    await tick();
    assert.deepStrictEqual(t.calls[0].body, { key: 'truenas:scrutiny', name: null });
    t = open({ prompt: null });  // cancel
    t.d.getElementById('edit-btn').click();
    t.tool('truenas:scrutiny', 'Rename').click();
    await tick();
    assert.strictEqual(t.calls.length, 0);
  });

  await run('delete manual entry', async () => {
    const { d, calls, tool } = open();
    d.getElementById('edit-btn').click();
    tool('manual:m1', 'Delete').click();
    await tick();
    assert.deepStrictEqual(calls[0], { path: '/api/edit/manual/m1', method: 'DELETE', body: null });
  });

  await run('add dialog sends a new manual entry', async () => {
    const { d, calls } = open();
    d.getElementById('edit-btn').click();
    d.getElementById('add-btn').click();
    assert(d.getElementById('manual-dialog').open);
    assert.strictEqual(d.getElementById('f-name').value, '');
    d.getElementById('f-name').value = ' NAS UI ';
    d.getElementById('f-url').value = 'http://192.168.1.10:8080/';
    d.getElementById('f-note').value = 'test';
    d.getElementById('f-check').value = 'port';
    d.getElementById('manual-form').dispatchEvent(new d.defaultView.Event('submit', { cancelable: true }));
    await tick();
    assert.deepStrictEqual(calls[0], { path: '/api/edit/manual', method: 'POST',
      body: { name: 'NAS UI', url: 'http://192.168.1.10:8080/', note: 'test', check: 'port' } });
    assert(!d.getElementById('manual-dialog').open);
  });

  await run('edit dialog is prefilled and updates the entry', async () => {
    const { d, calls, tool } = open();
    d.getElementById('edit-btn').click();
    tool('manual:m1', 'Edit').click();
    assert.strictEqual(d.getElementById('f-name').value, 'Router');
    assert.strictEqual(d.getElementById('f-url').value, 'http://r:80/');
    assert.strictEqual(d.getElementById('f-note').value, 'main');
    assert.strictEqual(d.getElementById('f-check').value, 'port');
    d.getElementById('manual-form').dispatchEvent(new d.defaultView.Event('submit', { cancelable: true }));
    await tick();
    assert.strictEqual(calls[0].path, '/api/edit/manual/m1');
  });

  await run('server errors are shown in the dialog and as alerts', async () => {
    const { d, calls, tool } = open({ fail: true });
    d.getElementById('edit-btn').click();
    d.getElementById('add-btn').click();
    d.getElementById('manual-form').dispatchEvent(new d.defaultView.Event('submit', { cancelable: true }));
    await tick();
    assert(d.getElementById('manual-dialog').open);
    assert.strictEqual(d.getElementById('form-error').textContent, 'name must be 1 to 60 characters');
    tool('truenas:scrutiny', 'Hide').click();
    await tick();
    assert(calls.some((c) => c.alert === 'name must be 1 to 60 characters'));
  });

  await run('cards are grouped by server and headings follow; A-Z removes them', async () => {
    const { d } = open();
    const names = () => [...d.querySelectorAll('#grid > *')].map((e) => e.classList.contains('group-title') ? '#' + e.textContent : e.dataset.name);
    assert.deepStrictEqual(names(), ['#Home', 'Scrutiny', 'MCP', '#Custom', 'Router', '#DGX', 'Alpha remote']);
    const sel = d.getElementById('group-by');
    sel.value = 'name';
    sel.dispatchEvent(new d.defaultView.Event('change'));
    assert.deepStrictEqual(names(), ['Alpha remote', 'MCP', 'Router', 'Scrutiny']);
    assert.strictEqual(d.defaultView.localStorage.getItem('dockaccessGroup'), 'name');
  });

  await run('server name and old-data marker are on the card', async () => {
    const { card } = open();
    const c = card('srv:dgx:docker:dgx:r');
    assert(c.classList.contains('stale'));
    assert(c.querySelector('.meta').textContent.includes('DGX'));
    assert(c.querySelector('.meta').textContent.includes('old data'));
    assert(!card('truenas:scrutiny').classList.contains('stale'));
  });

  await run('servers dialog: list, status, add, edit, delete', async () => {
    const t = open();
    const { d, calls } = t;
    assert(d.getElementById('servers-btn').hidden);
    d.getElementById('edit-btn').click();
    assert(!d.getElementById('servers-btn').hidden);
    d.getElementById('servers-btn').click();
    const dlg = d.getElementById('servers-dialog');
    assert(dlg.open);
    const row = dlg.querySelector('.srv-row');
    assert(row.textContent.includes('NOT ANSWERING (OLD DATA)'));
    assert(row.textContent.includes('timed out'));
    assert(row.textContent.includes('AGENT_TOKEN_DGX'));
    d.getElementById('s-name').value = ' Office ';
    d.getElementById('s-url').value = 'http://10.0.0.5:8890';
    d.getElementById('server-form').dispatchEvent(new d.defaultView.Event('submit', { cancelable: true }));
    await tick();
    assert.deepStrictEqual(calls[0], { path: '/api/edit/server', method: 'POST', body: { name: 'Office', url: 'http://10.0.0.5:8890' } });
    [...row.querySelectorAll('.srv-tools button')].find((b) => b.textContent === 'Edit').click();
    assert.strictEqual(d.getElementById('s-name').value, 'DGX');
    d.getElementById('server-form').dispatchEvent(new d.defaultView.Event('submit', { cancelable: true }));
    await tick();
    assert.strictEqual(calls[1].path, '/api/edit/server/dgx');
    [...row.querySelectorAll('.srv-tools button')].find((b) => b.textContent === 'Delete').click();
    await tick();
    assert.deepStrictEqual(calls[2], { path: '/api/edit/server/dgx', method: 'DELETE', body: null });
  });

  await run('refresh button posts to /refresh', async () => {
    const { d, calls } = open();
    d.getElementById('refresh-btn').click();
    await tick();
    assert.deepStrictEqual(calls[0], { path: '/refresh', method: 'POST', body: null });
  });
})();
