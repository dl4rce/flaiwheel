"""Facts panel behavior with a small DOM/API browser stub, not production E2E."""
from html.parser import HTMLParser
import json
from pathlib import Path
import shutil
import subprocess

import pytest


TEMPLATES = Path(__file__).parents[1] / "src/flaiwheel/templates"


class PanelElements(HTMLParser):
    def __init__(self):
        super().__init__()
        self.elements = []
        self.form = None
        self.select = None

    def handle_starttag(self, tag, attributes):
        attrs = dict(attributes)
        if tag == "form":
            self.form = attrs.get("id")
        if "id" in attrs:
            item = {"tag": tag, "attrs": attrs, "form": self.form,
                    "value": attrs.get("value", "")}
            self.elements.append(item)
            if tag == "select":
                self.select = item
        if tag == "option" and self.select is not None and not self.select["value"]:
            self.select["value"] = attrs.get("value", "")

    def handle_endtag(self, tag):
        if tag == "form":
            self.form = None
        if tag == "select":
            self.select = None


HARNESS = r"""
const assert = require('node:assert/strict');
const fs = require('node:fs');
const input = JSON.parse(fs.readFileSync(0, 'utf8'));
class Element {
    constructor(tag, attrs = {}) {
        this.tagName = tag; this.children = []; this.listeners = {}; this.attrs = attrs;
        this.value = ''; this._text = ''; this.disabled = 'disabled' in attrs;
        this.hidden = 'hidden' in attrs; this.open = 'open' in attrs;
    }
    set textContent(value) { this._text = String(value); this.children = []; }
    get textContent() { return this._text + this.children.map(child => child.textContent).join(' '); }
    appendChild(child) { this.children.push(child); return child; }
    replaceChildren(...children) { this.children = children; this._text = ''; }
    addEventListener(type, callback) { (this.listeners[type] ||= []).push(callback); }
    setAttribute(name, value) { this.attrs[name] = value; }
    focus() { focused = this; }
    select() { this.selected = true; }
    reset() {
        input.elements.filter(item => item.form === this.attrs.id).forEach(item => {
            elements[item.attrs.id].value = item.value;
        });
    }
}
const elements = {}, events = [], calls = [];
let focused;
for (const item of input.elements) {
    const element = new Element(item.tag, item.attrs); element.value = item.value;
    elements[item.attrs.id] = element;
}
const el = id => elements['facts-' + id];
const descendants = element => element.children.flatMap(child => [child, ...descendants(child)]);
const buttons = element => descendants(element).filter(child => child.tagName === 'button');
const text = element => element.textContent;
let currentProject = 'one';
const window = {crypto: require('node:crypto').webcrypto};
const document = {getElementById: id => elements[id], createElement: tag => new Element(tag),
    dispatchEvent: event => events.push(event)};
class CustomEvent { constructor(type, options) { this.type = type; this.detail = options.detail; } }
const toast = () => {};
let respond = async (method, url, body) => method === 'POST'
    ? {project: new URL(url, 'http://local.invalid').searchParams.get('project'),
       persisted: true, id: 'fact-created', path: 'infrastructure-facts/fact-created.md',
       indexed: true, push: {status: 'noop'}}
    : {project: new URL(url, 'http://local.invalid').searchParams.get('project'), facts: [], truncated: false};
async function api(method, url, body) {
    calls.push({method, url: new URL(url, 'http://local.invalid'), body: body && structuredClone(body)});
    return respond(method, url, body);
}
const settle = async () => { for (let i = 0; i < 4; i++) await new Promise(resolve => setImmediate(resolve)); };
async function fire(element, type) {
    await Promise.all((element.listeners[type] || []).map(callback => callback({preventDefault(){}})));
    await settle();
}
function fact(id, changes = {}) {
    return {id, path: 'infrastructure-facts/' + id + '.md', subject: 'payments',
        predicate: 'endpoint', object: '10.0.0.1:80', environment: 'prod', verification: 'unverified',
        lifecycle: 'active', recorded_at: '2026-01-01T00:00:00Z', observed_at: '2025-01-01T00:00:00Z',
        warnings: [], ...changes};
}
"""


def run_browser(case):
    if not shutil.which("node"):
        pytest.skip("Node.js unavailable")
    parser = PanelElements()
    parser.feed((TEMPLATES / "facts-panel.html").read_text())
    source = (TEMPLATES / "facts-panel.js").read_text()
    script = HARNESS + "\n" + source + "\n(async () => {\n" + case + "\n})().catch(error => { console.error(error); process.exitCode = 1; });"
    result = subprocess.run(["node", "-e", script], input=json.dumps({"elements": parser.elements}),
                            capture_output=True, text=True, timeout=20)
    assert result.returncode == 0, result.stdout + result.stderr


def test_empty_view_and_guided_form_start_collapsed_with_bounded_request():
    run_browser(r"""
await window.loadFactsPanel();
assert.equal(calls.length, 1);
assert.equal(calls[0].method, 'GET');
assert.equal(calls[0].url.searchParams.get('view'), 'system');
assert.equal(calls[0].url.searchParams.get('limit'), '25');
assert.equal(calls[0].url.searchParams.get('historical'), null);
assert.equal(el('empty').hidden, false);
assert.equal(el('add-details').open, false);
assert.equal(el('advanced').open, false);
assert.equal(el('cards').children.length, 0);
await fire(el('empty-add'), 'click');
assert.equal(el('add-details').open, true);
assert.equal(focused, el('name'));
""")


def test_cards_keep_exact_entities_environments_competing_values_and_review_navigation():
    run_browser(r"""
const records = [fact('a', {verification: 'verified', last_confirmed_at: '2026-12-01T10:00:00Z', source_path: 'setup/local.md'}),
    fact('b', {object: '<img src=x onerror=alert(1)>'}),
    fact('c', {subject: 'other-system'}), fact('d', {environment: 'Prod'}),
    fact('e', {environment: 'prod '}), fact('f', {predicate: 'deployed_at', object: 'region-a'}),
    fact('g', {predicate: 'constructor', object: 'custom property value'})];
respond = async () => ({project: 'one', facts: records, truncated: true});
await window.loadFactsPanel();
assert.equal(el('cards').children.length, 4);
const card = el('cards').children[0];
assert.equal(card.children[0].textContent, 'Payments');
assert.match(text(card), /Service address/);
assert.match(text(card), /Deployment location/);
assert(descendants(card).some(item => item.tagName === 'dt' && text(item) === 'constructor'));
assert.match(text(card), /Competing reported values — none selected as correct/);
assert.match(text(card), /Last confirmed: 2026-12-01T10:00:00Z/);
assert.match(text(card), /No confirmation date available/);
assert.match(text(card), /Evidence: setup\/local.md/);
assert.match(text(card), /Not yet confirmed/);
assert.equal(descendants(card).filter(item => item.tagName === 'img').length, 0);
assert.match(text(el('status')), /Cards may be incomplete; other competing values may exist/);
const confirm = buttons(card).find(button => text(button) === 'Confirm in Knowledge Health');
const report = buttons(card).find(button => text(button) === 'Report change in Knowledge Health');
await fire(confirm, 'click'); await fire(report, 'click');
assert.deepEqual(events.map(event => event.detail), [
    {project: 'one', path: 'infrastructure-facts/a.md'}, {project: 'one', path: 'infrastructure-facts/a.md'}]);
assert(events.every(event => event.type === 'flaiwheel:review-path'));
assert(calls.every(call => call.method === 'GET'));
currentProject = 'two'; await fire(confirm, 'click');
assert.equal(events.length, 2);
""")


def test_guided_types_persist_unchanged_fact_contract_safe_ids_and_explicit_dependency():
    run_browser(r"""
await window.loadFactsPanel();
const ids = [];
for (const [type, value] of [['endpoint', '10.0.0.1'], ['host', 'container-one'],
    ['deployed_at', 'region-one'], ['depends_on', 'database-one'], ['custom', 'special-value']]) {
    el('name').value = 'Über / Payments'; await fire(el('name'), 'input');
    const generated = el('subject').value; ids.push(generated);
    assert.match(generated, /^[A-Za-z0-9][A-Za-z0-9_.:-]{0,199}$/);
    el('type').value = type; await fire(el('type'), 'change');
    if (type === 'custom') {
        assert.equal(el('add-advanced').open, true);
        assert.equal(el('predicate').readOnly, false);
        el('predicate').value = 'custom_property';
    }
    el('environment').value = 'Prod '; el('object').value = value;
    await fire(el('add-form'), 'submit');
    const body = calls.filter(call => call.method === 'POST').at(-1).body;
    assert.deepEqual(Object.keys(body).sort(), ['subject', 'predicate', 'object', 'environment', 'depends_on', 'replaces'].sort());
    assert.equal(body.subject, generated); assert.equal(body.object, value);
    assert.equal(body.environment, 'Prod ');
    assert.equal(body.predicate, type === 'custom' ? 'custom_property' : type);
    assert.deepEqual(body.depends_on, type === 'depends_on' ? ['database-one'] : []);
}
assert.equal(new Set(ids).size, ids.length);
el('subject').value = 'Exact.Payment-ID'; await fire(el('subject'), 'input');
el('name').value = 'Renamed'; await fire(el('name'), 'input');
assert.equal(el('subject').value, 'Exact.Payment-ID');
el('environment').value = 'prod'; el('object').value = '10.0.0.1';
el('observed-at').value = '2026-12-01T12:00:00Z';
el('replaces').value = 'fact-old';
await fire(el('add-form'), 'submit');
const saved = calls.filter(call => call.method === 'POST').at(-1).body;
assert.equal(saved.subject, 'Exact.Payment-ID');
assert.equal(saved.observed_at, '2026-12-01T12:00:00Z');
assert.deepEqual(saved.replaces, ['fact-old']);
assert(!('verification' in saved) && !('name' in saved));
""")


def test_advanced_history_asof_exact_filters_and_read_only_candidates_remain():
    run_browser(r"""
await window.loadFactsPanel();
el('subject-filter').value = 'Exact.ID'; el('environment-filter').value = 'Prod ';
el('view').value = 'history';
respond = async () => ({project: 'one', facts: [fact('retired', {lifecycle: 'deprecated'})], truncated: false});
await fire(el('filter-form'), 'submit');
let query = calls.at(-1).url.searchParams;
assert.equal(query.get('subject'), 'Exact.ID'); assert.equal(query.get('environment'), 'Prod ');
assert.equal(query.get('historical'), 'true');
assert.match(text(el('heading')), /Historical/); assert.match(text(el('cards')), /deprecated/);
el('view').value = 'asof'; await fire(el('view'), 'change');
el('asof').value = '2026-12-01T12:00:00';
const count = calls.length; await fire(el('filter-form'), 'submit');
assert.equal(calls.length, count); assert.match(text(el('status')), /explicit offset/);
el('asof').value = '2026-12-01T12:00:00+02:00'; await fire(el('filter-form'), 'submit');
assert.equal(calls.at(-1).url.searchParams.get('as_of'), '2026-12-01T12:00:00+02:00');
respond = async () => ({project: 'one', conflicts: [{subject:'Exact.ID', predicate:'endpoint',
    environment:'Prod ', fact_ids:['a','b'], certainty:'possible'}], truncated:false});
el('single-valued').value = 'endpoint'; await fire(el('conflict-form'), 'submit');
assert.equal(calls.at(-1).url.pathname, '/facts/conflicts');
assert.equal(calls.at(-1).url.searchParams.get('environment'), 'Prod ');
assert.match(text(el('conflicts')), /Candidate only/);
assert.match(text(el('conflict-status')), /none accepted/);
respond = async () => ({project:'one', impact:{entity_ids:['dependent'], truncated:true}});
el('entity').value = 'Exact.ID'; await fire(el('impact-form'), 'submit');
assert.match(text(el('impact-status')), /TRUNCATED/);
assert(calls.every(call => call.method === 'GET'));
""")


def test_stale_project_load_and_save_cannot_replace_new_project_state():
    run_browser(r"""
let resolveOld;
respond = () => new Promise(resolve => { resolveOld = resolve; });
const old = window.loadFactsPanel(); await settle();
currentProject = 'two'; respond = async () => ({project:'two', facts:[fact('two', {subject:'second'})], truncated:false});
await window.loadFactsPanel();
resolveOld({project:'one', facts:[fact('old')], truncated:false}); await old;
assert.match(text(el('cards')), /second/); assert.doesNotMatch(text(el('cards')), /payments/);
let resolveSave;
respond = () => new Promise(resolve => { resolveSave = resolve; });
el('name').value = 'Old draft'; await fire(el('name'), 'input');
el('environment').value = 'prod'; el('object').value = '10.0.0.1';
const saving = fire(el('add-form'), 'submit'); await settle();
currentProject = 'three'; respond = async () => ({project:'three', facts:[], truncated:false});
await window.loadFactsPanel(); el('name').value = 'New draft';
resolveSave({project:'two', persisted:true, id:'saved', path:'infrastructure-facts/saved.md'});
await saving;
assert.equal(el('name').value, 'New draft'); assert.equal(text(el('write-status')), '');
assert.equal(el('add-fields').disabled, false);
""")


def test_unknown_persistence_locks_repeat_saves_until_explicit_reload_and_validation_opens_advanced():
    run_browser(r"""
await window.loadFactsPanel();
el('name').value = 'Payments'; await fire(el('name'), 'input');
el('environment').value = 'prod'; el('object').value = '10.0.0.1';
el('valid-from').value = '2026-12-01T12:00:00';
await fire(el('add-form'), 'submit');
assert.equal(el('add-advanced').open, true);
assert.equal(calls.filter(call => call.method === 'POST').length, 0);
el('valid-from').value = '';
respond = async () => { throw new Error('Connection interrupted'); };
await fire(el('add-form'), 'submit');
assert.equal(el('add-fields').disabled, true);
assert.match(text(el('write-status')), /Persistence may have succeeded/);
await fire(el('add-form'), 'submit');
assert.equal(calls.filter(call => call.method === 'POST').length, 1);
respond = async () => ({project:'one', facts:[], truncated:false});
await window.loadFactsPanel(); assert.equal(el('add-fields').disabled, false);
""")
