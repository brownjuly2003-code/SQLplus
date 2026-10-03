"""Exercise the editor's closed presentation contract without a browser or API."""

import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SETUP = """
import assert from 'node:assert/strict';
import { chartColumns, formatKinds, presentationFrom, presentationBody,
         presentationError } from './web/src/lib/authoring-presentation.ts';
const names = ['month', 'category_id', 'category_name', 'units', 'sales_amount', 'order_count'];
const types = ['date', 'smallint', 'varchar', 'integer', 'numeric', 'integer'];
const config = {type:'bar', x:'month', y:'sales_amount', series:'category_name', stacked:false};
const draft = {
  columns: names.map((name, position) => ({name, pg_type:types[position],
    position, label:name, visible:true, sortable:true, is_key:position < 2,
    is_link_trigger:false, sensitivity:'none', format:position === 0 ? {kind:'date'} :
      position === 4 ? {kind:'number', decimals:2} : null})),
  visualization:'table', chart_config:config,
  sort_contract:[{column:'month', direction:'asc', nulls:'last', tie_breaker:false},
    {column:'category_id', direction:'asc', nulls:'last', tie_breaker:true}],
  budget:{}, export_budget:{}, export_allowed:true,
};
const p = presentationFrom(draft);
"""

CASES = {
    "valid_reference_controls": """
assert.equal(presentationError(p), null);
assert.deepEqual(presentationBody(p), draft);
for (const visualization of ['table', 'chart'])
  for (const type of ['bar', 'line'])
    for (const series of [null, 'category_name'])
      for (const stacked of [false, ...(series ? [true] : [])])
        assert.equal(presentationError({...p, visualization,
          chart_config:{...config, type, series, stacked}}), null);
assert.equal(presentationError({...p, sort_contract:[]}), null);
assert.equal(presentationError({...p, chart_config:null}), null);
for (const kind of ['number', 'percent'])
  for (const decimals of [0, 2, 6]) {
    const value = structuredClone(p);
    value.columns[4].format = {kind, decimals};
    assert.equal(presentationError(value), null);
  }
""",
    "eligible_chart_columns": """
assert.deepEqual(chartColumns(p.columns, 'y').map(c => c.name),
  ['category_id', 'units', 'sales_amount', 'order_count']);
for (const change of [{visible:false}, {sensitivity:'pii'}, {sensitivity:'secret'}]) {
  const value = structuredClone(p);
  Object.assign(value.columns[4], change);
  assert.equal(chartColumns(value.columns, 'y').some(c => c.name === 'sales_amount'), false);
  assert.equal(presentationError(value).id, 'chart-y');
}
for (const pg_type of ['json', 'jsonb', 'bytea', 'integer[]'])
  assert.equal(chartColumns([{...p.columns[0], pg_type}], 'x').length, 0);
for (const pg_type of ['text', 'varchar', 'uuid', 'boolean', 'date', 'timestamp', 'timestamptz',
  'smallint', 'integer', 'bigint', 'numeric', 'real', 'double precision'])
  assert.equal(chartColumns([{...p.columns[0], pg_type}], 'x').length, 1);
assert.equal(presentationError({...p, chart_config:null, visualization:'chart'}).id, 'chart-x');
assert.equal(presentationError({...p, chart_config:{...config, y:'category_name'}}).id, 'chart-y');
assert.equal(presentationError({...p, chart_config:{...config, series:null, stacked:true}}).id, 'chart-series');
""",
    "formats_labels_and_sort": """
assert.deepEqual(formatKinds('date'), ['plain', 'date']);
assert.deepEqual(formatKinds('numeric'), ['plain', 'number', 'percent']);
assert.deepEqual(formatKinds('varchar'), ['plain', 'text']);
assert.deepEqual(formatKinds('timestamptz'), ['plain', 'datetime']);
assert.deepEqual(formatKinds('boolean'), ['plain', 'boolean']);
assert.deepEqual(formatKinds('jsonb'), ['plain']);
for (const decimals of [-1, 7, 1.5, true, '2']) {
  const value = structuredClone(p);
  value.columns[4].format.decimals = decimals;
  assert.equal(presentationError(value).id, 'column-4-decimals');
}
for (const length of [1, 256]) {
  const value = structuredClone(p);
  value.columns[0].label = '🙂'.repeat(length);
  assert.equal(presentationError(value), null);
}
for (const length of [0, 257]) {
  const value = structuredClone(p);
  value.columns[0].label = '🙂'.repeat(length);
  assert.equal(presentationError(value).id, 'column-0-label');
}
const nonkey = structuredClone(p);
nonkey.columns[1].is_key = false;
assert.equal(presentationError(nonkey).id, 'sort-1-column');
""",
    "budget_default_and_integer_limits": """
for (const kind of ['budget', 'export_budget'])
  for (const key of ['row_cap', 'byte_cap', 'cell_cap', 'timeout_ms', 'overall_timeout_ms']) {
    for (const text of ['0', '-1', '1.5', 'true', 'abc']) {
      const value = structuredClone(p);
      value[kind][key] = text;
      assert.equal(presentationError(value).id, `${kind}-${key}`);
    }
    for (const text of ['', '1', '5000']) {
      const value = structuredClone(p);
      value[kind][key] = text;
      assert.equal(presentationError(value), null);
      assert.deepEqual(presentationBody(value)[kind], text ? {[key]:Number(text)} : {});
    }
  }
""",
}


@pytest.mark.parametrize("case", CASES)
def test_editor_presentation_contract(case: str) -> None:
    local = sorted((ROOT / ".tools").glob("node-v24.*/node.exe"))
    node = str(local[-1]) if local else shutil.which("node")
    assert node, "Node 24 is required by web/package.json"
    result = subprocess.run(
        [node, "--input-type=module"],
        input=SETUP + CASES[case],
        encoding="utf-8",
        capture_output=True,
        cwd=ROOT,
        timeout=30,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
