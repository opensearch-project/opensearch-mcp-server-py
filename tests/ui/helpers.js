// Copyright OpenSearch Contributors
// SPDX-License-Identifier: Apache-2.0

// Shared harness for the MCP Apps view tests: assembles a view like load_ui_html and loads it in
// jsdom with a fake host as window.parent.
'use strict';
const { after } = require('node:test');
const fs = require('node:fs');
const path = require('node:path');
const { JSDOM } = require('jsdom');

const UI = path.resolve(__dirname, '../../src/tools/ui');
// Mirrors UI_RESOURCES[...]['scripts'] in src/tools/ui_resources.py; test_views_js.py checks it.
const VIEWS = {
};
// Test-only views over the shared runtime; scripts under fixtures/ live in tests/ui.
const TEST_VIEWS = {
  rows: { title: 'OpenSearch test rows', scripts: ['common.js', 'table.js', 'fixtures/rows_view.js'] },
};
const spec = (view) => VIEWS[view] || TEST_VIEWS[view];
const read = (name) => fs.readFileSync(name.startsWith('fixtures/') ? path.join(__dirname, name) : path.join(UI, name), 'utf8');
const scripts = (view) => spec(view).scripts.map(read).join('\n');

// Same assembly as load_ui_html; function replacements so `$` patterns in the files stay literal.
function assemble(view) {
  return read('shell.html')
    .replace('{{title}}', () => spec(view).title)
    .replace('/*{{style}}*/', () => read('common.css'))
    .replace('/*{{script}}*/', () => scripts(view));
}

const tick = () => new Promise((resolve) => setImmediate(resolve));
async function flush() { for (let i = 0; i < 5; i++) await tick(); }
// Values from the view's realm have other prototypes; compare them as plain JSON.
const plain = (value) => JSON.parse(JSON.stringify(value));

// Loads a view with a fake host as window.parent. `sent` records every message the view posts;
// `deliver` hands the view a message as if the host had posted it.
const opened = [];
after(() => opened.forEach((w) => w.close()));  // clears the views' pending call timeouts
function load(view, { assembled = true } = {}) {
  const sent = [];
  const host = { postMessage: (msg) => sent.push(JSON.parse(JSON.stringify(msg))) };
  let listener = null;
  const html = assembled ? assemble(view) : '<!DOCTYPE html><html><body><div id="app"></div></body></html>';
  const dom = new JSDOM(html, {
    runScripts: assembled ? 'dangerously' : 'outside-only',
    pretendToBeVisual: true,
    beforeParse(window) {
      Object.defineProperty(window, 'parent', { value: host, configurable: true });
      // Records observers so tests can fire resizes and check disconnects.
      window.observers = [];
      window.ResizeObserver = class {
        constructor(cb) { this.cb = cb; this.nodes = []; this.disconnected = false; window.observers.push(this); }
        observe(node) { this.nodes.push(node); }
        disconnect() { this.disconnected = true; }
      };
      const add = window.addEventListener.bind(window);
      window.addEventListener = (type, fn, opts) => { if (type === 'message') listener = fn; return add(type, fn, opts); };
    },
  });
  const { window } = dom;
  opened.push(window);
  if (!assembled) window.eval(scripts(view));
  const deliver = (data) => listener({ source: host, data: { jsonrpc: '2.0', ...data } });
  const request = (method) => sent.filter((m) => m.method === method && m.id !== undefined).pop();
  const reply = async (method, result) => { deliver({ id: request(method).id, result }); await flush(); };
  return { window, doc: window.document, sent, deliver, request, reply };
}

async function openView(view, hostCapabilities, input, result) {
  const v = load(view);
  await v.reply('ui/initialize', { protocolVersion: '2026-01-26', hostCapabilities, hostContext: { theme: 'dark' } });
  if (input) v.deliver({ method: 'ui/notifications/tool-input', params: { arguments: input } });
  if (result) v.deliver({ method: 'ui/notifications/tool-result', params: result });
  await flush();
  return v;
}

async function copied(v, selector) {
  let text = null;
  Object.defineProperty(v.window.navigator, 'clipboard', { value: { writeText: (t) => { text = t; return Promise.resolve(); } }, configurable: true });
  v.doc.querySelector(selector).click();
  await flush();
  return text;
}
const headerNames = (doc) => [...doc.querySelectorAll('thead th:not(.select)')].map((t) => t.textContent);
const columnCells = (doc, n) => [...doc.querySelectorAll('tbody tr.row')].map((tr) => tr.querySelectorAll('td:not(.select)')[n].textContent);

// Tool error texts captured from a local OpenSearch 3.8 through PPLQueryTool and SearchIndexTool.
const ERRORS = JSON.parse(fs.readFileSync(path.join(__dirname, 'opensearch_errors.json'), 'utf8'));

module.exports = {
  VIEWS, TEST_VIEWS, read, assemble, flush, plain, load, openView, copied, headerNames, columnCells, ERRORS,
};
