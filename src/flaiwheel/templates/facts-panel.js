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
    let subjectEdited = false;
    let subjectSuffix = '';
    const types = {
        endpoint: ['Service address', 'An address such as https://payments.example.invalid:8443 — without credentials. This is a record, not a connection check.'],
        host: ['Server/container', 'The server name, container name or local address where this system runs. An address never identifies or merges systems automatically.'],
        deployed_at: ['Deployment location', 'Where this system is deployed, such as a datacenter, cluster, region or project directory.'],
        depends_on: ['Dependency', 'The exact stable ID of the system this one depends on. This also records an explicit dependency relation.'],
        custom: ['Value', 'Enter a property name under Advanced and its value here. Saved using the same subject / predicate / object contract.'],
    };
    const subjectLabel = subject => {
        const label = String(subject).replace(/^system-(.+)-[0-9a-f]{32}$/, '$1').replace(/[-_]+/g, ' ');
        return label.charAt(0).toUpperCase() + label.slice(1);
    };
    const propertyLabels = new Map(Object.entries({ endpoint: 'Service address', address: 'Address', ip: 'IP address',
        host: 'Server/container', server: 'Server', container: 'Container', deployed_at: 'Deployment location',
        location: 'Location', depends_on: 'Dependency' }));
    const propertyLabel = predicate => propertyLabels.get(predicate) || String(predicate).replaceAll('_', ' ').replaceAll('-', ' ');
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
    function review(parent, path, name, action = 'Review in Knowledge Health', copyPath = true) {
        if (!path) return;
        if (copyPath) {
            const label = node(parent, 'label', 'Path (select to copy)');
            const input = node(label, 'input');
            input.type = 'text'; input.readOnly = true; input.value = path;
            input.addEventListener('focus', () => input.select());
        }
        const button = node(parent, 'button', action);
        button.type = 'button'; button.className = 'btn';
        button.addEventListener('click', () => {
            if (name !== project()) return;
            document.dispatchEvent(new CustomEvent('flaiwheel:review-path', { detail: { project: name, path } }));
            say('status', 'Review requested for ' + path + '. If Knowledge Health is unavailable, select and copy its path.');
        });
    }
    function renderCards(facts, name) {
        el('cards').replaceChildren();
        const groups = new Map();
        facts.forEach(fact => {
            const key = JSON.stringify([fact.subject, fact.environment]);
            if (!groups.has(key)) groups.set(key, []);
            groups.get(key).push(fact);
        });
        groups.forEach(records => {
            const first = records[0];
            const card = node(el('cards'), 'article'); card.className = 'facts-system-card';
            node(card, 'h3', subjectLabel(first.subject));
            node(card, 'p', 'Environment: ' + first.environment);
            const properties = new Map();
            records.forEach(fact => {
                if (!properties.has(fact.predicate)) properties.set(fact.predicate, []);
                properties.get(fact.predicate).push(fact);
            });
            const list = node(card, 'dl'); list.className = 'facts-properties';
            properties.forEach(assertions => {
                const property = node(list, 'div');
                node(property, 'dt', propertyLabel(assertions[0].predicate));
                const values = node(property, 'dd');
                if (new Set(assertions.map(fact => fact.object)).size > 1) {
                    node(values, 'p', 'Competing reported values — none selected as correct. Review each record.').className = 'facts-competing';
                }
                assertions.forEach(fact => {
                    node(values, 'p', fact.object);
                    const badge = node(values, 'span', ({ verified: 'Confirmed by human review',
                        unverified: 'Not yet confirmed', needs_review: 'Needs review' })[fact.verification] || 'Not yet confirmed');
                    badge.className = 'stat-chip';
                    node(values, 'p', 'Record state: ' + (fact.lifecycle === 'active' ? 'Current (not retired)' : fact.lifecycle));
                    if (fact.last_confirmed_at) node(values, 'p', 'Last confirmed: ' + fact.last_confirmed_at + ' (this revision)');
                    else node(values, 'p', 'No confirmation date available for this revision.');
                    if (fact.source_path) node(values, 'p', 'Evidence: ' + fact.source_path + ' (provided reference, not fetched)');
                    else node(values, 'p', 'Evidence: no supporting document provided.');
                    const actions = node(values, 'div'); actions.className = 'facts-actions';
                    review(actions, fact.path, name, 'Confirm in Knowledge Health', false);
                    review(actions, fact.path, name, 'Report change in Knowledge Health', false);
                    const details = node(values, 'details'); details.className = 'facts-assertion-details progressive-details';
                    node(details, 'summary', 'Advanced record details');
                    node(details, 'p', 'Record ID: ' + fact.id);
                    node(details, 'p', 'Subject ID: ' + fact.subject + ' / Predicate: ' + fact.predicate);
                    ['recorded_at', 'observed_at', 'valid_from', 'valid_to'].forEach(key => node(details, 'p', key + ': ' + (fact[key] || 'Unknown')));
                    node(details, 'p', 'Source revision (asserted): ' + (fact.source_revision || 'Unknown'));
                    ['depends_on', 'replaces', 'warnings'].forEach(key => node(details, 'p', key + ': ' + ((fact[key] || []).join(', ') || 'None')));
                    review(details, fact.path, name);
                    if (fact.source_path) review(details, fact.source_path, name);
                });
            });
        });
    }
    function renderFacts(data, name) {
        if (!Array.isArray(data.facts) || data.facts.length > 25 || typeof data.truncated !== 'boolean') throw new Error('Invalid facts response.');
        const current = el('view').value === 'current';
        el('heading').textContent = current ? 'Current system information' : 'Historical system information — may no longer be current';
        el('table-caption').textContent = current ? 'Raw current assertions (includes unverified)' : 'Historical assertions — not a current-state view';
        renderCards(data.facts, name);
        el('empty').hidden = data.facts.length !== 0;
        say('empty-message', el('subject-filter').value || el('environment-filter').value || !current
            ? 'No system information matches these filters. Change the filters or add system info.'
            : 'No system information yet. Record an address, location or dependency to make it easier to find later.');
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
        say('status', data.facts.length + ' reported record(s). ' + (data.truncated
            ? 'TRUNCATED — only the first 25 matches are shown. Cards may be incomplete; other competing values may exist. Filter by exact subject ID and environment under Advanced.'
            : 'All matching records shown.') + (current ? ' Unverified records are included; current does not mean confirmed.' : ' Historical view — records may no longer be current.'));
    }
    function updateType() {
        const type = el('type').value;
        const [label, help] = types[type];
        say('object-label', label + ' (required)'); say('context-help', help);
        el('predicate').readOnly = type !== 'custom';
        el('predicate').value = type === 'custom' ? '' : type;
        if (type === 'custom') el('add-advanced').open = true;
    }
    function generateSubject() {
        if (subjectEdited) return;
        if (!subjectSuffix) subjectSuffix = Array.from(window.crypto.getRandomValues(new Uint32Array(4)),
            value => value.toString(16).padStart(8, '0')).join('');
        const slug = el('name').value.normalize('NFKD').replace(/[^A-Za-z0-9]+/g, '-').replace(/^-|-$/g, '').slice(0, 140).toLowerCase();
        el('subject').value = 'system-' + (slug || 'item') + '-' + subjectSuffix;
    }
    function resetEntry() {
        el('add-form').reset(); subjectEdited = false; subjectSuffix = '';
        el('add-advanced').open = false; updateType();
        if (el('add-details').open) generateSubject();
    }
    async function load(reset = false) {
        if (!el('panel')) return;
        bind();
        const name = project();
        const changed = name !== loadedProject;
        const token = ++generation;
        loadedProject = name;
        if (changed) {
            resetEntry(); el('filter-form').reset();
            el('add-details').open = false; el('advanced').open = false;
            el('single-valued').value = ''; el('entity').value = '';
            say('write-status', '');
        }
        el('empty').hidden = true;
        say('heading', el('view').value === 'current' ? 'Current system information' : 'Historical system information — may no longer be current');
        ['cards', 'rows', 'conflicts', 'impact'].forEach(id => el(id).replaceChildren());
        ['conflict-status', 'impact-status'].forEach(id => say(id, ''));
        busy = true; controls();
        say('status', name ? 'Loading system information…' : 'Select a project to load system information.');
        try {
            if (!name) return;
            const query = new URLSearchParams({ view: 'system', limit: '25' });
            const scope = el('view').value;
            if (scope !== 'current') query.set('historical', 'true');
            if (scope === 'asof') {
                const at = instant(el('asof').value, 'As-of instant');
                if (!at) throw new Error('Enter an as-of instant including its time zone.');
                query.set('as_of', at);
            }
            const environment = el('environment-filter').value;
            if (environment) query.set('environment', environment);
            const subject = el('subject-filter').value;
            if (subject) query.set('subject', subject);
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
            generateSubject();
            body = {};
            ['subject', 'predicate', 'object', 'environment'].forEach(key => {
                body[key] = el(key).value;
                if (!body[key].trim()) throw new Error('Name / stable ID, property, value and environment are required.');
                if (/[\u0000-\u001f]/.test(body[key])) throw new Error('System details must be single-line text.');
            });
            if (!/^[A-Za-z0-9][A-Za-z0-9_.:-]{0,199}$/.test(body.subject)) throw new Error('Use a stable ID with letters, numbers, dots, colons, underscores or hyphens under Advanced.');
            if (el('type').value === 'depends_on' && !/^[A-Za-z0-9][A-Za-z0-9_.:-]{0,199}$/.test(body.object)) throw new Error('Dependency must be an exact stable system ID, not an address.');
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
            if (el('type').value === 'depends_on' && !body.depends_on.includes(body.object)) body.depends_on.push(body.object);
            if (body.depends_on.length > 100) throw new Error('At most 100 dependency IDs are allowed.');
        } catch (error) { say('write-status', error.message); el('add-advanced').open = true; return; }
        writing = true; controls(); say('write-status', 'Saving UNVERIFIED fact… Do not submit again.');
        try {
            const data = await request(name, '', new URLSearchParams(), body);
            if (data.persisted !== true || !data.id || !data.path) throw new Error('Server did not confirm persistence.');
            if (!valid(token, name)) return;
            resetEntry();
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
                const environment = el('environment-filter').value;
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
        el('type').addEventListener('change', updateType);
        el('name').addEventListener('input', generateSubject);
        el('add-details').addEventListener('toggle', () => { if (el('add-details').open) generateSubject(); });
        el('subject').addEventListener('input', () => { subjectEdited = true; });
        el('add-form').addEventListener('invalid', () => { el('add-advanced').open = true; }, true);
        el('empty-add').addEventListener('click', () => { el('add-details').open = true; el('name').focus(); });
        el('filter-form').addEventListener('submit', event => { event.preventDefault(); if (!busy && !writing) load(true); });
        el('add-form').addEventListener('submit', add);
        el('conflict-form').addEventListener('submit', event => inspect('conflict', event));
        el('impact-form').addEventListener('submit', event => inspect('impact', event));
    }
    window.loadFactsPanel = () => load(true);
})();
