/* Integration: serve locally and call loadKnowledgePanel() after project changes. */
(() => {
    'use strict';
    let generation = 0;
    let selection = 0;
    let documents = [];
    let displayed = null;
    let saving = false;
    let bound = false;
    const el = id => document.getElementById('knowledge-' + id);
    const project = () => typeof currentProject === 'string' ? currentProject : '';
    const text = (id, value) => { el(id).textContent = value == null ? '—' : String(value); };
    const active = (token, name) => token === generation && name === project();
    const status = message => text('status', message);

    // Unlike the existing api helper, preserve HTTP status for conflict/auth handling.
    async function request(name, suffix = '', path, body) {
        const query = new URLSearchParams({ project: name });
        if (path !== undefined) query.set('path', path);
        const response = await fetch('/api/knowledge' + suffix + '?' + query, {
            method: body ? 'POST' : 'GET',
            credentials: 'same-origin',
            cache: 'no-store',
            headers: body ? { 'Content-Type': 'application/json' } : {},
            ...(body ? { body: JSON.stringify(body) } : {}),
        });
        const data = await response.json().catch(() => null);
        if (!response.ok) {
            const message = response.status === 409
                ? 'Document or review history changed. Reopen the document and review the new revision before submitting again.'
                : response.status === 401
                    ? 'Admin authentication required or cancelled. Use configured admin Basic credentials in the browser, then retry.'
                    : response.status === 403
                        ? 'An authenticated human admin is required for review.'
                        : (data && typeof data.detail === 'string' ? data.detail : 'Knowledge request failed.');
            const error = new Error(message);
            error.status = response.status;
            throw error;
        }
        if (!data || typeof data !== 'object') throw new Error('Invalid knowledge response.');
        return data;
    }

    function appendText(parent, tag, value) {
        const node = document.createElement(tag);
        node.textContent = value == null ? '—' : String(value);
        parent.appendChild(node);
        return node;
    }

    function resetDetail() {
        selection++;
        displayed = null;
        el('detail').hidden = true;
        el('review-fields').disabled = true;
        el('review-form').reset();
        ['content', 'history', 'proposals', 'reasons'].forEach(id => el(id).replaceChildren());
    }

    function renderList() {
        const scope = el('scope').value;
        const filter = el('filter').value;
        const visible = documents.filter(item => (
            (scope === 'all' || (item.lifecycle === 'active' && !(item.warnings || []).length))
            && (filter === 'all' || (filter === 'overdue' ? item.review_due : item.verification === 'needs_review'))
        ));
        const rows = el('documents');
        rows.replaceChildren();
        visible.forEach(item => {
            const row = document.createElement('tr');
            const cell = document.createElement('td');
            const button = appendText(cell, 'button', item.path);
            button.type = 'button';
            button.className = 'btn';
            button.disabled = saving;
            button.setAttribute('aria-label', 'Inspect ' + item.path);
            button.addEventListener('click', () => selectDocument(item.path));
            row.appendChild(cell);
            appendText(row, 'td', item.lifecycle);
            appendText(row, 'td', item.verification);
            appendText(row, 'td', (item.review_due ? 'Overdue: ' : '') + (item.review_due_at || 'Not set'));
            appendText(row, 'td', item.owner || 'Not assigned');
            rows.appendChild(row);
        });
        if (!visible.length) {
            const row = document.createElement('tr');
            appendText(row, 'td', 'No documents match these filters.').colSpan = 5;
            rows.appendChild(row);
        }
        return visible.length;
    }

    function renderDetail(item) {
        text('path', item.path);
        text('revision', item.revision);
        text('state', item.lifecycle + ' / ' + item.verification);
        text('replacement-current', item.replacement || 'None');
        text('owner-current', (item.owner || 'Not assigned') + ' / ' + (item.review_due_at || 'No due date') + (item.review_due ? ' (overdue)' : ''));
        text('content', item.content);
        const reasons = [...(item.reasons || []), ...(item.warnings || [])];
        el('reasons').replaceChildren();
        (reasons.length ? reasons : ['No reasons or warnings recorded.']).forEach(reason => appendText(el('reasons'), 'li', reason));
        el('proposals').replaceChildren();
        const proposals = item.proposals || [];
        proposals.forEach(event => {
            const node = appendText(el('proposals'), 'li', 'Agent proposal — ' + event.at);
            appendText(node, 'p', event.reason);
            appendText(node, 'p', 'Evidence: ' + event.evidence);
            appendText(node, 'p', 'Proposed revision: ' + event.revision);
        });
        if (!proposals.length) appendText(el('proposals'), 'li', 'No pending agent proposals.');
        el('detail').hidden = false;
        el('review-fields').disabled = saving;
    }

    async function selectDocument(path, focus = true) {
        if (saving) return;
        const name = project();
        const token = generation;
        resetDetail();
        const chosen = selection;
        const valid = () => active(token, name) && chosen === selection;
        status('Loading document…');
        try {
            const data = await request(name, '/document', path);
            if (!valid()) return;
            const item = data.document;
            if (!item || item.path !== path || typeof item.content !== 'string'
                || !/^[0-9a-f]{64}$/.test(item.revision) || !Array.isArray(item.review_heads)) {
                throw new Error('Document response is missing content, revision or review history heads.');
            }
            displayed = item;
            renderDetail(item);
            if (focus) el('document-heading').focus();
            status('Loaded ' + path + '. Review the displayed revision before submitting.');
            text('history-status', 'Loading history…');
            try {
                const history = await request(name, '/history', path);
                if (!valid()) return;
                if (!Array.isArray(history.events)) throw new Error('Invalid history response.');
                el('history').replaceChildren();
                history.events.forEach(event => {
                    const human = event.kind === 'review';
                    const node = appendText(el('history'), 'li', human
                        ? 'Human review: ' + event.decision + ' — ' + event.actor + ' — ' + event.at
                        : 'Agent proposal (not confirmation) — ' + event.at);
                    appendText(node, 'p', 'Revision: ' + event.revision);
                    appendText(node, 'p', 'Event: ' + event.id);
                    appendText(node, 'p', 'Reason: ' + event.reason);
                    if (human) {
                        appendText(node, 'p', 'Replacement: ' + (event.replacement || 'None') + '; owner: ' + (event.owner || 'Not assigned') + '; due: ' + (event.review_due_at || 'Not set'));
                    } else {
                        appendText(node, 'p', 'Evidence: ' + event.evidence);
                    }
                });
                const warnings = history.warnings || [];
                text('history-status', warnings.length ? warnings.join(' • ') : history.events.length + ' event(s).');
            } catch (error) {
                if (valid()) text('history-status', 'History unavailable: ' + error.message);
            }
        } catch (error) {
            if (valid()) status(error.message);
        }
    }

    async function submitReview(event) {
        event.preventDefault();
        if (saving || !displayed || !el('review-form').reportValidity()) return;
        const decision = event.submitter && event.submitter.value;
        if (!['verify', 'needs_review', 'outdated'].includes(decision)) return;
        const reason = el('reason').value.trim();
        const replacement = el('replacement').value.trim();
        if (!reason) { status('A review reason is required.'); el('reason').focus(); return; }
        if (replacement && decision !== 'outdated') {
            status('Replacement applies only to Mark outdated. Clear it for other decisions.');
            el('replacement').focus();
            return;
        }
        const name = project();
        const token = generation;
        const item = displayed;
        const body = {
            path: item.path, expected_revision: item.revision,
            expected_review_heads: item.review_heads.slice(), decision, reason,
        };
        if (replacement) body.replacement = replacement;
        const owner = el('owner').value.trim();
        if (owner) body.owner = owner;
        const due = el('due').value;
        if (due) {
            const date = new Date(due);
            if (Number.isNaN(date.getTime())) { status('Enter a valid review due date.'); return; }
            body.due = date.toISOString();
        }
        saving = true;
        el('review-fields').disabled = true;
        el('refresh').disabled = true;
        renderList();
        status('Saving authenticated human review…');
        try {
            const result = await request(name, '/reviews', undefined, body);
            if (!active(token, name)) return;
            if (result.persisted !== true) throw new Error('Review persistence was not confirmed. Refresh before retrying.');
            saving = false;
            await loadKnowledgePanel();
            if (name !== project()) return;
            await selectDocument(item.path);
            if (name !== project()) return;
            const message = result.push && result.push.status === 'failed'
                ? 'Human review saved locally; Git push failed. Do not resubmit the review.'
                : 'Human review saved. Knowledge and history refreshed.';
            status(message);
            if (typeof toast === 'function') toast(result.push && result.push.status === 'failed' ? 'error' : 'success', message);
        } catch (error) {
            if (!active(token, name)) return;
            status(error.message + (error.status ? '' : ' The save outcome may be unknown; refresh before retrying.'));
            // Never replay a stale or uncertain review automatically.
            if (!error.status || error.status === 409 || error.status >= 500) displayed = null;
        } finally {
            saving = false;
            el('refresh').disabled = false;
            el('review-fields').disabled = !displayed;
            renderList();
        }
    }

    function bind() {
        if (bound) return;
        bound = true;
        el('scope').addEventListener('change', () => status(renderList() + ' matching document(s).'));
        el('filter').addEventListener('change', () => status(renderList() + ' matching document(s).'));
        el('refresh').addEventListener('click', () => loadKnowledgePanel());
        el('review-form').addEventListener('submit', submitReview);
        document.addEventListener('flaiwheel:review-path', event => {
            const detail = event.detail;
            if (!detail || detail.project !== project() || typeof detail.path !== 'string' || !detail.path.trim()) return;
            if (saving) { status('Wait for the current review to finish before opening another source.'); return; }
            selectDocument(detail.path);
        });
    }

    async function loadKnowledgePanel() {
        if (!el('panel')) return;
        bind();
        const token = ++generation;
        const name = project();
        resetDetail();
        documents = [];
        renderList();
        el('refresh').disabled = saving;
        if (!name) { status('Select a project to load knowledge.'); return; }
        status('Loading knowledge for ' + name + '…');
        try {
            const data = await request(name);
            if (!active(token, name)) return;
            if (!Array.isArray(data.documents)) throw new Error('Invalid knowledge document list.');
            documents = data.documents;
            status(renderList() + ' matching document(s) in ' + name + '.');
        } catch (error) {
            if (active(token, name)) status(error.message);
        }
    }

    window.loadKnowledgePanel = loadKnowledgePanel;
    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', loadKnowledgePanel, { once: true });
    } else {
        loadKnowledgePanel();
    }
})();
