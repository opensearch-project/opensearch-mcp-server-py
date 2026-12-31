// Copyright OpenSearch Contributors
// SPDX-License-Identifier: Apache-2.0

// Typed, sortable table with column picker, JSON rows, row selection, filter chips, field
// statistics and CSV/JSON export. State is keyed by column name so it survives a refresh.
var CHIP_MAX_VALUES = 8;
var CHIP_MAX_COLUMNS = 3;
var STATS_TOP_VALUES = 5;
var NUMERIC_TYPES = ['number'];

function isNumericType(t) { return NUMERIC_TYPES.indexOf(String(t || '').toLowerCase()) >= 0; }

// Number for a numeric cell, else null.
function numericKey(v) {
  return typeof v === 'number' && isFinite(v) ? v : null;
}

// A column whose values are all numbers is numeric.
function columnTypes(columns, rows) {
  return columns.map(function (_, i) {
    var seen = false;
    for (var r = 0; r < rows.length; r++) {
      var v = rows[r][i];
      if (v === null || v === undefined) continue;
      if (typeof v !== 'number') return 'string';
      seen = true;
    }
    return seen ? 'number' : 'string';
  });
}

// Cut in text, not CSS: inline cells lay out about twice as fast as clipped inline-blocks.
var TABLE_CELL_MAX = 40;

function formatCell(v, type) {
  if (typeof v === 'number' && isNumericType(type)) return formatNumber(v);
  return cellText(v, TABLE_CELL_MAX);
}

// JSON text for `values` under `names`, as JSON.stringify(obj, null, 2) would print it.
// Undefined values are left out.
function jsonObject(names, values, indent) {
  var pad = indent || '';
  var lines = [];
  names.forEach(function (name, n) {
    var v = values[n];
    if (v === undefined) return;
    var text = JSON.stringify(v, null, 2).replace(/\n/g, '\n' + pad + '  ');
    lines.push(pad + '  ' + JSON.stringify(name) + ': ' + text);
  });
  return lines.length ? '{\n' + lines.join(',\n') + '\n' + pad + '}' : '{}';
}

function newTableState() { return { sort: null, hidden: dict(), filters: dict(), stats: '' }; }

function buildTable(columns, rows, types, state, opts) {
  opts = opts || {};
  var selected = new Set();
  var wrap = el('div', null, 'table-wrap');
  var picker = null;
  if (opts.picker && columns.length > 4) {
    picker = el('details', null, 'columns');
    picker.appendChild(withIcon(el('summary', 'Columns', 'btn'), 'columns'));
    var list = el('div', null, 'column-list');
    columns.forEach(function (c) {
      var label = el('label');
      var box = document.createElement('input');
      box.type = 'checkbox'; box.checked = !state.hidden[c];
      box.addEventListener('change', function () { if (box.checked) delete state.hidden[c]; else state.hidden[c] = true; draw(); });
      label.appendChild(box); label.appendChild(document.createTextNode(' ' + c));
      list.appendChild(label);
    });
    picker.appendChild(list);
    wrap.appendChild(picker);
  }
  var scroll = el('div', null, 'scroll');
  var table = el('table');
  var thead = el('thead'), tbody = el('tbody');
  table.appendChild(thead); table.appendChild(tbody);
  scroll.appendChild(table);
  wrap.appendChild(scroll);
  var lead = !!(opts.selectable || opts.detail);
  // Row elements are built once per set of visible columns and moved on sort or filter.
  var built = new Map(), builtFor = null, headers = [];

  function visible() { return columns.map(function (_, i) { return i; }).filter(function (i) { return !state.hidden[columns[i]]; }); }
  function order() {
    var idx = rows.map(function (_, i) { return i; });
    var col = state.sort ? columns.indexOf(state.sort.name) : -1;
    if (col < 0) return idx;
    var keys = rows.map(function (r) {
      var v = r[col];
      if (v === null || v === undefined) return null;
      var n = numericKey(v);
      return n !== null ? n : rawText(v);
    });
    var dir = state.sort.dir;
    // Missing values sort last in both directions.
    idx.sort(function (x, y) {
      var a = keys[x], b = keys[y];
      if (a === null || b === null) return (a === null) - (b === null) || x - y;
      return dir * compare(a, b) || x - y;
    });
    return idx;
  }
  // Accessible name for a row's controls: its id or name column if shown, else the first cell.
  function rowLabel(row, vis) {
    var named = vis.filter(function (i) { return ['_id', 'id', 'index', 'name'].indexOf(columns[i]) >= 0; });
    var i = named.length ? named[0] : vis[0];
    var text = i === undefined ? '' : cellText(row[i]);
    return text ? 'row ' + clip(text, 40) : 'row';
  }
  function toggleDetail(entry) {
    if (entry.detail) {
      entry.detail.remove(); entry.detail = null;
    } else {
      var dtr = el('tr', null, 'detail'); var td = el('td');
      td.colSpan = builtFor.length + (lead ? 1 : 0);
      td.appendChild(el('pre', jsonObject(columns, entry.row)));
      dtr.appendChild(td);
      entry.tr.parentNode.insertBefore(dtr, entry.tr.nextSibling);
      entry.detail = dtr;
    }
    entry.toggle.setAttribute('aria-expanded', String(!!entry.detail));
  }
  function buildRow(row, vis) {
    var entry = { row: row, tr: el('tr', null, 'row'), box: null, toggle: null, detail: null };
    var tr = entry.tr;
    var name = rowLabel(row, vis);
    if (lead) {
      var td0 = el('td', null, 'select');
      if (opts.detail) {
        entry.toggle = button(null, function (ev) { ev.stopPropagation(); toggleDetail(entry); }, 'row-toggle');
        entry.toggle.appendChild(icon('chevron'));
        entry.toggle.setAttribute('aria-expanded', 'false');
        entry.toggle.setAttribute('aria-label', 'Details for ' + name);
        td0.appendChild(entry.toggle);
      }
      if (opts.selectable) {
        var box = document.createElement('input');
        box.type = 'checkbox';
        box.setAttribute('aria-label', 'Select ' + name);
        box.addEventListener('click', function (ev) { ev.stopPropagation(); });
        box.addEventListener('change', function () { if (box.checked) selected.add(row); else selected.delete(row); selectionChanged(); });
        td0.appendChild(box);
        entry.box = box;
      }
      tr.appendChild(td0);
    }
    vis.forEach(function (i) {
      var v = row[i];
      var cls = [];
      if (v === null || v === undefined) cls.push('null');
      if (isNumericType(types[i])) cls.push('num');
      var td = el('td', null, cls.join(' '));
      td.appendChild(el('span', formatCell(v, types[i]), 'cell'));
      if (v !== null && v !== undefined) td.title = rawText(v);
      tr.appendChild(td);
    });
    if (opts.detail) tr.addEventListener('click', function () { toggleDetail(entry); });
    return entry;
  }
  function drawHead(vis) {
    thead.textContent = '';
    headers = [];
    var hr = el('tr');
    if (lead) {
      var th0 = el('th', null, 'select');
      if (opts.selectable) {
        var all = document.createElement('input');
        all.type = 'checkbox'; all.className = 'select-all';
        all.setAttribute('aria-label', 'Select all shown rows');
        all.addEventListener('change', function () {
          rows.forEach(function (r) { if (all.checked) selected.add(r); else selected.delete(r); });
          syncChecks();
          selectionChanged();
        });
        th0.appendChild(all);
      }
      hr.appendChild(th0);
    }
    vis.forEach(function (i) {
      var th = el('th', null, isNumericType(types[i]) ? 'num' : '');
      th.appendChild(button(columns[i], null, 'sort'));
      th.addEventListener('click', function () {
        var dir = state.sort && state.sort.name === columns[i] ? -state.sort.dir : 1;
        state.sort = { name: columns[i], dir: dir }; draw();
      });
      headers.push({ th: th, name: columns[i] });
      hr.appendChild(th);
    });
    thead.appendChild(hr);
  }
  function selectionChanged() { if (opts.onSelect) opts.onSelect(selected.size); }
  function syncChecks() {
    built.forEach(function (entry) { if (entry.box) entry.box.checked = selected.has(entry.row); });
    var all = thead.querySelector('input.select-all');
    if (all) all.checked = rows.length > 0 && rows.every(function (r) { return selected.has(r); });
  }
  function draw() {
    var vis = visible();
    if (!builtFor || builtFor.join(',') !== vis.join(',')) {
      built.clear(); builtFor = vis;
      drawHead(vis);
    }
    headers.forEach(function (h) {
      var sorted = state.sort && state.sort.name === h.name;
      h.th.setAttribute('aria-sort', sorted ? (state.sort.dir > 0 ? 'ascending' : 'descending') : 'none');
    });
    var next = el('tbody');
    order().forEach(function (r) {
      var row = rows[r];
      var entry = built.get(row);
      if (!entry) { entry = buildRow(row, vis); built.set(row, entry); }
      next.appendChild(entry.tr);
      if (entry.detail) next.appendChild(entry.detail);
    });
    table.replaceChild(next, tbody);
    tbody = next;
    syncChecks();
  }
  draw();
  return {
    node: wrap,
    picker: picker,
    setRows: function (next) {
      rows = next;
      var keep = new Set(next);
      selected.forEach(function (r) { if (!keep.has(r)) selected.delete(r); });
      draw();
      selectionChanged();
    },
    shownColumns: function () { var v = visible(); return { indexes: v, names: v.map(function (i) { return columns[i]; }) }; },
    shownRows: function () { return order().map(function (i) { return rows[i]; }); },
    selectedRows: function () { return order().map(function (i) { return rows[i]; }).filter(function (r) { return selected.has(r); }); }
  };
}

function chipLabel(v) {
  if (v === null || v === undefined) return '(null)';
  return v === '' ? '(empty)' : cellText(v);
}

function chipColumns(columns, rows, exclude) {
  var out = [];
  if (rows.length < 3) return out;
  columns.forEach(function (c, i) {
    if (out.length >= CHIP_MAX_COLUMNS || (exclude || []).indexOf(c) >= 0) return;
    var counts = dict(), order = [], labels = dict();
    for (var r = 0; r < rows.length; r++) {
      var v = rows[r][i];
      if (v !== null && typeof v === 'object') return;
      var k = valueKey(v);
      if (!(k in counts)) {
        counts[k] = 0; order.push(k); labels[k] = chipLabel(v);
        if (order.length > CHIP_MAX_VALUES) return;
      }
      counts[k]++;
    }
    if (order.length >= 2 && order.length < rows.length) out.push({ index: i, name: c, keys: order, labels: labels, counts: counts });
  });
  return out;
}

function buildChips(groups, filters, onChange) {
  var wrap = el('div', null, 'chip-groups');
  var clear = button('Clear filters', function () { Object.keys(filters).forEach(function (k) { delete filters[k]; }); sync(); }, 'link clear-chip-filters');
  function sync() {
    wrap.querySelectorAll('button.chip').forEach(function (b) {
      b.setAttribute('aria-pressed', filters[b.dataset.col] === b.dataset.key ? 'true' : 'false');
    });
    clear.hidden = Object.keys(filters).length === 0;
    onChange();
  }
  groups.forEach(function (g, n) {
    var line = el('div', null, 'chips');
    line.setAttribute('role', 'group');
    line.setAttribute('aria-label', 'Filter by ' + g.name);
    line.appendChild(el('span', g.name, 'name'));
    g.keys.forEach(function (k) {
      var chip = button(g.labels[k], function () {
        if (filters[g.name] === k) delete filters[g.name]; else filters[g.name] = k;
        sync();
      }, 'chip');
      chip.appendChild(el('span', ' (' + g.counts[k] + ')', 'n'));
      chip.dataset.col = g.name; chip.dataset.key = k;
      line.appendChild(chip);
    });
    if (n === groups.length - 1) line.appendChild(clear);
    wrap.appendChild(line);
  });
  sync();
  return wrap;
}

function fieldStats(rows, index, type) {
  var values = rows.map(function (r) { return r[index]; });
  var present = values.filter(function (v) { return v !== null && v !== undefined; });
  var counts = dict(), labels = dict(), order = [];
  present.forEach(function (v) {
    var k = valueKey(v);
    if (!(k in counts)) { counts[k] = 0; labels[k] = chipLabel(v); order.push(k); }
    counts[k]++;
  });
  order.sort(function (a, b) { return counts[b] - counts[a]; });
  var stats = { count: values.length, missing: values.length - present.length, distinct: order.length,
    top: order.slice(0, STATS_TOP_VALUES).map(function (k) { return { label: labels[k], count: counts[k] }; }) };
  var nums = present.map(numericKey).filter(function (n) { return n !== null; });
  if (nums.length && (isNumericType(type) || nums.length === present.length)) {
    var min = nums[0], max = nums[0];
    nums.forEach(function (n) { if (n < min) min = n; if (n > max) max = n; });
    var sum = nums.reduce(function (a, n) { return a + n; }, 0);
    stats.min = min; stats.max = max; stats.avg = sum / nums.length;
  }
  return stats;
}

// getRows(column) returns { rows, filters, ignored }: the rows to describe, labels of the
// filters applied, and the column's own filter, which is left out so its stats stay useful.
function statsPanel(columns, types, state, getRows) {
  var wrap = el('span');
  var select = el('select', null, 'stats-column');
  select.setAttribute('aria-label', 'Column statistics');
  select.appendChild(el('option', 'Column stats\u2026'));
  select.options[0].value = '';
  columns.forEach(function (c) { var o = el('option', c); o.value = c; select.appendChild(o); });
  var panel = el('div', null, 'panel stats');
  panel.hidden = true;
  function draw() {
    var i = columns.indexOf(state.stats);
    select.value = i >= 0 ? state.stats : '';
    panel.textContent = '';
    panel.hidden = i < 0;
    if (i < 0) return;
    var info = getRows(columns[i]);
    var s = fieldStats(info.rows, i, types[i]);
    var scope = columns[i] + ' over ' + plural(s.count, 'row');
    if (info.filters.length) scope += ' matching ' + info.filters.join(' and ');
    if (info.ignored) scope += '; its own filter (' + info.ignored + ') is not applied';
    panel.appendChild(el('div', scope + ' (computed in the view, not by OpenSearch)', 'label stats-scope'));
    var t = el('table');
    var add = function (k, v) { var tr = el('tr'); tr.appendChild(el('th', k)); tr.appendChild(el('td', v, 'num')); t.appendChild(tr); };
    add('missing', formatNumber(s.missing)); add('distinct', formatNumber(s.distinct));
    if (s.min !== undefined) { add('min', formatNumber(s.min)); add('max', formatNumber(s.max)); add('avg', formatNumber(s.avg)); }
    panel.appendChild(t);
    if (s.top.length) {
      panel.appendChild(el('div', 'Top values', 'label'));
      var top = el('table', null, 'top-values');
      s.top.forEach(function (x) {
        var tr = el('tr');
        tr.appendChild(el('td', x.label));
        tr.appendChild(el('td', formatNumber(x.count), 'num'));
        var bar = el('td'); var m = el('span', null, 'meter');
        m.style.width = Math.max(2, Math.round(120 * x.count / Math.max(1, s.count))) + 'px';
        bar.appendChild(m); tr.appendChild(bar);
        top.appendChild(tr);
      });
      panel.appendChild(top);
    }
  }
  select.addEventListener('change', function () { state.stats = select.value; draw(); });
  wrap.appendChild(select);
  return { control: wrap, panel: panel, refresh: draw };
}

// CSV cells that start with a formula character (ASCII or full-width) are prefixed with ' so
// spreadsheets show index data as text instead of evaluating it.
function csvCell(v) {
  if (v === null || v === undefined) return '';
  var s = rawText(v);
  if (typeof v === 'string' && /^[=+\-@\t\r\uff1d\uff0b\uff0d\uff20]/.test(s)) s = "'" + s;
  return /[",\r\n]/.test(s) || s !== s.trim() ? '"' + s.replace(/"/g, '""') + '"' : s;
}
function toCsv(names, indexes, rows) {
  var lines = [names.map(function (n) { return csvCell(n); }).join(',')];
  rows.forEach(function (r) { lines.push(indexes.map(function (i) { return csvCell(r[i]); }).join(',')); });
  return lines.join('\r\n') + '\r\n';
}
function toJsonRows(names, indexes, rows) {
  if (!rows.length) return '[]';
  return '[\n' + rows.map(function (r) {
    return '  ' + jsonObject(names, indexes.map(function (i) { return r[i]; }), '  ');
  }).join(',\n') + '\n]';
}

function csvFileName(data) {
  return 'opensearch-' + String(data.tool || 'results').replace(/[^A-Za-z0-9_-]/g, '_') + '.csv';
}

// Copy and download actions for the overflow menu, and the status line they report to.
function exportControls(table, data) {
  var status = el('span', null, 'muted export-status');
  status.setAttribute('role', 'status');
  var items = [];
  function rowsOrSelected() { var s = table.selectedRows(); return s.length ? s : table.shownRows(); }
  items.push(withIcon(button('Copy CSV', function () {
    var cols = table.shownColumns(); var rows = rowsOrSelected();
    copyText(toCsv(cols.names, cols.indexes, rows), 'CSV of ' + plural(rows.length, 'row'), status);
  }, 'copy-csv'), 'copy'));
  items.push(withIcon(button('Copy JSON', function () {
    var cols = table.shownColumns(); var rows = rowsOrSelected();
    copyText(toJsonRows(cols.names, cols.indexes, rows), 'JSON of ' + plural(rows.length, 'row'), status);
  }, 'copy-json'), 'copy'));
  if (hostCapabilities.downloadFile) {
    // Sandboxed views cannot download directly; the host saves the file, usually after a prompt.
    items.push(withIcon(button('Download CSV', function () {
      var cols = table.shownColumns(); var rows = rowsOrSelected();
      var resource = { uri: 'file:///' + csvFileName(data), mimeType: 'text/csv', text: toCsv(cols.names, cols.indexes, rows) };
      request('ui/download-file', { contents: [{ type: 'resource', resource: resource }] }).then(function (r) {
        status.textContent = r && r.isError ? 'Host did not download the file.' : 'Sent CSV of ' + plural(rows.length, 'row') + ' to the host to download.';
      }, function () { status.textContent = 'Host could not download the file.'; });
    }, 'download-csv'), 'download'));
  }
  return { items: items, status: status };
}

// Header stat for the row count: "rows: 6", or "3 of 6 rows match the filters" while chip filters
// apply.
function rowCountStat(total) {
  var node = el('span', null, 'stat rows-stat');
  var update = function (shown) {
    if (shown === total) node.textContent = 'rows: ' + formatNumber(total);
    else node.textContent = formatNumber(shown) + ' of ' + plural(total, 'row') + ' match the filters';
  };
  update(total);
  return { node: node, update: update };
}

// Chips, toolbar (export, stats, model context), and the table, wired to one filter state.
function buildDataSection(data, columns, rows, types, state, opts) {
  opts = opts || {};
  var section = { node: el('div') };
  // Drop filters for columns or values a refresh removed.
  var groups = chipColumns(columns, rows, opts.chipExclude);
  Object.keys(state.filters).forEach(function (name) {
    var g = groups.filter(function (x) { return x.name === name; })[0];
    if (!g || g.keys.indexOf(state.filters[name]) < 0) delete state.filters[name];
  });
  // Rows passing every filter except the one on `skip`.
  function filtered(skip) {
    var keys = Object.keys(state.filters).filter(function (k) { return k !== skip; });
    if (!keys.length) return rows;
    var idx = keys.map(function (k) { return columns.indexOf(k); });
    return rows.filter(function (r) { return keys.every(function (k, n) { return valueKey(r[idx[n]]) === state.filters[k]; }); });
  }
  function filterLabel(name) {
    var g = groups.filter(function (x) { return x.name === name; })[0];
    return name + ' = ' + (g ? g.labels[state.filters[name]] : '?');
  }
  var selection = el('span', null, 'selection');
  selection.hidden = true;
  var table = buildTable(columns, filtered(), types, state, { picker: true, detail: true, selectable: true, onSelect: function (n) {
    selection.hidden = n === 0;
    selectionCount.textContent = formatNumber(n) + ' selected';
  } });
  var stats = statsPanel(columns, types, state, function (name) {
    return {
      rows: filtered(name),
      filters: Object.keys(state.filters).filter(function (k) { return k !== name; }).map(filterLabel),
      ignored: name in state.filters ? filterLabel(name) : null
    };
  });
  section.table = table;
  function apply() {
    var current = filtered();
    table.setRows(current);
    stats.refresh();
    if (opts.rowsStat) opts.rowsStat.update(current.length);
  }
  section.chips = groups.length ? buildChips(groups, state.filters, function () { if (section.ready) apply(); }) : null;
  // Toolbar: status messages, then the column picker, stats and the overflow menu on the right.
  var bar = el('div', null, 'toolbar data-tools');
  var exports = exportControls(table, data);
  var ctx = contextControls(data, function () { return table.shownColumns(); }, function () { return table.selectedRows(); });
  // "3 selected · Add to context": copy and download also use the selection.
  var selectionCount = el('span', null, 'n');
  selection.appendChild(selectionCount);
  if (ctx) {
    selection.appendChild(document.createTextNode('\u00b7'));
    selection.appendChild(button('Add to context', function () { ctx.add.click(); }, 'link add-context-inline'));
  }
  var statusLine = el('span', null, 'status');
  statusLine.appendChild(selection);
  statusLine.appendChild(exports.status);
  if (ctx) { statusLine.appendChild(document.createTextNode(' ')); statusLine.appendChild(ctx.status); }
  bar.appendChild(statusLine);
  if (table.picker) bar.appendChild(table.picker);
  bar.appendChild(stats.control);
  var items = exports.items.slice();
  if (ctx) { items.push(el('hr')); items.push(ctx.add); items.push(ctx.clear); }
  bar.appendChild(overflowMenu('More actions', items, 'more-actions'));
  section.toolbar = bar;
  section.stats = stats.panel;
  section.apply = apply;
  section.ready = true;
  stats.refresh();
  if (opts.rowsStat) opts.rowsStat.update(filtered().length);
  return section;
}
