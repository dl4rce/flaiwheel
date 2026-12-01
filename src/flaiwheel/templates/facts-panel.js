/* Parent integration: include facts-panel.html, serve this script locally, then call
 * window.loadFactsPanel() on every project change. Uses api(method, '/facts…', body)
 * and toast(type, message). Review navigation is an explicit document event:
 * flaiwheel:review-path, detail {project, path}; no project is switched automatically.
 * API contracts live in facts_api.py. No graph library or inferred corrections.
 */
(() => {
    'use strict';
    const el = id => document.getElementById('facts-' + id);
    const project = () => typeof currentProject === 'string' ? currentProject : '';
    const say = (id, value) => { el(id).textContent = value; };
    const node = (parent, tag, value) => {
        const child = document.createElement(tag);
        if (value !== undefined) child.textContent = String(value);
        parent.appendChild(child);
        return child;
    };
    let bound = false;
    let generation = 0;
    let busy = false;
    let writing = false;
    let writeLocked = false;
    let loadedProject = '';
    const valid = (token, name) => token === generation && name === project();
    function controls() {
        el('panel').setAttribute('aria-busy', String(busy || writing));
        ['filter', 'conflict', 'impact'].forEach(id => {
            el(id + '-fields').disabled = busy || writing || !loadedProject;
        });
        el('add-fields').disabled = busy || writing || writeLocked || !loadedProject;
        el('asof').disabled = el('view').value !== 'asof';
    }
    function instant(value, label) {
        value = value.trim();
        if (value && (!/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:\d{2})$/i.test(value) || !Number.isFinite(Date.parse(value)))) {
            throw new Error(label + ' must be an ISO instant with Z or an explicit offset.');
        }
        return value || null;
    }
    function lines(id, max) {
        const values = [...new Set(el(id).value.split(/\r?\n/).map(s => s.trim()).filter(Boolean))];
        if (values.length > max || values.some(s => s.length > 200)) throw new Error('Too many or overly long relation/predicate IDs.');
        return values;
    }
    async function request(name, suffix, query, body) {
        query.set('project', name);
        const data = await api(body ? 'POST' : 'GET', '/facts' + suffix + '?' + query, body);
        if (!data || data.detail || data.project !== name) throw new Error('Facts request failed or was not authorized. Reload to check server state.');
        return data;
    }
    function review(parent, path, name) {
        if (!path) return;
        const label = node(parent, 'label', 'Path (select to copy)');
        const input = node(label, 'input');
        input.type = 'text'; input.readOnly = true; input.value = path;
        input.addEventListener('focus', () => input.select());
        const button = node(parent, 'button', 'Review in Knowledge Health');
        button.type = 'button'; button.className = 'btn';
        button.addEventListener('click', () => {
            if (name !== project()) return;
            document.dispatchEvent(new CustomEvent('flaiwheel:review-path', { detail: { project: name, path } }));
            say('status', 'Review requested for ' + path + '. If Knowledge Health is unavailable, select and copy its path.');
        });
    }
    function renderFacts(data, name) {
        if (!Array.isArray(data.facts) || typeof data.truncated !== 'boolean') throw new Error('Invalid facts response.');
        el('rows').replaceChildren();
        data.facts.forEach(fact => {
            const row = node(el('rows'), 'tr');
            const id = node(row, 'td');
            node(id, 'code', fact.id);
            review(id, fact.path, name);
            const relation = node(row, 'td');
            node(relation, 'p', fact.subject + ' → ' + fact.predicate + ' → ' + fact.object);
            node(row, 'td', fact.environment + ' / ' + String(fact.verification).toUpperCase() + ' / ' + fact.lifecycle);
            const times = node(row, 'td');
            ['recorded_at', 'observed_at', 'valid_from', 'valid_to'].forEach(key => node(times, 'p', key + ': ' + (fact[key] || 'Unknown')));
            const evidence = node(row, 'td');
            if (fact.source_path) review(evidence, fact.source_path, name);
            node(evidence, 'p', 'Source revision (asserted): ' + (fact.source_revision || 'Unknown'));
            ['depends_on', 'replaces', 'warnings'].forEach(key => node(evidence, 'p', key + ': ' + ((fact[key] || []).join(', ') || 'None')));
        });
        if (!data.facts.length) node(node(el('rows'), 'tr'), 'td', 'No facts match.').colSpan = 5;
        say('status', data.facts.length + ' fact(s). ' + (data.truncated ? 'TRUNCATED — only the first 100 matches are shown.' : 'Not truncated.'));
    }
    async function load(reset = false) {
        if (!el('panel')) return;
        bind();
        const name = project();
        const changed = name !== loadedProject;
        const token = ++generation;
        loadedProject = name;
        if (changed) {
            el('add-form').reset(); el('filter-form').reset();
            el('single-valued').value = ''; el('entity').value = '';
            say('write-status', '');
        }
        ['rows', 'conflicts', 'impact'].forEach(id => el(id).replaceChildren());
        ['conflict-status', 'impact-status'].forEach(id => say(id, ''));
        busy = true; controls();
        say('status', name ? 'Loading facts…' : 'Select a project to load facts.');
        try {
            if (!name) return;
            const query = new URLSearchParams({ limit: '100' });
            const scope = el('view').value;
            if (scope !== 'current') query.set('historical', 'true');
            if (scope === 'asof') {
                const at = instant(el('asof').value, 'As-of instant');
                if (!at) throw new Error('Enter an as-of instant including its time zone.');
                query.set('as_of', at);
            }
            const environment = el('environment-filter').value.trim();
            if (environment) query.set('environment', environment);
            const data = await request(name, '', query);
            if (valid(token, name)) {
                renderFacts(data, name);
                if (reset) writeLocked = false;
            }
        } catch (error) {
            if (valid(token, name)) say('status', error.message);
        } finally {
            if (valid(token, name)) { busy = false; controls(); }
        }
    }
    async function add(event) {
        event.preventDefault();
        if (busy || writing || writeLocked || !project()) return;
        const name = project(); const token = generation;
        let body;
        try {
            body = {};
            ['subject', 'predicate', 'object', 'environment'].forEach(key => {
                body[key] = el(key).value.trim();
                if (!body[key]) throw new Error('Subject, predicate, object and environment are required.');
            });
            ['observed_at', 'valid_from', 'valid_to'].forEach(key => {
                const value = instant(el(key.replaceAll('_', '-')).value, key);
                if (value) body[key] = value;
            });
            if (body.valid_from && body.valid_to && Date.parse(body.valid_from) >= Date.parse(body.valid_to)) throw new Error('Valid to must be later than valid from.');
            ['source_path', 'source_revision'].forEach(key => {
                const value = el(key.replaceAll('_', '-')).value.trim();
                if (value) body[key] = value;
            });
            body.depends_on = lines('depends-on', 100); body.replaces = lines('replaces', 100);
        } catch (error) { say('write-status', error.message); return; }
        writing = true; controls(); say('write-status', 'Saving UNVERIFIED fact… Do not submit again.');
        try {
            const data = await request(name, '', new URLSearchParams(), body);
            if (data.persisted !== true || !data.id || !data.path) throw new Error('Server did not confirm persistence.');
            if (!valid(token, name)) return;
            el('add-form').reset();
            const warnings = [];
            if (data.indexed !== true) warnings.push('Indexing incomplete.');
            if (!data.push || !['ok', 'noop'].includes(data.push.status)) warnings.push(data.push?.status === 'disabled' ? 'Git push disabled; local only.' : 'Git push failed or unconfirmed; fact remains local.');
            const message = 'Saved UNVERIFIED fact ' + data.id + '. ' + warnings.join(' ') + ' Do not resubmit to retry indexing or pushing.';
            say('write-status', message);
            if (typeof toast === 'function') toast(warnings.length ? 'warning' : 'success', message);
            await load();
        } catch (error) {
            if (valid(token, name)) {
                writeLocked = true;
                say('write-status', error.message + ' Persistence may have succeeded. Adding is locked until you load facts and check for the record; do not blindly retry.');
            }
        } finally { writing = false; controls(); }
    }
    async function inspect(kind, event) {
        event.preventDefault();
        if (busy || writing || !project()) return;
        const token = generation; const name = project();
        const statusId = kind + '-status';
        const target = kind === 'conflict' ? 'conflicts' : 'impact';
        el(target).replaceChildren();
        try {
            const query = new URLSearchParams();
            if (kind === 'conflict') {
                const predicates = lines('single-valued', 50);
                if (!predicates.length) throw new Error('Declare at least one single-valued predicate.');
                predicates.forEach(value => query.append('predicate', value));
                query.set('limit', '100');
                const environment = el('environment-filter').value.trim();
                if (environment) query.set('environment', environment);
            } else {
                const entity = el('entity').value.trim();
                if (!entity) throw new Error('Enter a stable entity ID.');
                query.set('entity', entity);
                query.set('max_depth', '8'); query.set('max_nodes', '100'); query.set('max_documents', '10000');
            }
            busy = true; controls(); say(statusId, 'Loading…');
            const data = await request(name, kind === 'conflict' ? '/conflicts' : '/impact', query);
            if (!valid(token, name)) return;
            const items = kind === 'conflict' ? data.conflicts : data.impact?.entity_ids;
            const truncated = kind === 'conflict' ? data.truncated : data.impact?.truncated;
            if (!Array.isArray(items) || typeof truncated !== 'boolean') throw new Error('Invalid relation response.');
            items.forEach(item => node(el(target), 'li', kind === 'conflict'
                ? 'Candidate only: ' + item.subject + ' / ' + item.predicate + ' / ' + item.environment + ' — ' + item.fact_ids.join(' ↔ ') + ' (' + item.certainty + ')'
                : item));
            say(statusId, items.length + (kind === 'conflict' ? ' candidate(s); none accepted. ' : ' potential impacted entity ID(s); bounded query. ') + (truncated ? 'TRUNCATED — more results may exist.' : 'Not truncated within the stated bounds.'));
        } catch (error) { if (valid(token, name)) say(statusId, error.message); }
        finally { if (valid(token, name)) { busy = false; controls(); } }
    }
    function bind() {
        if (bound) return;
        bound = true;
        el('view').addEventListener('change', controls);
        el('filter-form').addEventListener('submit', event => { event.preventDefault(); if (!busy && !writing) load(true); });
        el('add-form').addEventListener('submit', add);
        el('conflict-form').addEventListener('submit', event => inspect('conflict', event));
        el('impact-form').addEventListener('submit', event => inspect('impact', event));
    }
    window.loadFactsPanel = () => load(true);
})();
