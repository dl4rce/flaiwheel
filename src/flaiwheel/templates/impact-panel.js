/* Parent: include impact-panel.html, serve this script locally and invoke
 * loadImpactPanel() on project changes. Uses api(method, '/impact…', body)
 * and currentProject. No credentials, actor claims or client timestamps in JSON.
 */
(() => {
    'use strict';
    const el = id => document.getElementById('impact-' + id);
    const project = () => typeof currentProject === 'string' ? currentProject : '';
    const say = (id, value) => { el(id).textContent = value; };
    let bound = false, generation = 0, loadedProject = '', busy = false, writing = false;
    const valid = (token, name) => token === generation && name === project();
    const number = value => new Intl.NumberFormat(undefined, { maximumFractionDigits: 3 }).format(value);
    function effortLabel(range) {
        if (range.low_minutes == null || range.high_minutes == null) return 'Not assessed yet';
        const hours = range.high_minutes >= 120;
        const format = value => new Intl.NumberFormat(undefined, { maximumFractionDigits: 1 }).format(value);
        const divisor = hours ? 60 : 1;
        return format(range.low_minutes / divisor) + '–' + format(range.high_minutes / divisor) + (hours ? ' h' : ' min');
    }
    const basis = counts => (counts?.human_confirmed || 0) + ' human-confirmed / ' + (counts?.agent_reported || 0) + ' agent-reported';
    function controls() {
        el('panel').setAttribute('aria-busy', String(busy || writing));
        el('assessment-fields').disabled = busy || writing || !loadedProject;
        const useful = el('assessment').value === 'useful';
        const assessed = el('assessment').value !== 'not_assessed';
        el('effort-choice').disabled = !assessed;
        for (const option of el('effort-choice').options) {
            option.disabled = !useful && !['', 'custom'].includes(option.value);
        }
        const custom = assessed && el('effort-choice').value === 'custom';
        ['effort-low', 'effort-high'].forEach(id => {
            el(id).disabled = !custom; el(id).required = custom;
            el(id).max = useful ? '10080' : '0';
        });
    }
    function render(data) {
        if (!data?.reuse?.coverage || !data?.effort_range || !data?.findings || !data?.activity || !data?.reported_duration) {
            throw new Error('Impact evidence unavailable.');
        }
        const r = data.reuse, f = data.findings, e = data.effort_range, d = data.reported_duration;
        say('reuse-value', r.status === 'assessed' ? number(r.useful_tasks) : 'Not assessed yet');
        say('reuse-coverage', r.coverage.label + '; distinct tasks.');
        say('findings-value', f.report_count ? number(f.reported_fixed) : 'No reports yet');
        say('findings-evidence', 'Reported counts, not regressions avoided. ' + f.unlinked_report_count + ' unlinked report(s).');
        say('effort-value', effortLabel(e));
        say('effort-coverage', e.coverage.label + '; ' + e.range_tasks + ' with an effort range. Not extrapolated.');
        say('basis', 'Usefulness: ' + basis(r.basis_counts) + '.');
        say('range-basis', 'Effort ranges: ' + basis(e.basis_counts) + '. Optional reported estimates, not measured savings.');
        say('activity', 'Operational activity: ' + data.activity.search_events + ' searches / ' + data.activity.search_hits + ' hits. Not time saved.');
        say('duration', 'Reported task duration difference: ' + (d.count ? number(d.difference_minutes) + ' minutes from ' + d.count + ' paired report(s).' : 'no paired reports.'));
    }
    function clear() {
        ['reuse-value', 'effort-value'].forEach(id => say(id, 'Not assessed yet'));
        say('findings-value', 'No reports yet');
        ['reuse-coverage', 'findings-evidence', 'effort-coverage', 'basis', 'range-basis', 'activity', 'duration'].forEach(id => say(id, ''));
    }
    async function load(afterWrite = false) {
        if (!el('panel')) return;
        bind();
        const name = project();
        // Same-project polling must not invalidate an in-flight feedback outcome.
        if (writing && name === loadedProject && !afterWrite) return;
        const token = ++generation;
        if (name !== loadedProject) { el('assessment-form').reset(); say('write-status', ''); }
        loadedProject = name; busy = true; clear(); controls();
        say('status', name ? 'Loading the last 30 days…' : 'Select a project to view impact.');
        try {
            if (!name) return;
            const data = await api('GET', '/impact?project=' + encodeURIComponent(name) + '&days=30');
            if (!valid(token, name)) return;
            if (!data || data.detail || data.project !== name) throw new Error('Impact evidence unavailable or unauthorized.');
            render(data); say('status', 'Last 30 days. Reported evidence, not causal ROI.');
        } catch (error) {
            if (valid(token, name)) say('status', 'Impact evidence unavailable. No savings inferred.');
        } finally { if (valid(token, name)) { busy = false; controls(); } }
    }
    async function submit(event) {
        event.preventDefault();
        if (busy || writing || !project()) return;
        const name = project(), token = generation;
        const body = { task_id: el('task-id').value.trim(), assessment: el('assessment').value };
        if (!body.task_id) { say('write-status', 'Enter a task or issue reference.'); return; }
        const choice = el('effort-choice').value;
        if (body.assessment !== 'not_assessed' && choice) {
            if (choice === 'custom') {
                const low = el('effort-low').value, high = el('effort-high').value;
                body.effort_low_minutes = Number(low); body.effort_high_minutes = Number(high);
                if (!low || !high || !Number.isFinite(body.effort_low_minutes) || !Number.isFinite(body.effort_high_minutes)
                    || body.effort_low_minutes < 0 || body.effort_high_minutes > 10080
                    || body.effort_low_minutes > body.effort_high_minutes
                    || (body.assessment === 'not_useful' && body.effort_high_minutes !== 0)) {
                    say('write-status', 'Enter a valid low–high minute range. Not useful accepts only 0–0.'); return;
                }
            } else body.scenario = choice;
        }
        writing = true; controls(); say('write-status', 'Saving task feedback…');
        try {
            const suffix = el('basis-choice').value === 'human' ? '/human' : '';
            const data = await api('POST', '/impact/assessments' + suffix + '?project=' + encodeURIComponent(name), body);
            if (!valid(token, name)) return;
            if (!data || data.persisted !== true || data.project !== name) throw new Error('unconfirmed');
            say('write-status', 'Saved. This replaces any earlier assessment for this task.');
            await load(true);
        } catch (error) {
            if (valid(token, name)) say('write-status', 'Feedback not confirmed. Human confirmation requires administrator authentication. Refresh to check; retrying the same task never adds another task.');
        } finally { writing = false; controls(); }
    }
    function bind() {
        if (bound) return;
        bound = true;
        el('assessment-form').addEventListener('submit', submit);
        el('assessment').addEventListener('change', () => {
            el('effort-choice').value = ''; el('effort-low').value = ''; el('effort-high').value = ''; controls();
        });
        el('effort-choice').addEventListener('change', controls);
    }
    window.loadImpactPanel = () => load();
})();
