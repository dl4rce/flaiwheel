"""Task-focused panel contracts and asynchronous project changes, using Node only."""
import json
from pathlib import Path
import shutil
import subprocess

from bs4 import BeautifulSoup
import pytest


TEMPLATES = Path(__file__).parents[1] / "src/flaiwheel/templates"


def test_progressive_disclosure_plain_decisions_and_default_attention():
    soup = BeautifulSoup((TEMPLATES / "knowledge-panel.html").read_text(), "html.parser")
    assert soup.find(id="knowledge-filter").find("option")["value"] == "attention"
    for id in ("search", "full-text", "advanced", "history-details", "review-options"):
        details = soup.find(id="knowledge-" + id)
        assert details.name == "details" and not details.has_attr("open")
    buttons = soup.find(id="knowledge-review-form").find_all("button")
    assert [button.get_text() for button in buttons] == ["Still correct", "No longer valid", "Needs review", "Later"]
    assert buttons[-1]["type"] == "button"
    assert soup.find(id="knowledge-revision").find_parent("details", id="knowledge-advanced")
    assert soup.find(id="knowledge-excerpt").find_parent("details") is None


NODE_HARNESS = r"""
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const nodes = {};
class Node {
    constructor(tag='div') { this.tagName=tag; this.children=[]; this.listeners={}; this.value=''; this.hidden=false; this.disabled=false; this.open=false; this.textContent=''; }
    appendChild(child) { this.children.push(child); return child; }
    replaceChildren(...children) { this.children=children; this.textContent=''; }
    setAttribute(name,value) { this[name]=value; }
    addEventListener(name,fn) { this.listeners[name]=fn; }
    focus() {}
    reset() { for (const id of ['reason','replacement','owner','due']) nodes['knowledge-'+id].value=''; }
    reportValidity() { return true; }
    fire(name,extra={}) { return this.listeners[name]?.({preventDefault(){}, ...extra}); }
}
const html=fs.readFileSync(HTML,'utf8');
for(const match of html.matchAll(/id="([^"]+)"/g)) nodes[match[1]]=new Node();
nodes['knowledge-filter'].value='attention'; nodes['knowledge-search-filter'].value='all';
const document={readyState:'loading',getElementById:id=>nodes[id],createElement:tag=>new Node(tag),addEventListener(){}};
const pending=[];
const context={document,window:{},currentProject:'one',URLSearchParams,Date,console,fetch:(url,opts)=>new Promise(resolve=>pending.push({url,opts,resolve}))};
vm.createContext(context); vm.runInContext(fs.readFileSync(JS,'utf8'),context);
const node=id=>nodes['knowledge-'+id];
const settle=async()=>{for(let i=0;i<8;i++) await Promise.resolve();};
const reply=(req,data,status=200)=>req.resolve({ok:status<400,status,json:async()=>data});
const items=(n,prefix='doc')=>Array.from({length:n},(_,i)=>({path:prefix+i+'.md',title:'Title '+i,reason:'Review requested',next_action:'Check source'}));
const page=(rows,total=1000,next='next')=>({items:rows,counts:{all:1000,unverified:970,attention:30},total,next_cursor:next});
const detail=(path,rev='a')=>({document:{path,revision:rev.repeat(64),review_heads:['b'.repeat(32)],content:'---\nid: hidden-frontmatter\n---\n# Source\n<script>plain</script>\n'+('Fact '.repeat(500)),lifecycle:'active',verification:'needs_review',reasons:['Please check'],warnings:[],proposals:[{at:'today',reason:'Question',evidence:'Source evidence',revision:rev.repeat(64)}]}});
"""


def run_node(body):
    if not shutil.which("node"):
        pytest.skip("Node unavailable")
    script = NODE_HARNESS.replace("HTML", json.dumps(str(TEMPLATES / "knowledge-panel.html")))
    script = script.replace("JS", json.dumps(str(TEMPLATES / "knowledge-panel.js")))
    result = subprocess.run(["node", "-e", script + "\n(async()=>{" + body + "})().catch(error=>{console.error(error);process.exit(1)});"],
                            capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


def test_default_server_paging_bounded_dom_detail_and_later_no_write():
    run_node(r"""
const loaded=context.window.loadKnowledgePanel();
assert.equal(pending.length,1);
assert.match(pending[0].url,/\/catalog\?/);
assert.equal(new URLSearchParams(pending[0].url.split('?')[1]).get('filter'),'attention');
assert.equal(new URLSearchParams(pending[0].url.split('?')[1]).get('limit'),'25');
reply(pending.shift(),page(items(1000))); await loaded;
assert.equal(node('documents').children.length,25);
assert.equal(node('search').open,false);
assert.equal(pending.length,0);
node('next').fire('click'); assert.match(pending[0].url,/cursor=next/);
reply(pending.shift(),page(items(5,'last'),30,null)); await settle();
assert.equal(node('documents').children.length,5);
assert.equal(node('previous').disabled,false);
node('documents').children[0].children[0].children[0].fire('click');
assert.match(pending[0].url,/\/document\?/);
reply(pending.shift(),detail('last0.md')); await settle();
assert.equal(node('detail').hidden,false);
assert.equal(node('full-text').open,false);
assert.equal(node('advanced').open,false);
assert.equal(node('history-details').open,false);
assert.match(node('excerpt').textContent,/# Source/);
assert.doesNotMatch(node('excerpt').textContent,/hidden-frontmatter/);
assert.match(node('content').textContent,/<script>plain<\/script>/);
assert.equal(pending.length,0); // History is not fetched on selection.
node('history-details').open=true; node('history-details').fire('toggle');
assert.match(pending[0].url,/\/history\?/);
reply(pending.shift(),{events:[],warnings:[]}); await settle();
node('later').fire('click');
assert.equal(node('detail').hidden,true);
assert.equal(pending.length,0); // Later has no persistence endpoint.
node('documents').children[0].children[0].children[0].fire('click');
reply(pending.shift(),detail('last0.md')); await settle();
node('refresh').fire('click');
assert.equal(node('detail').hidden,true); // Refresh drops the old authoritative detail.
assert.match(pending[0].url,/refresh=true/);
reply(pending.shift(),page(items(1),1,null)); await settle();
""")


def test_project_list_detail_and_save_races_never_render_or_unlock_old_project():
    run_node(r"""
const oldLoad=context.window.loadKnowledgePanel(); const old=pending.shift();
context.currentProject='two'; const newLoad=context.window.loadKnowledgePanel();
reply(pending.shift(),page(items(1,'two'),1,null)); await newLoad;
reply(old,page(items(4,'one'),4,null)); await oldLoad;
assert.equal(node('documents').children.length,1);
assert.equal(node('documents').children[0].children[0].children[0]['aria-label'],'Inspect two0.md');
node('documents').children[0].children[0].children[0].fire('click'); const oldDetail=pending.shift();
context.currentProject='one'; const reload=context.window.loadKnowledgePanel();
reply(pending.shift(),page(items(1,'one'),1,null)); await reload;
reply(oldDetail,detail('two0.md')); await settle(); assert.equal(node('detail').hidden,true);
node('documents').children[0].children[0].children[0].fire('click');
reply(pending.shift(),detail('one0.md')); await settle();
node('reason').value='Checked exact source';
const saving=node('review-form').fire('submit',{submitter:{value:'verify'}});
const oldSave=pending.shift(); const body=JSON.parse(oldSave.opts.body);
assert.equal(body.expected_revision,'a'.repeat(64));
assert.deepEqual(body.expected_review_heads,['b'.repeat(32)]);
context.currentProject='two'; const switchLoad=context.window.loadKnowledgePanel();
reply(pending.shift(),page(items(1,'two'),1,null)); await switchLoad;
node('documents').children[0].children[0].children[0].fire('click');
reply(pending.shift(),detail('two0.md','c')); await settle();
node('reason').value='New project review';
const newSavePromise=node('review-form').fire('submit',{submitter:{value:'needs_review'}});
const newSave=pending.shift(); assert.equal(node('review-fields').disabled,true);
reply(oldSave,{persisted:true,push:{status:'ok'}}); await saving;
assert.equal(node('review-fields').disabled,true); // Old finally cannot unlock new save.
assert.equal(node('path').textContent,'two0.md');
reply(newSave,{detail:'Forbidden'},403); await newSavePromise;
assert.equal(node('review-fields').disabled,false);
assert.equal(pending.length,0);
""")


def test_review_preserves_collapsed_metadata_exact_due_and_allows_explicit_clear():
    run_node(r"""
const loaded=context.window.loadKnowledgePanel(); reply(pending.shift(),page(items(1),1,null)); await loaded;
node('documents').children[0].children[0].children[0].fire('click');
const original=detail('doc0.md');
original.document.owner='docs-team';
original.document.review_due_at='2027-01-15T12:34:56.123456+05:30';
reply(pending.shift(),original); await settle();
assert.equal(node('review-options').open,false);
assert.equal(node('owner').value,'docs-team');
const date=new Date(original.document.review_due_at);
const pad=value=>String(value).padStart(2,'0');
const local=date.getFullYear()+'-'+pad(date.getMonth()+1)+'-'+pad(date.getDate())+'T'+pad(date.getHours())+':'+pad(date.getMinutes());
assert.equal(node('due').value,local);
node('reason').value='Still correct after checking the source';
let saving=node('review-form').fire('submit',{submitter:{value:'verify'}});
let request=pending.shift(); let body=JSON.parse(request.opts.body);
assert.equal(body.owner,'docs-team');
assert.equal(body.due,original.document.review_due_at); // Preserve offset, seconds and submillisecond precision.
reply(request,{detail:'Forbidden'},403); await saving;
node('review-options').open=true;
node('owner').value=''; node('owner').fire('input');
node('due').value=''; node('due').fire('input');
saving=node('review-form').fire('submit',{submitter:{value:'verify'}});
request=pending.shift(); body=JSON.parse(request.opts.body);
assert.equal(body.owner,null); assert.equal(body.due,null);
reply(request,{detail:'Forbidden'},403); await saving;
node('owner').value='new-team'; node('owner').fire('input');
node('due').value='2027-02-20T09:10'; node('due').fire('input');
saving=node('review-form').fire('submit',{submitter:{value:'verify'}});
request=pending.shift(); body=JSON.parse(request.opts.body);
assert.equal(body.owner,'new-team'); assert.equal(body.due,new Date('2027-02-20T09:10').toISOString());
reply(request,{detail:'Forbidden'},403); await saving;
node('later').fire('click');
node('documents').children[0].children[0].children[0].fire('click');
reply(pending.shift(),detail('doc0.md')); await settle();
assert.equal(node('owner').value,''); assert.equal(node('due').value,'');
""")


def test_search_paging_uses_submitted_query_and_filter_until_explicit_search():
    run_node(r"""
const loaded=context.window.loadKnowledgePanel(); reply(pending.shift(),page([],0,null)); await loaded;
node('query').value='  original source  '; node('search-filter').value='all';
node('search-form').fire('submit');
let query=new URLSearchParams(pending[0].url.split('?')[1]);
assert.equal(query.get('q'),'original source'); assert.equal(query.get('filter'),'all');
assert.equal(query.has('cursor'),false);
reply(pending.shift(),page(items(25,'original'),60,'original-next')); await settle();
node('query').value='edited draft'; node('search-filter').value='unverified';
assert.equal(pending.length,0);
node('next').fire('click');
query=new URLSearchParams(pending[0].url.split('?')[1]);
assert.equal(query.get('q'),'original source'); assert.equal(query.get('filter'),'all');
assert.equal(query.get('cursor'),'original-next');
reply(pending.shift(),page(items(25,'original-page-two'),60,'original-third')); await settle();
assert.equal(node('documents').children.length,25);
assert.equal(node('page').textContent,'26–50 of 60');
node('previous').fire('click');
query=new URLSearchParams(pending[0].url.split('?')[1]);
assert.equal(query.get('q'),'original source'); assert.equal(query.get('filter'),'all');
assert.equal(query.has('cursor'),false);
reply(pending.shift(),page(items(25,'original'),60,'original-next')); await settle();
node('next').fire('click');
reply(pending.shift(),page(items(25,'original-page-two'),60,'original-third')); await settle();
node('search-form').fire('submit');
query=new URLSearchParams(pending[0].url.split('?')[1]);
assert.equal(query.get('q'),'edited draft'); assert.equal(query.get('filter'),'unverified');
assert.equal(query.has('cursor'),false);
reply(pending.shift(),page(items(25,'submitted-draft'),30,'draft-next')); await settle();
assert.equal(node('previous').disabled,true);
node('next').fire('click');
query=new URLSearchParams(pending[0].url.split('?')[1]);
assert.equal(query.get('q'),'edited draft'); assert.equal(query.get('filter'),'unverified');
assert.equal(query.get('cursor'),'draft-next');
reply(pending.shift(),page(items(5,'submitted-draft-last'),30,null)); await settle();
node('filter').value='overdue'; node('filter').fire('change');
query=new URLSearchParams(pending[0].url.split('?')[1]);
assert.equal(query.get('q'),''); assert.equal(query.get('filter'),'overdue');
assert.equal(query.has('cursor'),false);
reply(pending.shift(),page([],0,null)); await settle();
""")


def test_search_is_on_demand_and_stale_cursor_restarts_without_appending():
    run_node(r"""
const loaded=context.window.loadKnowledgePanel(); reply(pending.shift(),page(items(25),30)); await loaded;
node('search').open=true; assert.equal(pending.length,0);
node('query').value='source'; node('search-form').fire('submit');
assert.match(pending[0].url,/filter=all/); assert.match(pending[0].url,/q=source/);
reply(pending.shift(),page(items(25,'search'),30)); await settle();
node('next').fire('click'); const cursorRequest=pending.shift();
reply(cursorRequest,{detail:'Catalog changed'},409); await settle();
assert.equal(pending.length,1); assert.doesNotMatch(pending[0].url,/cursor=/);
reply(pending.shift(),page(items(2,'fresh'),2,null)); await settle();
assert.equal(node('documents').children.length,2); assert.equal(node('previous').disabled,true);
node('back').fire('click'); assert.match(pending[0].url,/filter=attention/);
reply(pending.shift(),page([],0,null)); await settle();
assert.match(node('documents').children[0].children[0].textContent,/Nothing needs attention/);
""")
