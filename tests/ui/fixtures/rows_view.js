// Copyright OpenSearch Contributors
// SPDX-License-Identifier: Apache-2.0

// Test-only view over the shared runtime: header, truncation notice, chips, toolbar and table
// for a test_rows payload. Not packaged; the view tests load it after the shared components.
var rowsState = newTableState();

function renderRows(data) {
  var m = data.meta || {};
  var types = columnTypes(data.columns, data.rows);
  var rowsStat = rowCountStat(data.rows.length);
  app.appendChild(header(data, m.title || 'Rows', [rowsStat.node]));
  var trunc = truncationNotice(data);
  if (trunc) app.appendChild(trunc);
  if (data.rows.length === 0) { if (!trunc) app.appendChild(el('div', 'No rows.', 'notice empty')); return; }
  var section = buildDataSection(data, data.columns, data.rows, types, rowsState, { chipExclude: ['_id'], rowsStat: rowsStat });
  if (section.chips) app.appendChild(section.chips);
  app.appendChild(section.toolbar);
  app.appendChild(section.stats);
  app.appendChild(section.table.node);
}

startView({
  name: 'opensearch-test-rows',
  icon: 'table',
  accepts: function (data) { return data.kind === 'test_rows'; },
  render: renderRows
});
