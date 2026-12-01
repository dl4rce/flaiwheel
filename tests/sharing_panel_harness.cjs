/* Run the real sharing panel in a small DOM/event harness without extra packages. */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const source = fs.readFileSync('src/flaiwheel/templates/sharing-panel.js', 'utf8');
const html = fs.readFileSync('src/flaiwheel/templates/sharing-panel.html', 'utf8');

class Element {
    constructor(tag) {
        this.tagName = tag;
        this.children = [];
        this.listeners = {};
        this.attributes = {};
        this.disabled = false;
        this.checked = false;
        this.open = false;
        this.textContent = '';
    }
    append(...children) { this.children.push(...children); }
    replaceChildren(...children) { this.children = [...children]; }
    setAttribute(name, value) { this.attributes[name] = value; }
    focus() { this.focused = true; }
    addEventListener(name, fn) { (this.listeners[name] ||= []).push(fn); }
    async fire(name) {
        for (const listener of this.listeners[name] || []) await listener({ preventDefault() {} });
    }
}

const nodes = {};
for (const match of html.matchAll(/<([a-z]+)[^>]*\bid="([^"]+)"[^>]*>/g)) {
    const item = nodes[match[2]] = new Element(match[1]);
    const type = /\btype="([^"]+)"/.exec(match[0]);
    if (type) item.type = type[1];
    if (match[1] === 'table') {
        item.tHead = new Element('thead');
        item.tBodies = [new Element('tbody')];
    }
}
const el = name => nodes['bugfix-sharing-' + name];
const reads = () => el('sources').children.map(row => row.children[0]);
const descendants = element => [element, ...element.children.flatMap(descendants)];
const names = Array.from({ length: 18 }, (_, i) => 'project-' + String(i).padStart(2, '0'));
let revision = 'a'.repeat(64);
let opted = new Set(names.slice(1, 17));
let grants = {};
let paused = {};
let notices = [];
let migration = null;
let status = 200;
let held = null;
let responseOverride = null;
const calls = [];
const context = {
    console, window: {}, currentProject: names[0],
    document: { getElementById: id => nodes[id], createElement: tag => new Element(tag) },
    fetch: async (url, options) => {
        const destination = new URL(url, 'http://localhost').searchParams.get('project');
        const body = options.body ? JSON.parse(options.body) : null;
        calls.push({ destination, method: options.method, body });
        if (held) await held;
        if (status !== 200) return { ok: false, status };
        if (body) {
            grants[destination] = body.read_from;
            if ('allow_as_source' in body) {
                if (body.allow_as_source) opted.add(destination);
                else opted.delete(destination);
            }
            revision = 'b'.repeat(64);
        }
        const result = {
            revision, project: destination, read_from: grants[destination] || [],
            allow_as_source: opted.has(destination),
            available_sources: names.filter(name => name !== destination).map(name => ({
                project: name, available: opted.has(name), selected: (grants[destination] || []).includes(name),
                reason: opted.has(name) ? null : 'Source has not allowed other projects to learn from it.',
            })),
            overview: names.map(name => ({ project: name, read_from: grants[name] || [],
                paused_read_from: paused[name] || [], allow_as_source: opted.has(name) })),
            warnings: notices, migration_notice: migration,
        };
        return { ok: true, json: async () => responseOverride || JSON.parse(JSON.stringify(result)) };
    },
};
vm.createContext(context);
vm.runInContext(source, context);
const load = options => context.window.loadBugfixSharingPanel(options);
const text = element => [element.textContent, ...element.children.map(text)].join(' ');

const scenarios = {
    async defaultCompactAndLazy() {
        await load();
        assert.equal(reads().length, 17);
        assert.equal(reads().filter(input => input.disabled).length, 1);
        assert.match(text(el('sources').children.at(-1)), /Unavailable: Source has not allowed/);
        assert.equal(el('allow-source').checked, false);
        assert.equal(el('overview').tBodies[0].children.length, 18);
        assert.equal(el('advanced').open, false);
        assert.equal(el('matrix').tHead.children.length, 0);
        assert.equal(el('matrix').tBodies[0].children.length, 0);
        assert.equal([...reads(), el('allow-source')].filter(input => input.type === 'checkbox').length, 18);
        assert.equal(nodes['bugfix-sharing-enabled'], undefined);
        el('advanced').open = true;
        await el('advanced').fire('toggle');
        assert.equal(el('matrix').tBodies[0].children.length, 18);
        assert.equal(descendants(el('matrix').tBodies[0]).filter(node => node.tagName === 'input').length, 0);
        el('advanced').open = false;
        await el('advanced').fire('toggle');
        assert.equal(el('matrix').tBodies[0].children.length, 0);
    },
    async selectAllExcludeSaveAndNewProject() {
        await load();
        await el('select-all').fire('click');
        assert.equal(reads().filter(input => input.checked).length, 16);
        assert.equal(reads().at(-1).checked, false);
        reads()[0].checked = false;
        await reads()[0].fire('change');
        await el('form').fire('submit');
        const saved = calls.at(-1);
        assert.equal(saved.destination, names[0]);
        assert.equal(saved.body.read_from.length, 15);
        assert.equal(saved.body.read_from.includes(names[1]), false);
        assert.equal(saved.body.expected_revision, 'a'.repeat(64));
        assert.deepEqual(Object.keys(saved.body).sort(), ['expected_revision', 'read_from']);
        assert.match(el('status').textContent, /Learning is active/);
        assert.equal(el('save').disabled, true);
        names.push('new-project');
        opted.add('new-project');
        await load();
        assert.equal(reads().at(-1).checked, false);
        assert.equal(reads().at(-1).disabled, false);
        assert.equal(grants[names[0]].includes('new-project'), false);
        await el('clear').fire('click');
        await el('form').fire('submit');
        assert.deepEqual(calls.at(-1).body.read_from, []);
        assert.match(el('status').textContent, /Local only/);
    },
    async independentPermissionAndNoGlobalSwitch() {
        await load();
        el('allow-source').checked = true;
        await el('allow-source').fire('change');
        assert.match(el('status').textContent, /no readers will be added/);
        await el('form').fire('submit');
        assert.deepEqual(calls.at(-1).body, {
            expected_revision: 'a'.repeat(64), read_from: [], allow_as_source: true,
        });
        assert.equal(reads().some(input => input.checked), false);
        assert.match(el('status').textContent, /Local only/);
    },
    async conflictNeverRetriesAndRequiresExplicitReload() {
        await load();
        await el('select-all').fire('click');
        status = 409;
        await el('form').fire('submit');
        assert.equal(calls.filter(call => call.method === 'PUT').length, 1);
        assert.match(el('status').textContent, /Stale edits were discarded/);
        assert.equal(el('controls').disabled, true);
        assert.equal(el('save').disabled, true);
        assert.equal(reads().length, 0);
        assert.equal(el('overview').tBodies[0].children.length, 0);
        await el('form').fire('submit');
        assert.equal(calls.length, 2);
        status = 200;
        await el('reload').fire('click');
        assert.equal(el('controls').disabled, false);
        assert.equal(reads().some(input => input.checked), false);
    },
    async wrongProjectCannotSavePreservedDraft() {
        await load();
        await el('select-all').fire('click');
        context.currentProject = names[1];
        assert.equal(context.window.learningPanelCanSwitchProject(names[1]), false);
        await load();
        assert.equal(calls.length, 1);
        assert.match(el('status').textContent, /preserved/);
        await el('form').fire('submit');
        assert.equal(calls.length, 1);
        assert.match(el('status').textContent, /Return to that project to save/);
        await el('reload').fire('click');
        assert.equal(calls.at(-1).destination, names[1]);
        assert.match(el('project').textContent, new RegExp(names[1]));
        assert.equal(el('save').disabled, true);
        assert.equal(context.window.getLearningPanelProject(), names[1]);
        context.currentProject = names[0];
        assert.equal(context.window.learningPanelCanSwitchProject(names[0]), true);
        await load();
        assert.equal(context.window.getLearningPanelProject(), names[0]);
        assert.equal(calls.at(-1).destination, names[0]);
    },
    async outOfOrderLoadsCannotReplaceCurrentProject() {
        let release;
        grants[names[1]] = [names[2]];
        held = new Promise(resolve => { release = resolve; });
        const first = load();
        assert.equal(el('panel').attributes['aria-busy'], 'true');
        context.currentProject = names[1];
        assert.equal(context.window.learningPanelCanSwitchProject(names[1]), true);
        held = null;
        await load();
        assert.equal(calls.length, 2);
        assert.equal(calls[0].destination, names[0]);
        assert.equal(calls[1].destination, names[1]);
        assert.equal(context.window.getLearningPanelProject(), names[1]);
        assert.equal(el('allow-source').checked, true);
        assert.equal(el('controls').disabled, false);
        assert.equal(reads().filter(input => input.checked).length, 1);
        assert.equal(el('sources').children.find(row => row.children[1].textContent === names[2]).children[0].checked, true);
        const selectedStatus = el('status').textContent;
        release();
        await first;
        assert.equal(context.window.getLearningPanelProject(), names[1]);
        assert.equal(el('status').textContent, selectedStatus);
        assert.match(el('project').textContent, new RegExp(names[1]));
        assert.equal(el('allow-source').checked, true);
        assert.equal(el('panel').attributes['aria-busy'], 'false');
        assert.equal(calls.filter(call => call.method === 'PUT').length, 0);
    },
    async initialGetCanSwitchToNoProject() {
        let release;
        held = new Promise(resolve => { release = resolve; });
        const first = load();
        context.currentProject = '';
        assert.equal(context.window.learningPanelCanSwitchProject(''), true);
        await load();
        assert.equal(context.window.getLearningPanelProject(), '');
        assert.equal(el('controls').disabled, true);
        assert.match(el('status').textContent, /Select a project/);
        release();
        await first;
        assert.equal(context.window.getLearningPanelProject(), '');
        assert.equal(reads().length, 0);
        assert.equal(el('panel').attributes['aria-busy'], 'false');
        assert.match(el('status').textContent, /Select a project/);
        assert.equal(calls.length, 1);
    },
    async activeSaveCannotBeSupersededOrSavedToWrongProject() {
        await load();
        await el('select-all').fire('click');
        let release;
        held = new Promise(resolve => { release = resolve; });
        const pending = el('form').fire('submit');
        assert.equal(calls.at(-1).method, 'PUT');
        assert.equal(calls.at(-1).destination, names[0]);
        context.currentProject = names[1];
        assert.equal(context.window.learningPanelCanSwitchProject(names[1]), false);
        await load();
        await load({ discardEdits: true });
        assert.equal(calls.length, 2);
        assert.equal(context.window.getLearningPanelProject(), names[0]);
        await el('form').fire('submit');
        assert.equal(calls.filter(call => call.method === 'PUT').length, 1);
        held = null;
        release();
        await pending;
        assert.equal(grants[names[0]].length, 16);
        assert.equal(grants[names[1]], undefined);
        assert.equal(context.window.learningPanelCanSwitchProject(names[1]), true);
        await load();
        assert.equal(context.window.getLearningPanelProject(), names[1]);
        assert.equal(calls.at(-1).method, 'GET');
        assert.equal(calls.at(-1).destination, names[1]);
    },
    async legacyPauseNoticeAndUncertainOutcome() {
        paused[names[0]] = [names[1]];
        paused[names[2]] = [names[1]];
        migration = 'Sharing was globally paused. Other projects remain paused until individually reviewed and saved.';
        await load();
        assert.match(text(el('warnings')), /Other projects remain paused/);
        assert.match(text(el('overview').tBodies[0]), /Paused:/);
        assert.equal(reads().some(input => input.checked), false);
        await el('select-all').fire('click');
        status = 500;
        await el('form').fire('submit');
        assert.match(el('status').textContent, /outcome is unconfirmed/);
        assert.equal(el('controls').disabled, true);
        await el('form').fire('submit');
        assert.equal(calls.length, 2);
    },
    async pausedClearIsExplicitSaveAndRepeatedRefreshPreservesEdits() {
        paused[names[0]] = [names[1]];
        await load();
        assert.equal(el('save').disabled, true);
        await el('clear').fire('click');
        assert.equal(el('save').disabled, false);
        await load();
        assert.equal(calls.length, 1);
        assert.equal(el('save').disabled, false);
        await el('form').fire('submit');
        assert.deepEqual(calls.at(-1).body.read_from, []);
        assert.equal(calls.filter(call => call.method === 'PUT').length, 1);
    },
    async invalidSnapshotAndNoProjectStayDisabled() {
        responseOverride = { project: names[0], revision, available_sources: [] };
        await load();
        assert.equal(el('controls').disabled, true);
        assert.match(el('status').textContent, /Invalid server/);
        assert.equal(el('overview').tBodies[0].children.length, 0);
        context.currentProject = '';
        await load();
        assert.equal(calls.length, 1);
        assert.match(el('status').textContent, /Select a project/);
    },
};

(async () => {
    const scenario = process.argv[2];
    assert.ok(scenario in scenarios, 'Unknown scenario');
    await scenarios[scenario]();
    console.log(scenario + ' passed');
})().catch(error => { console.error(error); process.exitCode = 1; });
