/* Integration: serve locally and call loadKnowledgePanel() after project changes. */
(() => {
    'use strict';
    let generation = 0;
    let selection = 0;
    let documents = [];
    let displayed = null;
    let editedReviewMetadata = new Set();
    let initialDueInput = '';
    let saving = null;
    let loadedProject = null;
    let listGeneration = 0;
    let loading = false;
    let searchMode = false;
    let submittedSearch = { q: '', filter: 'all' };
    let pageIndex = 0;
    let cursors = [null];
    let nextCursor = null;
    let total = 0;
    let historyLoaded = false;
    let bound = false;
    const el = id => document.getElementById('knowledge-' + id);
    const project = () => typeof currentProject === 'string' ? currentProject : '';
    const text = (id, value) => { el(id).textContent = value == null ? '—' : String(value); };
    const active = (token, name) => token === generation && name === project();
    const status = message => text('status', message);

    // Unlike the existing api helper, preserve HTTP status for conflict/auth handling.
    async function request(name, suffix = '', path, body, params = {}) {
        const query = new URLSearchParams({ project: name, ...params });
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
        editedReviewMetadata.clear();
        initialDueInput = '';
        ['content', 'excerpt', 'history', 'proposals', 'reasons'].forEach(id => el(id).replaceChildren());
        ['full-text', 'advanced', 'history-details', 'review-options'].forEach(id => { el(id).open = false; });
        historyLoaded = false;
    }

    function renderList() {
        const rows = el('documents');
        rows.replaceChildren();
        documents.slice(0, 25).forEach(item => {
            const row = document.createElement('tr');
            const cell = document.createElement('td');
            const button = appendText(cell, 'button', item.title || item.path);
            button.type = 'button';
            button.className = 'btn';
            button.disabled = !!saving;
            button.setAttribute('aria-label', 'Inspect ' + item.path);
            button.addEventListener('click', () => selectDocument(item.path));
            appendText(cell, 'small', item.path);
            row.appendChild(cell);
            appendText(row, 'td', item.reason);
            appendText(row, 'td', item.next_action);
            rows.appendChild(row);
        });
        if (!documents.length) {
            const row = document.createElement('tr');
            appendText(row, 'td', loading ? 'Loading…' : searchMode
                ? 'No documents match this search.' : 'Nothing needs attention in this view. Not-yet-reviewed documents are available in Search all documents.').colSpan = 3;
            rows.appendChild(row);
        }
        el('previous').disabled = !!saving || loading || pageIndex === 0;
        el('next').disabled = !!saving || loading || !nextCursor;
        el('filter').disabled = !!saving;
        el('query').disabled = !!saving;
        el('search-filter').disabled = !!saving;
        el('back').disabled = !!saving;
        el('later').disabled = !!saving;
        text('page', total ? (pageIndex * 25 + 1) + '–' + Math.min(pageIndex * 25 + documents.length, total) + ' of ' + total : '0 results');
        text('caption', searchMode ? 'Search results — up to 25 at a time' : 'Needs attention — up to 25 at a time');
    }

    async function loadPage({ restart = false, refresh = false } = {}) {
        const name = project();
        const token = generation;
        const listToken = ++listGeneration;
        if (restart) { cursors = [null]; pageIndex = 0; }
        const params = {
            filter: searchMode ? submittedSearch.filter : el('filter').value,
            q: searchMode ? submittedSearch.q : '', limit: '25',
        };
        if (cursors[pageIndex]) params.cursor = cursors[pageIndex];
        if (refresh) params.refresh = 'true';
        loading = true;
        documents = [];
        nextCursor = null;
        total = 0;
        renderList();
        if (!name) { loading = false; status('Select a project to load knowledge.'); renderList(); return; }
        const valid = () => active(token, name) && listToken === listGeneration;
        status('Loading ' + (searchMode ? 'search results' : 'review tasks') + '…');
        try {
            const data = await request(name, '/catalog', undefined, undefined, params);
            if (!valid()) return;
            if (!Array.isArray(data.items) || !data.counts || !Number.isInteger(data.total)) throw new Error('Invalid knowledge catalog response.');
            documents = data.items.slice(0, 25);
            nextCursor = data.next_cursor;
            total = data.total;
            ['attention', 'all', 'unverified'].forEach(key => text('count-' + key, data.counts[key]));
            status(total + ' ' + (searchMode ? 'matching document(s)' : 'review task(s)') + ' in ' + name + '. Catalog snapshot; open a document for a live check.');
        } catch (error) {
            if (!valid()) return;
            if (error.status === 409 && params.cursor) {
                await loadPage({ restart: true });
                return;
            }
            status(error.message);
        } finally {
            if (valid()) { loading = false; renderList(); }
        }
    }

    function renderDetail(item) {
        text('path', item.path);
        text('revision', item.revision);
        text('state', item.lifecycle + ' / ' + item.verification);
        text('replacement-current', item.replacement || 'None');
        text('owner-current', (item.owner || 'Not assigned') + ' / ' + (item.review_due_at || 'No due date') + (item.review_due ? ' (overdue)' : ''));
        el('owner').value = item.owner || '';
        el('due').value = '';
        if (item.review_due_at) {
            const date = new Date(item.review_due_at);
            if (!Number.isNaN(date.getTime())) {
                const pad = value => String(value).padStart(2, '0');
                el('due').value = date.getFullYear() + '-' + pad(date.getMonth() + 1) + '-' + pad(date.getDate())
                    + 'T' + pad(date.getHours()) + ':' + pad(date.getMinutes());
            }
        }
        initialDueInput = el('due').value;
        editedReviewMetadata.clear();
        text('document-heading', item.path);
        text('content', item.content);
        // Excerpt is a preview, not the revision being reviewed. Full text remains available.
        const body = item.content.replace(/^---[^\S\n]*\n[\s\S]*?\n---[^\S\n]*(?:\n|$)/, '');
        text('excerpt', body.slice(0, 1200) + (body.length > 1200 ? '\n… Open Read full document to continue.' : ''));
        const reasons = [...(item.reasons || []), ...(item.warnings || [])];
        if (item.changed_after_verification) reasons.unshift('Changed since the last human verification.');
        if (item.review_due) reasons.unshift('Scheduled review is overdue.');
        el('reasons').replaceChildren();
        (reasons.length ? reasons : ['No reasons or warnings recorded.']).forEach(reason => appendText(el('reasons'), 'li', reason));
        el('proposals').replaceChildren();
        const proposals = item.proposals || [];
        proposals.forEach(event => {
            const node = appendText(el('proposals'), 'li', 'Agent proposal — ' + event.at);
            appendText(node, 'p', event.reason);
            appendText(node, 'p', 'Evidence: ' + event.evidence);
        });
        if (!proposals.length) appendText(el('proposals'), 'li', 'No pending agent proposals.');
        el('detail').hidden = false;
        el('review-fields').disabled = !!saving || !!(item.warnings || []).length;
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
            text('history-status', 'Expand to load history.');
        } catch (error) {
            if (valid()) status(error.message);
        }
    }

    async function loadHistory() {
        if (!el('history-details').open || !displayed || historyLoaded) return;
        const name = project();
        const token = generation;
        const chosen = selection;
        const path = displayed.path;
        const valid = () => active(token, name) && chosen === selection;
        historyLoaded = true;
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
                appendText(node, 'p', 'Revision: ' + event.revision + '; event: ' + event.id);
                appendText(node, 'p', 'Reason: ' + event.reason);
                if (human) {
                    appendText(node, 'p', 'Replacement: ' + (event.replacement || 'None') + '; owner: ' + (event.owner || 'Not assigned') + '; due: ' + (event.review_due_at || 'Not set'));
                } else {
                    appendText(node, 'p', 'Evidence: ' + event.evidence);
                }
            });
            text('history-status', (history.warnings || []).join(' • ') || history.events.length + ' event(s).');
        } catch (error) {
            if (valid()) { historyLoaded = false; text('history-status', 'History unavailable: ' + error.message); }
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
            status('Replacement applies only to No longer valid. Clear it for other decisions.');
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
        const ownerChanged = editedReviewMetadata.has('owner') || owner !== (item.owner || '');
        body.owner = ownerChanged ? (owner || null) : (item.owner ?? null);
        const due = el('due').value;
        const dueChanged = editedReviewMetadata.has('due') || due !== initialDueInput;
        // Keep the original ISO value (including precision/offset) unless edited.
        body.due = item.review_due_at ?? null;
        if (dueChanged) {
            body.due = null;
            if (due) {
                const date = new Date(due);
                if (Number.isNaN(date.getTime())) { status('Enter a valid review due date.'); return; }
                body.due = date.toISOString();
            }
        }
        const saveToken = {};
        saving = saveToken;
        el('review-fields').disabled = true;
        el('refresh').disabled = true;
        renderList();
        status('Saving authenticated human review…');
        try {
            const result = await request(name, '/reviews', undefined, body);
            if (!active(token, name)) return;
            if (result.persisted !== true) throw new Error('Review persistence was not confirmed. Refresh before retrying.');
            await loadPage({ restart: true });
            if (!active(token, name)) return;
            saving = null;
            await selectDocument(item.path);
            if (!active(token, name)) return;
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
            // An old project's completion must never unlock a newer project's save.
            if (saving === saveToken) saving = null;
            if (active(token, name)) {
                el('refresh').disabled = false;
                el('review-fields').disabled = !displayed || !!(displayed.warnings || []).length;
                renderList();
            }
        }
    }

    function bind() {
        if (bound) return;
        bound = true;
        el('filter').addEventListener('change', () => {
            if (saving) return;
            searchMode = false;
            resetDetail();
            loadPage({ restart: true });
        });
        el('refresh').addEventListener('click', () => {
            if (saving) return;
            resetDetail();
            loadPage({ restart: true, refresh: true });
        });
        el('search-form').addEventListener('submit', event => {
            event.preventDefault();
            if (saving) return;
            // Cursor bindings follow the submitted search, never editable drafts.
            submittedSearch = { q: el('query').value.trim(), filter: el('search-filter').value };
            searchMode = true;
            resetDetail();
            loadPage({ restart: true });
        });
        el('back').addEventListener('click', () => {
            if (saving) return;
            searchMode = false;
            el('filter').value = 'attention';
            resetDetail();
            loadPage({ restart: true });
        });
        el('previous').addEventListener('click', () => {
            if (loading || saving || pageIndex === 0) return;
            pageIndex--;
            resetDetail();
            loadPage();
        });
        el('next').addEventListener('click', () => {
            if (loading || saving || !nextCursor) return;
            cursors[++pageIndex] = nextCursor;
            resetDetail();
            loadPage();
        });
        el('later').addEventListener('click', () => {
            if (saving) return;
            resetDetail();
            status('Closed without saving a decision. This task remains in the list.');
        });
        el('history-details').addEventListener('toggle', loadHistory);
        ['owner', 'due'].forEach(id => {
            ['input', 'change'].forEach(event => el(id).addEventListener(event, () => editedReviewMetadata.add(id)));
        });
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
        const name = project();
        if (saving && name === loadedProject) return;
        ++generation;
        saving = null;
        if (name !== loadedProject) {
            searchMode = false;
            submittedSearch = { q: '', filter: 'all' };
            el('filter').value = 'attention';
            el('query').value = '';
            el('search-filter').value = 'all';
            el('search').open = false;
        }
        loadedProject = name;
        resetDetail();
        ['attention', 'all', 'unverified'].forEach(key => text('count-' + key, '—'));
        el('refresh').disabled = false;
        await loadPage({ restart: true });
    }

    window.loadKnowledgePanel = loadKnowledgePanel;
    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', loadKnowledgePanel, { once: true });
    } else {
        loadKnowledgePanel();
    }
})();
