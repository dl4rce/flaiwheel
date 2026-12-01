/* Future integration contract:
 * GET /api/bugfix-sharing -> {enabled: boolean, source_opt_ins: string[],
 *   destinations: {[destinationName]: string[]}, projects: string[], warnings: string[],
 *   revision: string} (revision is opaque; never derive it in the browser).
 * PUT accepts only {enabled, source_opt_ins, destinations, expected_revision},
 * returns the same full authoritative snapshot as GET after persistence.
 * expected_revision is the last accepted snapshot revision; 409 requires explicit
 * reload and review, never automatic retry. Names are registered names;
 * projects includes every destination. No self-grants are serialized.
 * Server authorization and atomic validation/persistence are mandatory. No search
 * or MCP API receives a caller-supplied source list. This file does not auto-load.
 */
(() => {
    'use strict';
    const endpoint = '/api/bugfix-sharing';
    let generation = 0;
    let snapshot = null;
    let draft = null;
    let busy = false;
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

    function validate(value) {
        if (!value || typeof value.enabled !== 'boolean' ||
            typeof value.revision !== 'string' || !value.revision.trim() ||
            !Array.isArray(value.projects) || !Array.isArray(value.source_opt_ins) ||
            !Array.isArray(value.warnings) || !value.destinations ||
            typeof value.destinations !== 'object' || Array.isArray(value.destinations)) {
            throw new Error('Invalid server policy snapshot. Reload before editing.');
        }
        const names = value.projects;
        const validNames = list => Array.isArray(list) &&
            list.every(name => typeof name === 'string' && names.includes(name)) &&
            new Set(list).size === list.length;
        if (names.some(name => typeof name !== 'string' || !name) ||
            new Set(names).size !== names.length || !validNames(value.source_opt_ins) ||
            value.warnings.some(warning => typeof warning !== 'string') ||
            Object.entries(value.destinations).some(([destination, sources]) =>
                !names.includes(destination) || !validNames(sources) ||
                sources.some(source => source === destination || !value.source_opt_ins.includes(source)))) {
            throw new Error('Invalid server policy snapshot. Reload before editing.');
        }
        const copy = JSON.parse(JSON.stringify(value));
        copy.destinations = Object.assign(Object.create(null), copy.destinations);
        return copy;
    }

    async function request(method, body) {
        const response = await fetch(endpoint, {
            method, credentials: 'same-origin', cache: 'no-store',
            headers: { 'Content-Type': 'application/json' },
            ...(body ? { body: JSON.stringify(body) } : {}),
        });
        if (!response.ok) {
            if (response.status === 409) {
                const error = new Error('Sharing policy changed on the server. Stale edits were discarded. Reload and review the current policy before making changes again.');
                error.policyConflict = true;
                throw error;
            }
            throw new Error(response.status === 401 || response.status === 403
                ? 'Administrator authorization is required.'
                : 'Server request failed (HTTP ' + response.status + ').');
        }
        return validate(await response.json());
    }

    function setBusy(value) {
        busy = value;
        el('panel').setAttribute('aria-busy', String(value));
        el('controls').disabled = value || !draft;
        el('save').disabled = value || !draft || !dirty;
        // Reload remains available during a GET so project changes can supersede it.
        el('reload').disabled = value;
    }

    function scope(policy, destination) {
        const sources = policy.enabled ? (policy.destinations[destination] || [])
            .filter(source => policy.source_opt_ins.includes(source)) : [];
        return [destination, ...sources];
    }

    function preview() {
        if (!draft) {
            el('preview').textContent = 'No verified policy snapshot. Reload to view scope.';
            return;
        }
        if (!draft.projects.includes(project)) {
            el('preview').textContent = 'Select a registered project to preview its scope.';
            return;
        }
        const saved = scope(snapshot, project).join(', ');
        el('preview').textContent = 'Saved server scope for ' + project + ': ' + saved +
            (snapshot.enabled ? '.' : ' (sharing disabled; local only).') +
            (dirty ? ' Unsaved preview: ' + scope(draft, project).join(', ') +
                (draft.enabled ? '.' : ' (sharing disabled; local only).') : '');
    }

    function changed(message) {
        dirty = true;
        el('save').disabled = busy;
        preview();
        announce(message + ' Not saved yet.');
    }

    function renderMatrix() {
        const table = el('matrix');
        const head = node('tr');
        const corner = node('th', 'Destination ↓ / Source →');
        corner.scope = 'col';
        head.append(corner);
        const local = node('th', 'Local (always)');
        local.scope = 'col';
        head.append(local);
        const sources = draft.projects.filter(name => draft.source_opt_ins.includes(name));
        sources.forEach(source => {
            const heading = node('th', source);
            heading.scope = 'col';
            head.append(heading);
        });
        table.tHead.replaceChildren(head);
        table.tBodies[0].replaceChildren();
        draft.projects.forEach((destination, rowIndex) => {
            const row = node('tr');
            const heading = node('th', destination);
            heading.scope = 'row';
            row.append(heading, node('td', 'Always included'));
            sources.forEach(source => {
                const cell = node('td');
                if (destination === source) {
                    cell.textContent = 'Local — always included';
                } else {
                    const input = node('input');
                    input.type = 'checkbox';
                    input.id = 'bugfix-sharing-grant-' + rowIndex + '-' + draft.projects.indexOf(source);
                    input.checked = (draft.destinations[destination] || []).includes(source);
                    const label = node('label', 'Allow ' + destination + ' to read ' + source);
                    label.htmlFor = input.id;
                    input.addEventListener('change', () => {
                        const grants = new Set(draft.destinations[destination] || []);
                        if (input.checked) grants.add(source);
                        else grants.delete(source);
                        Object.defineProperty(draft.destinations, destination, {
                            value: [...grants], enumerable: true, writable: true, configurable: true,
                        });
                        changed('Destination grant updated.');
                    });
                    cell.append(input, label);
                }
                row.append(cell);
            });
            table.tBodies[0].append(row);
        });
    }

    function render() {
        el('enabled').checked = draft.enabled;
        el('warnings').replaceChildren(...snapshot.warnings.map(warning => node('li', warning)));
        el('sources').replaceChildren();
        draft.projects.forEach((source, index) => {
            const line = node('div');
            const input = node('input');
            input.type = 'checkbox';
            input.id = 'bugfix-sharing-source-' + index;
            input.checked = draft.source_opt_ins.includes(source);
            const label = node('label', source);
            label.htmlFor = input.id;
            input.addEventListener('change', () => {
                let removed = 0;
                if (input.checked) {
                    draft.source_opt_ins.push(source);
                } else {
                    draft.source_opt_ins = draft.source_opt_ins.filter(name => name !== source);
                    Object.keys(draft.destinations).forEach(destination => {
                        const grants = draft.destinations[destination];
                        removed += grants.filter(name => name === source).length;
                        draft.destinations[destination] = grants.filter(name => name !== source);
                    });
                }
                renderMatrix();
                changed(input.checked
                    ? source + ' opted in. No destination grants were added or restored.'
                    : source + ' opted out; ' + removed + ' dependent grant(s) removed. Re-opting in will not restore them.');
            });
            line.append(input, label);
            el('sources').append(line);
        });
        renderMatrix();
        preview();
    }

    function accept(value) {
        snapshot = value;
        draft = validate(value);
        dirty = false;
        render();
    }

    async function save(event) {
        event.preventDefault();
        if (busy || !draft || !dirty) return;
        const token = ++generation;
        const payload = {
            enabled: draft.enabled,
            source_opt_ins: [...draft.source_opt_ins],
            destinations: JSON.parse(JSON.stringify(draft.destinations)),
            expected_revision: snapshot.revision,
        };
        setBusy(true);
        announce('Saving policy…');
        try {
            const value = await request('PUT', payload);
            if (token !== generation) return;
            accept(value);
            announce('Saved. Displaying the server policy snapshot.');
        } catch (error) {
            if (token !== generation) return;
            // A failed/lost response may still have persisted: never resubmit a stale draft.
            snapshot = draft = null;
            dirty = false;
            el('warnings').replaceChildren();
            el('sources').replaceChildren();
            el('matrix').tHead.replaceChildren();
            el('matrix').tBodies[0].replaceChildren();
            el('enabled').checked = false;
            preview();
            announce(error.policyConflict ? error.message
                : error.message + ' Save outcome is unconfirmed. Reload before editing or saving again.');
        } finally {
            if (token === generation) {
                setBusy(false);
                el('reload').focus();
            }
        }
    }

    window.loadBugfixSharingPanel = async function loadBugfixSharingPanel() {
        const panel = el('panel');
        if (!panel) return;
        if (boundPanel !== panel) {
            el('form').addEventListener('submit', save);
            el('reload').addEventListener('click', () => window.loadBugfixSharingPanel());
            el('enabled').addEventListener('change', () => {
                if (!draft) return;
                draft.enabled = el('enabled').checked;
                changed(draft.enabled ? 'Cross-project sharing enabled in draft.'
                    : 'Cross-project sharing disabled in draft. Explicit grants are retained.');
            });
            boundPanel = panel;
        }
        const token = ++generation;
        const discarded = dirty;
        project = selectedProject();
        snapshot = draft = null;
        dirty = false;
        el('enabled').checked = false;
        el('sources').replaceChildren();
        el('warnings').replaceChildren();
        el('matrix').tHead.replaceChildren();
        el('matrix').tBodies[0].replaceChildren();
        preview();
        setBusy(true);
        announce('Loading current server policy…');
        try {
            const value = await request('GET');
            if (token !== generation) return;
            accept(value);
            announce((discarded ? 'Unsaved edits discarded. ' : '') +
                (value.enabled ? 'Sharing enabled. Explicit grants only.' : 'Sharing disabled. Local search only.') +
                (value.warnings.length ? ' Review server warnings below.' : ''));
        } catch (error) {
            if (token === generation) announce(error.message + ' Controls remain disabled; reload to retry.');
        } finally {
            if (token === generation) setBusy(false);
        }
    };
})();
