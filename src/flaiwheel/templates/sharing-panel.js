/* GET/PUT /api/bugfix-learning?project=NAME bind settings to one project.
 * PUT sends only its read_from, optional own source permission and loaded revision.
 * 409 or an uncertain save requires explicit reload/review, never automatic retry.
 * The server merges untouched destinations and enforces independent source opt-in.
 */
(() => {
    'use strict';
    const endpoint = '/api/bugfix-learning';
    let generation = 0;
    let snapshot = null;
    let draft = null;
    let busy = false;
    let saving = false;
    let dirty = false;
    let boundPanel = null;
    let project = '';
    const el = id => document.getElementById('bugfix-sharing-' + id);
    const selectedProject = () => typeof currentProject === 'string'
        ? currentProject : (document.getElementById('project-selector')?.value || '');
    const node = (tag, text) => {
        const element = document.createElement(tag);
        if (text !== undefined) element.textContent = text;
        return element;
    };
    const announce = text => { el('status').textContent = text; };
    const sameNames = (a, b) => a.length === b.length && a.every(name => b.includes(name));

    function validate(value, destination) {
        const invalid = () => { throw new Error('Invalid server learning settings. Reload before editing.'); };
        if (!value || value.project !== destination || typeof value.revision !== 'string' ||
            !/^[0-9a-f]{64}$/.test(value.revision) || typeof value.allow_as_source !== 'boolean' ||
            !Array.isArray(value.available_sources) || !Array.isArray(value.overview) ||
            !Array.isArray(value.read_from) || !Array.isArray(value.warnings) ||
            value.warnings.some(warning => typeof warning !== 'string') ||
            !(value.migration_notice === null || typeof value.migration_notice === 'string')) invalid();
        const names = value.overview.map(row => row.project);
        const validNames = list => Array.isArray(list) &&
            list.every(name => typeof name === 'string' && names.includes(name)) &&
            new Set(list).size === list.length;
        if (names.some(name => typeof name !== 'string' || !name) ||
            new Set(names).size !== names.length || !names.includes(destination) ||
            !validNames(value.read_from) || value.read_from.includes(destination) ||
            value.overview.some(row => typeof row.allow_as_source !== 'boolean' ||
                !validNames(row.read_from) || !validNames(row.paused_read_from) ||
                row.read_from.includes(row.project) || row.paused_read_from.includes(row.project))) invalid();
        const sources = value.available_sources;
        if (!sameNames(sources.map(source => source.project), names.filter(name => name !== destination)) ||
            new Set(sources.map(source => source.project)).size !== sources.length ||
            sources.some(source => typeof source.available !== 'boolean' ||
                typeof source.selected !== 'boolean' ||
                !(source.reason === null || typeof source.reason === 'string') ||
                source.selected !== value.read_from.includes(source.project) ||
                source.available !== value.overview.find(row => row.project === source.project).allow_as_source ||
                (!source.available && (source.selected || !source.reason))) ||
            !sameNames(value.overview.find(row => row.project === destination).read_from, value.read_from) ||
            value.allow_as_source !== value.overview.find(row => row.project === destination).allow_as_source ||
            value.overview.some(row => [...row.read_from, ...row.paused_read_from].some(source =>
                !value.overview.find(item => item.project === source).allow_as_source))) invalid();
        return JSON.parse(JSON.stringify(value));
    }

    async function request(method, destination, body) {
        const response = await fetch(endpoint + '?project=' + encodeURIComponent(destination), {
            method, credentials: 'same-origin', cache: 'no-store',
            headers: { 'Content-Type': 'application/json' },
            ...(body ? { body: JSON.stringify(body) } : {}),
        });
        if (!response.ok) {
            if (response.status === 409) {
                const error = new Error('Sharing policy changed on the server. Stale edits were discarded. Reload and review before changing settings again.');
                error.policyConflict = true;
                throw error;
            }
            throw new Error(response.status === 401 || response.status === 403
                ? 'Administrator authorization is required.'
                : 'Server request failed (HTTP ' + response.status + ').');
        }
        return validate(await response.json(), destination);
    }

    function setBusy(value) {
        busy = value;
        el('panel').setAttribute('aria-busy', String(value));
        el('controls').disabled = value || !draft;
        el('save').disabled = value || !draft || !dirty;
        el('reload').disabled = value;
    }

    function preview() {
        if (!draft) {
            el('preview').textContent = 'No verified settings. Select a project and reload to view scope.';
            return;
        }
        const describe = sources => sources.length
            ? project + ' (local) + ' + sources.join(', ')
            : project + ' only (local only)';
        el('preview').textContent = 'Saved scope: ' + describe(snapshot.read_from) + '.' +
            (dirty ? ' After save: ' + describe(draft.read_from) + '.' : '');
    }

    function changed(message) {
        dirty = !sameNames(draft.read_from, snapshot.read_from) ||
            draft.allow_as_source !== snapshot.allow_as_source || draft.clearPaused;
        el('save').disabled = busy || !dirty;
        preview();
        announce(message + (dirty ? ' Not saved yet.' : ' No unsaved changes.'));
    }

    function renderMatrix() {
        const table = el('matrix');
        const head = node('tr');
        const corner = node('th', 'Destination ↓ / Source →');
        corner.scope = 'col';
        head.append(corner);
        snapshot.overview.forEach(source => {
            const heading = node('th', source.project);
            heading.scope = 'col';
            head.append(heading);
        });
        table.tHead.replaceChildren(head);
        table.tBodies[0].replaceChildren(...snapshot.overview.map(destination => {
            const row = node('tr');
            const heading = node('th', destination.project);
            heading.scope = 'row';
            row.append(heading);
            snapshot.overview.forEach(source => row.append(node('td',
                source.project === destination.project ? 'Local (always)' :
                destination.read_from.includes(source.project) ? 'Allowed' :
                destination.paused_read_from.includes(source.project) ? 'Paused (review checklist)' :
                !source.allow_as_source ? 'Source not permitted' : 'Not selected')));
            return row;
        }));
    }

    function renderSources() {
        el('sources').replaceChildren(...snapshot.available_sources.map((source, index) => {
            const line = node('div');
            const input = node('input');
            input.type = 'checkbox';
            input.id = 'bugfix-sharing-read-' + index;
            input.checked = draft.read_from.includes(source.project);
            input.disabled = !source.available;
            const label = node('label', source.project);
            label.htmlFor = input.id;
            line.append(input, label);
            if (!source.available) {
                const reason = node('span', ' — Unavailable: ' + source.reason);
                reason.id = input.id + '-reason';
                input.setAttribute('aria-describedby', reason.id);
                line.append(reason);
            }
            input.addEventListener('change', () => {
                if (!source.available) return;
                draft.read_from = input.checked ? [...draft.read_from, source.project]
                    : draft.read_from.filter(name => name !== source.project);
                changed('Learning sources updated for ' + project + '.');
            });
            return line;
        }));
    }

    function render() {
        el('project').textContent = 'Learning settings for ' + project;
        el('allow-source').checked = draft.allow_as_source;
        const warnings = [...snapshot.warnings];
        if (snapshot.migration_notice) warnings.push(snapshot.migration_notice);
        const paused = snapshot.overview.find(row => row.project === project).paused_read_from;
        if (paused.length) warnings.push('Previous selections are paused: ' + paused.join(', ') +
            '. Review and explicitly select sources to resume learning for this project.');
        el('warnings').replaceChildren(...warnings.map(warning => node('li', warning)));
        renderSources();
        el('overview').tBodies[0].replaceChildren(...snapshot.overview.map(item => {
            const row = node('tr');
            const heading = node('th', item.project);
            heading.scope = 'row';
            row.append(heading, node('td', (item.read_from.join(', ') || 'Local only') +
                (item.paused_read_from.length ? ' · Paused: ' + item.paused_read_from.join(', ') : '')),
                node('td', item.allow_as_source ? 'Allowed' : 'Not allowed'));
            return row;
        }));
        el('matrix').tHead.replaceChildren();
        el('matrix').tBodies[0].replaceChildren();
        if (el('advanced').open) renderMatrix();
        preview();
    }

    function accept(value) {
        snapshot = value;
        draft = { read_from: [...value.read_from], allow_as_source: value.allow_as_source, clearPaused: false };
        dirty = false;
        render();
    }

    function reset() {
        snapshot = draft = null;
        dirty = false;
        el('sources').replaceChildren();
        el('warnings').replaceChildren();
        el('overview').tBodies[0].replaceChildren();
        el('matrix').tHead.replaceChildren();
        el('matrix').tBodies[0].replaceChildren();
        el('allow-source').checked = false;
        el('project').textContent = project ? 'Learning settings for ' + project : 'Select a project';
        preview();
    }

    async function save(event) {
        event.preventDefault();
        if (busy || !draft || !dirty) return;
        if (selectedProject() !== project) {
            announce('These edits belong to ' + project + '. Return to that project to save, or reload to discard and edit the selected project.');
            return;
        }
        const token = ++generation;
        const payload = { read_from: [...draft.read_from], expected_revision: snapshot.revision };
        if (draft.allow_as_source !== snapshot.allow_as_source) payload.allow_as_source = draft.allow_as_source;
        saving = true;
        setBusy(true);
        announce('Saving learning settings for ' + project + '…');
        try {
            const value = await request('PUT', project, payload);
            if (token !== generation) return;
            accept(value);
            announce('Saved learning settings for ' + project + '. ' +
                (value.read_from.length ? 'Learning is active for the selected sources.' : 'Local only.'));
        } catch (error) {
            if (token !== generation) return;
            reset();
            announce(error.policyConflict ? error.message
                : error.message + ' Save outcome is unconfirmed. Reload before editing or saving again.');
        } finally {
            saving = false;
            if (token === generation) {
                setBusy(false);
                el('reload').focus();
            }
        }
    }

    window.getLearningPanelProject = () => boundPanel ? project : null;

    window.learningPanelCanSwitchProject = function learningPanelCanSwitchProject(next) {
        if (next === project || (!dirty && !saving)) return true;
        announce('Learning edits for ' + project + ' are preserved. Return to that project to save, or use Reload saved settings to discard them and edit ' + (next || 'another project') + '.');
        return false;
    };

    window.loadBugfixSharingPanel = async function loadBugfixSharingPanel(options = {}) {
        const panel = el('panel');
        if (!panel) return;
        const next = selectedProject();
        if (saving) {
            announce('Learning settings for ' + project + ' are being saved. Wait for the save to finish before reloading or switching learning settings.');
            return;
        }
        if (!options.discardEdits && busy && next === project) return;
        if (!options.discardEdits && draft && dirty) {
            window.learningPanelCanSwitchProject(next);
            return;
        }
        if (!options.discardEdits && next !== project &&
            !window.learningPanelCanSwitchProject(next)) return;
        if (boundPanel !== panel) {
            el('form').addEventListener('submit', save);
            el('reload').addEventListener('click', () => window.loadBugfixSharingPanel({ discardEdits: true }));
            el('allow-source').addEventListener('change', () => {
                if (!draft) return;
                draft.allow_as_source = el('allow-source').checked;
                changed(draft.allow_as_source ? 'Source permission allowed; no readers will be added.'
                    : 'Source permission revoked; all grants to this source will be removed.');
            });
            el('select-all').addEventListener('click', () => {
                if (!draft) return;
                draft.read_from = snapshot.available_sources.filter(source => source.available).map(source => source.project);
                renderSources();
                changed('All currently available sources selected. New projects will not be added automatically.');
            });
            el('clear').addEventListener('click', () => {
                if (!draft) return;
                draft.read_from = [];
                draft.clearPaused = snapshot.overview.find(row => row.project === project).paused_read_from.length > 0;
                renderSources();
                changed('Local only selected. Other projects are unchanged.');
            });
            el('advanced').addEventListener('toggle', () => {
                if (el('advanced').open && snapshot) renderMatrix();
                else {
                    el('matrix').tHead.replaceChildren();
                    el('matrix').tBodies[0].replaceChildren();
                }
            });
            boundPanel = panel;
        }
        const token = ++generation;
        const discarded = dirty;
        project = selectedProject();
        reset();
        el('advanced').open = false;
        setBusy(true);
        if (!project) {
            announce('Select a project to configure what it learns from.');
            setBusy(false);
            return;
        }
        announce('Loading saved learning settings for ' + project + '…');
        try {
            const value = await request('GET', project);
            if (token !== generation) return;
            accept(value);
            announce((discarded ? 'Unsaved edits discarded. ' : '') +
                'Settings for ' + project + '. ' + (value.read_from.length
                    ? 'Learning from explicitly selected sources.' : 'Local only until sources are selected and saved.') +
                (value.warnings.length || value.migration_notice ? ' Review notices below.' : ''));
        } catch (error) {
            if (token === generation) announce(error.message + ' Controls remain disabled; reload to retry.');
        } finally {
            if (token === generation) setBusy(false);
        }
    };
})();
