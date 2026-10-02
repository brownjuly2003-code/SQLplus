"""Focused controls for the author routes' search contract."""

import os
import shutil
import subprocess
from pathlib import Path


def node_controls(script: str):
    root = Path(__file__).resolve().parents[1]
    local = sorted((root / ".tools").glob("node-v24.*"))
    executable = "node.exe" if os.name == "nt" else "bin/node"
    node = str(local[-1] / executable) if local else shutil.which("node")
    assert node is not None, "Node is required for the author search controls"
    harness = r"""
const fs = require('fs'), vm = require('vm'), assert = require('assert');
const ts = require('./web/node_modules/typescript');
const cache = new Map();
function load(name) {
  if (cache.has(name)) return cache.get(name);
  const directory = name === 'client' ? 'api' : 'lib';
  const source = fs.readFileSync(`web/src/${directory}/${name}.ts`, 'utf8');
  const module = {exports: {}};
  cache.set(name, module.exports);
  vm.runInNewContext(ts.transpileModule(source, {compilerOptions: {
    module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022
  }}).outputText, {module, exports: module.exports, TextEncoder, TextDecoder,
    btoa, atob, URL, URLSearchParams, window: {}, require: (id) =>
      id === '@tanstack/react-router' ? require('./web/node_modules/' + id) :
      load(id.split('/').pop())});
  return module.exports;
}
"""
    result = subprocess.run(
        [str(node), "-"],
        input=harness + script,
        cwd=root,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_author_search_controls():
    node_controls(r"""
const routes = load('authoring-state');
const state = load('report-state');
for (const tab of ['design', 'columns', 'visualization', 'links', 'acl']) {
  const params = {from_date: '1996-07-01', category_id: 1, enabled: true, empty: null};
  const search = routes.authorSearch({tab, params: state.encodeState(params)});
  assert.strictEqual(search.tab, tab === 'design' ? undefined : tab);
  assert.strictEqual(JSON.stringify(search.params), JSON.stringify(params, Object.keys(params).sort()));
}
assert.strictEqual(routes.newAuthorSearch({connection_id: '9223372036854775807'}).connection_id, '9223372036854775807');
assert.strictEqual(routes.newAuthorSearch(state.parseSearch('?connection_id=123')).connection_id, '123');
assert.strictEqual(JSON.stringify(routes.authorSearch({})), '{}');
for (const invalid of [{tab:'bad'}, {sql:'SELECT 1'}, {params:[]}, {params:{bad:[]}}])
  assert.throws(() => routes.authorSearch(invalid));
for (const invalid of [{connection_id:1}, {connection_id:'-1'}, {connection_id:'1.5'}, {tab:'design'}])
  assert.throws(() => routes.newAuthorSearch(invalid));
""")


def test_connection_id_router_round_trip():
    node_controls(r"""
const routes = load('authoring-state'), state = load('report-state');
for (const id of ['123', '9223372036854775807']) {
  const query = state.stringifySearch({connection_id: id});
  assert.strictEqual(query, '?connection_id=' + id);
  assert.strictEqual(routes.newAuthorSearch(state.parseSearch(query)).connection_id, id);
}
for (const query of ['?connection_id=%22123%22', '?connection_id=abc',
  '?connection_id=1&connection_id=2', '?connection_id=%5B%22123%22%5D',
  '?connection_id=%7B%22id%22%3A%22123%22%7D'])
  assert.throws(() => routes.newAuthorSearch(state.parseSearch(query)), /route.invalid_search/);
""")


def test_author_search_rejects_non_string_tabs_and_invalid_shapes():
    node_controls(r"""
const routes = load('authoring-state'), state = load('report-state');
for (const tab of ['design', 'columns', 'visualization', 'links', 'acl']) {
  const parsed = routes.authorSearch(state.parseSearch(state.stringifySearch({tab})));
  assert.strictEqual(parsed.tab, tab === 'design' ? undefined : tab);
}
for (const query of ['?tab=%5B%22links%22%5D', '?tab=%7B%22tab%22%3A%22links%22%7D',
  '?tab=1', '?params=%5B%5D', '?params=%7B%22category_id%22%3A1%7D', '?params=1'])
  assert.throws(() => routes.authorSearch(state.parseSearch(query)), /route.invalid_search/);
for (const tab of [['links'], {tab:'links'}, 1])
  assert.throws(() => routes.authorSearch({tab}), /route.invalid_search/);
for (const params of [[], {category_id:{}}, {category_id:[]}, 1])
  assert.throws(() => routes.authorSearch({params}), /route.invalid_search/);
for (const connection_id of [['123'], {id:'123'}, 123])
  assert.throws(() => routes.newAuthorSearch({connection_id}), /route.invalid_search/);
const params = {category_id: 1};
assert.strictEqual(JSON.stringify(routes.authorSearch(state.parseSearch(
  state.stringifySearch({params}))).params), JSON.stringify(params));
""")


def test_message_precedence_with_backend_envelopes():
    node_controls(r"""
const {ApiError} = load('client'), {messageFor} = load('messages');
const envelope = (error_class, message_key) => ({error_class, message:'',
  details: message_key === undefined ? {} : {message_key}, trace_id:''});
const result = (status, error_class, message_key) =>
  messageFor(new ApiError(status, envelope(error_class, message_key)));
const denied = result(403, 'denied', 'auth.denied');
assert.strictEqual(denied.key, 'run.denied');
assert.strictEqual(denied.text, result(403, 'denied').text);
const timeout = result(504, 'timeout', 'connection.timeout');
assert.strictEqual(timeout.key, 'run.timeout');
assert.strictEqual(timeout.text, result(504, 'timeout').text);
assert.strictEqual(result(500, 'internal', 'server.internal').key, 'common.error');
assert.strictEqual(result(400, 'invalid_request').key, 'request.invalid');
assert.strictEqual(result(409, 'conflict', 'draft.conflict').key, 'draft.conflict');
assert.strictEqual(result(504, 'timeout', 'request.invalid').key, 'request.invalid');
""")
