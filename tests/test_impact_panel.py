"""Exercise the isolated impact client without a browser dependency."""
import shutil
import subprocess
from pathlib import Path

import pytest
from bs4 import BeautifulSoup


TEMPLATES = Path(__file__).parents[1] / "src/flaiwheel/templates"


def test_impact_panel_is_compact_accessible_and_has_neutral_defaults():
    panel = BeautifulSoup((TEMPLATES / "impact-panel.html").read_text(), "html.parser")
    assert len(panel.select(".summary-grid .impact-metric")) == 3
    assert [card.h3.text for card in panel.select(".impact-metric")] == [
        "Useful knowledge reused", "Findings fixed before merge", "Estimated effort avoided"]
    assert all(not detail.has_attr("open") for detail in panel.select("details"))
    assert panel.select_one("#impact-assessment option")["value"] == "not_assessed"
    assert panel.select_one("#impact-effort-choice option")["value"] == ""
    for label in panel.select("label[for]"):
        assert panel.find(id=label["for"]) is not None
    assert "NOT benchmarks" in panel.text


def test_client_unknowns_ranges_corrections_and_project_switch_stale_responses():
    if not shutil.which("node"):
        pytest.skip("Node.js unavailable")
    script = r"""
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const html = fs.readFileSync(process.argv[1] + '/impact-panel.html', 'utf8');
const elements = new Map();
for (const match of html.matchAll(/id="(impact-[^"]+)"/g)) {
    elements.set(match[1], {value:'',textContent:'',disabled:false,required:false,options:[],handlers:{},
        setAttribute(){},addEventListener(name, fn){this.handlers[name]=fn;},reset(){}});
}
const el = id => elements.get('impact-' + id);
el('assessment').value = 'not_assessed';
el('basis-choice').value = 'human';
el('effort-choice').options = ['', 'custom', 'lookup', 'context', 'solution', 'debug'].map(value => ({value}));
function evidence(name, useful = null) {
    return {project:name, reuse:{status:useful === null ? 'not_assessed':'assessed', useful_tasks:useful,
        coverage:{label:useful === null?'0 of 1 assessed':'1 of 1 assessed'},basis_counts:{human_confirmed:1}},
        findings:{report_count:0,unlinked_report_count:0},
        effort_range:{low_hours:null,high_hours:null,range_tasks:0,coverage:{label:'0 of 1 assessed'}},
        reported_duration:{count:0}, activity:{search_events:7,search_hits:6}};
}
const calls = [];
let handler = async () => evidence('one');
const context = {window:{},document:{getElementById:id=>elements.get(id)},currentProject:'one',Intl,URLSearchParams,
    api:async (...args)=>{calls.push(args);return await handler(...args);}};
vm.createContext(context);
vm.runInContext(fs.readFileSync(process.argv[1] + '/impact-panel.js','utf8'), context);
const submit = () => el('assessment-form').handlers.submit({preventDefault(){}});
(async () => {
    await context.window.loadImpactPanel();
    assert.equal(el('reuse-value').textContent,'Not assessed yet');
    assert.equal(el('effort-value').textContent,'Not assessed yet');
    assert.equal(el('effort-choice').value,'');
    assert.match(el('activity').textContent,/7 searches/);
    for (const [low,high,label] of [[15,60,'15–60 min'],[120,300,'2–5 h'],[200,450,'3.3–7.5 h'],[0,0,'0–0 min'],[null,null,'Not assessed yet']]) {
        handler = async()=>{
            const data = evidence('one');
            data.effort_range.low_minutes=low; data.effort_range.high_minutes=high;
            return data;
        };
        await context.window.loadImpactPanel();
        assert.equal(el('effort-value').textContent,label);
    }
    el('task-id').value='BUG-123'; el('assessment').value='useful';
    handler = async(method,path,body) => method==='POST'
        ? {persisted:true,project:'one'} : evidence('one',1);
    await submit();
    const write = calls.find(call=>call[0]==='POST');
    assert.match(write[1],/^\/impact\/assessments\/human\?/);
    assert.deepEqual(JSON.parse(JSON.stringify(write[2])),{task_id:'BUG-123',assessment:'useful'});
    assert.equal(el('effort-value').textContent,'Not assessed yet');
    el('effort-choice').value='context'; el('basis-choice').value='agent';
    await submit();
    const second = calls.filter(call=>call[0]==='POST')[1];
    assert.match(second[1],/^\/impact\/assessments\?/);
    assert.equal(second[2].scenario,'context');
    assert.equal(second[2].basis,undefined);
    assert.equal(second[2].timestamp,undefined);
    let release;
    handler = async()=>new Promise(resolve=>{release=resolve;});
    const stale = context.window.loadImpactPanel();
    context.currentProject='two';
    handler = async()=>evidence('two',2);
    await context.window.loadImpactPanel();
    release(evidence('one',999)); await stale;
    assert.equal(el('reuse-value').textContent,'2');
    context.currentProject='three';
    handler=async()=>{throw new Error('private-error');};
    await context.window.loadImpactPanel();
    assert.equal(el('reuse-value').textContent,'Not assessed yet');
    assert.equal(el('status').textContent,'Impact evidence unavailable. No savings inferred.');
})().catch(error=>{console.error(error);process.exitCode=1;});
"""
    subprocess.run(["node", "-e", script, str(TEMPLATES)], check=True, capture_output=True, text=True)


@pytest.mark.parametrize("outcome", ["success", "failure"])
@pytest.mark.parametrize("switch_project", [False, True])
def test_client_poll_during_delayed_feedback_preserves_outcome_and_form(outcome, switch_project):
    if not shutil.which("node"):
        pytest.skip("Node.js unavailable")
    script = r"""
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const elements = new Map();
const html = fs.readFileSync(process.argv[1] + '/impact-panel.html', 'utf8');
for (const match of html.matchAll(/id="(impact-[^"]+)"/g)) {
    elements.set(match[1], {value:'',textContent:'',disabled:false,options:[],handlers:{},
        setAttribute(){},addEventListener(name,fn){this.handlers[name]=fn;}});
}
const el = id => elements.get('impact-' + id);
const fields = ['task-id','assessment','effort-choice','effort-low','effort-high','basis-choice'];
let resets = 0;
el('assessment-form').reset = () => {
    resets++;
    fields.forEach(id=>{el(id).value='';});
    el('assessment').value='not_assessed'; el('basis-choice').value='human';
};
el('effort-choice').options = ['', 'custom', 'lookup', 'context', 'solution', 'debug'].map(value=>({value}));
function evidence(name) {
    return {project:name, reuse:{status:'not_assessed',coverage:{label:'0 of 1 assessed'}},
        findings:{report_count:0,unlinked_report_count:0},
        effort_range:{low_hours:null,high_hours:null,range_tasks:0,coverage:{label:'0 of 1 assessed'}},
        reported_duration:{count:0},activity:{search_events:1,search_hits:1}};
}
let resolvePost, rejectPost;
const calls = [];
const context = {window:{},document:{getElementById:id=>elements.get(id)},currentProject:'one',Intl,
    api:async(method,path,body)=>{
        calls.push({method,path,body});
        if(method==='POST') return await new Promise((resolve,reject)=>{resolvePost=resolve;rejectPost=reject;});
        return evidence(new URLSearchParams(path.split('?')[1]).get('project'));
    }};
vm.createContext(context);
vm.runInContext(fs.readFileSync(process.argv[1] + '/impact-panel.js','utf8'),context);
const submit = () => el('assessment-form').handlers.submit({preventDefault(){}});
const draft = ['BUG-123','useful','custom','5','20','agent'];
(async()=>{
    await context.window.loadImpactPanel();
    fields.forEach((id,index)=>{el(id).value=draft[index];});
    await context.window.loadImpactPanel();
    assert.deepEqual(fields.map(id=>el(id).value),draft);
    assert.equal(resets,1,'ordinary refresh must preserve the feedback draft');
    const pending = submit();
    assert.equal(el('write-status').textContent,'Saving task feedback…');
    await context.window.loadImpactPanel();
    await context.window.loadImpactPanel();
    const switching = process.argv[3] === 'true';
    if(switching) {
        context.currentProject='two';
        await context.window.loadImpactPanel();
        assert.equal(el('write-status').textContent,'');
        el('task-id').value='BUG-456';
    }
    if(process.argv[2]==='success') resolvePost({persisted:true,project:'one'});
    else rejectPost(new Error('private-error'));
    await pending;
    assert.equal(el('assessment-fields').disabled,false,'write state must always clear');
    if(switching) {
        assert.equal(el('write-status').textContent,'','old project outcome must not alter current UI');
        assert.equal(el('task-id').value,'BUG-456');
        assert.equal(resets,2);
        const next = submit();
        assert.equal(calls.filter(call=>call.method==='POST').length,2,'new project must not stay write-locked');
        resolvePost({persisted:true,project:'two'}); await next;
        assert.match(el('write-status').textContent,/^Saved\./);
    } else {
        assert.match(el('write-status').textContent,process.argv[2]==='success'?/^Saved\./:/^Feedback not confirmed\./);
        assert.deepEqual(fields.map(id=>el(id).value),draft);
        assert.equal(resets,1);
        await context.window.loadImpactPanel();
        assert.deepEqual(fields.map(id=>el(id).value),draft);
        assert.equal(resets,1);
    }
})().catch(error=>{console.error(error);process.exitCode=1;});
"""
    subprocess.run(["node", "-e", script, str(TEMPLATES), outcome, str(switch_project).lower()],
                   check=True, capture_output=True, text=True)
