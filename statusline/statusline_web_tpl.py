#!/usr/bin/env python3
"""Self-contained 60-FPS SVG + CSS Interactive Statusline & Pipeline Studio HTML template."""
from __future__ import annotations

import json
from typing import Dict, Union

import statusline_prefs

JsonMap = Dict[str, Union[None, bool, int, float, str, list, dict]]

_CSS = """
:root{--bg:#0b0f17;--card:#121826;--fg:#e6edf7;--mut:#8b9bb4;--bd:#223049;--acc:#38bdf8;--ok:#34d399;--run:#fbbf24;--err:#f87171}
[data-theme=light]{--bg:#f4f7fb;--card:#ffffff;--fg:#0f172a;--mut:#475569;--bd:#cbd5e1;--acc:#0284c7;--ok:#059669;--run:#d97706;--err:#dc2626}
*{box-sizing:border-box}body{margin:0;font-family:ui-sans-serif,system-ui,-apple-system,sans-serif;background:var(--bg);color:var(--fg);padding:16px}
.top{display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap;margin-bottom:12px}
.card{background:var(--card);border:1px solid var(--bd);border-radius:12px;padding:14px;margin-bottom:12px}
pre{margin:0;font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:12.5px;line-height:1.45;white-space:pre-wrap;overflow-x:auto}
.row{display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin:6px 0}
.pill{border:1px solid var(--bd);background:transparent;color:var(--fg);padding:4px 10px;border-radius:999px;cursor:pointer;font-size:12px;transition:transform .15s,border-color .15s}
.pill:hover{border-color:var(--acc);transform:translateY(-1px)}.pill.on{background:var(--acc);color:#06121f;border-color:var(--acc);font-weight:600}
.grid{display:grid;grid-template-columns:1fr 320px;gap:12px}@media(max-width:900px){.grid{grid-template-columns:1fr}}
.node{cursor:pointer;transition:transform .18s}.node:hover{transform:translateY(-2px)}
@keyframes flowDash{to{stroke-dashoffset:-24}}@keyframes pulseRing{0%,100%{opacity:.95}50%{opacity:.45}}
@keyframes shimmerSweep{0%{transform:translateX(-100%)}100%{transform:translateX(100%)}}
.edge-run{stroke-dasharray:6 6;animation:flowDash .8s linear infinite}.ring-run{animation:pulseRing 1.4s ease-in-out infinite}
@media(prefers-reduced-motion:reduce){.edge-run,.ring-run{animation:none}}
.lbl{font-size:11px;color:var(--mut);text-transform:uppercase;letter-spacing:.05em}
"""

_JS = """
const INIT=__INIT__;let S=INIT.state,SEL=null;
function esc(x){return String(x??'').replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]))}
function wavesOf(nodes){
  const ent=Object.entries(nodes||{});const memo={},vis=new Set();
  const hasW=ent.some(([,v])=>Number.isInteger(v&&v.wave));
  function dep(id){if(memo[id])return memo[id];if(vis.has(id)||!nodes[id])return 1;vis.add(id);
    const ds=(nodes[id].deps||[]).filter(d=>nodes[d]&&d!==id);const w=ds.length?1+Math.max(...ds.map(dep)):1;vis.delete(id);return memo[id]=w;}
  const g={};for(const [id,v] of ent){const w=hasW?(v.wave||1):dep(id);(g[w]=g[w]||[]).push([id,v]);}
  return Object.keys(g).map(Number).sort((a,b)=>a-b).map(w=>[w,g[w]]);
}
async function act(payload,cliHint){
  if(!INIT.live){document.getElementById('cmd').textContent=cliHint||'Run: agy-omo sl';return;}
  const r=await fetch('/api/action',{method:'POST',headers:{'Content-Type':'application/json','X-SL-Token':INIT.token},body:JSON.stringify(payload)});
  if(r.ok){S=await r.json();draw();}
}
function pillGrp(el,label,vals,cur,fn){
  const d=document.createElement('div');d.className='row';d.innerHTML='<span class="lbl">'+label+'</span>';
  vals.forEach(v=>{const b=document.createElement('button');b.className='pill'+(cur===v?' on':'');b.textContent=v;b.onclick=()=>fn(v);d.appendChild(b);});
  el.appendChild(d);
}
function drawGraph(){
  const svg=document.getElementById('dagSvg'),dags=S.dags||[],wfs=S.workflows||[],lanes=S.hc_lanes||[];
  const foc=S.focus||{},colW=195,rowH=72,pad=18;let html='',yOff=16,maxW=640;
  dags.forEach(d=>{
    const ws=wavesOf(d.nodes||{}),pos={};let maxR=1;ws.forEach(([,arr])=>maxR=Math.max(maxR,arr.length));
    maxW=Math.max(maxW,ws.length*colW+40);
    html+=`<text x="14" y="${yOff+12}" fill="var(--fg)" font-size="13" font-weight="600">DAG: ${esc(d.name)} (${esc(d.status)})</text>`;
    const gy=yOff+24;
    ws.forEach(([,arr],wi)=>arr.forEach(([nid],ri)=>{pos[nid]={x:pad+wi*colW,y:gy+ri*rowH};}));
    ws.forEach(([,arr])=>arr.forEach(([nid,v])=>(v.deps||[]).forEach(dep=>{
      const a=pos[dep],b=pos[nid];if(!a||!b)return;
      const x1=a.x+156,y1=a.y+26,x2=b.x,y2=b.y+26,mx=(x1+x2)/2;
      const run=v.status==='running'||(d.nodes[dep]&&d.nodes[dep].status==='completed'&&v.status==='pending');
      const col=v.status==='failed'?'var(--err)':(v.status==='completed'?'var(--ok)':(run?'var(--acc)':'var(--bd)'));
      html+=`<path d="M${x1},${y1} C${mx},${y1} ${mx},${y2} ${x2},${y2}" fill="none" stroke="${col}" stroke-width="2" class="${run?'edge-run':''}"/>`;
    })));
    ws.forEach(([w,arr])=>arr.forEach(([nid,v])=>{
      const p=pos[nid],st=v.status||'pending',isF=foc.dag===d.key&&foc.node===nid;
      const col=st==='failed'?'var(--err)':(st==='completed'?'var(--ok)':(st==='running'?'var(--run)':'var(--bd)'));
      html+=`<g class="node ${st==='running'?'ring-run':''}" onclick="pick('${esc(d.key)}','${esc(nid)}','${esc(d.path)}')"><rect x="${p.x}" y="${p.y}" width="156" height="52" rx="8" fill="var(--bg)" stroke="${isF?'var(--acc)':col}" stroke-width="${isF?2.5:1.5}"/><text x="${p.x+10}" y="${p.y+20}" fill="var(--fg)" font-size="12" font-weight="600">${isF?'★ ':''}${esc(nid)}${v.cached?' ⚡':''}</text><text x="${p.x+10}" y="${p.y+38}" fill="var(--mut)" font-size="11">W${w} · ${esc(v.mode&&v.mode!=='agent'?v.mode:(v.route||st))}</text></g>`;
    })));
    yOff=gy+maxR*rowH+18;
  });
  wfs.forEach(w=>{
    html+=`<text x="14" y="${yOff+14}" fill="var(--acc)" font-size="12">WF: ${esc(w.name)} (${(w.phases||[]).map(esc).join(' → ')})</text>`;yOff+=28;
  });
  lanes.forEach(l=>{
    html+=`<text x="14" y="${yOff+14}" fill="var(--mut)" font-size="12">HC: ${esc(l.lane_id)} · ${esc(l.model||l.template)} · ${esc(l.status)}</text>`;yOff+=24;
  });
  if(!dags.length&&!wfs.length&&!lanes.length)html='<text x="18" y="42" fill="var(--mut)" font-size="13">No active DAGs, workflows, or hc lanes in workspace.</text>';
  svg.setAttribute('viewBox',`0 0 ${maxW} ${Math.max(140,yOff+16)}`);svg.innerHTML=html;
}
function pick(dag,node,path){
  const d=(S.dags||[]).find(x=>x.key===dag),v=(d&&d.nodes&&d.nodes[node])||{};SEL={dag,node,path,v};
  document.getElementById('insp').innerHTML=`<div><b>${esc(dag)}:${esc(node)}</b></div><div class="lbl" style="margin-top:6px">Status: ${esc(v.status)} · Route: ${esc(v.route||'-')} · Model: ${esc(v.model||'-')}</div><div class="lbl" style="margin-top:4px">Deps: ${esc((v.deps||[]).join(', ')||'none')}</div><pre style="margin-top:8px">${esc(v.error||v.result||'(no output yet)')}</pre><div class="row" style="margin-top:10px"><button class="pill on" onclick="act({action:'focus',target:'${esc(dag)}:${esc(node)}'},'agy-omo sl focus ${esc(dag)}:${esc(node)}')">Pin Focus</button><button class="pill" onclick="act({action:'invalidate_node',path:'${esc(path)}',node:'${esc(node)}'},'agy-omo dag invalidate --key ${esc(dag)} --nodes ${esc(node)}')">Retry Node</button></div>`;
}
function draw(){
  document.getElementById('preview').textContent=S.preview||'(empty)';
  const p=S.prefs||{},ctrl=document.getElementById('ctrl');ctrl.innerHTML='';
  pillGrp(ctrl,'Pipeline',['flow','graph','compact','tree','off'],p.pipeline_style,v=>act({action:'pipeline',value:v},'agy-omo sl pipeline '+v));
  pillGrp(ctrl,'Animation',['smooth','minimal','off'],p.anim_style,v=>act({action:'anim',value:v},'agy-omo sl anim '+v));
  pillGrp(ctrl,'Quota',['bars','compact','detail','off'],p.quota_mode,v=>act({action:'set_pref',key:'quota_mode',value:v},'agy-omo sl mode '+v));
  pillGrp(ctrl,'Window',['weekly','all','5h'],p.quota_window,v=>act({action:'set_pref',key:'quota_window',value:v},'agy-omo sl window '+v));
  const tr=document.createElement('div');tr.className='row';tr.innerHTML='<span class="lbl">Layers</span>';
  ['account','state','vcs','topology','ctx','tok','omo','mem'].forEach(k=>{
    const f='show_'+k,b=document.createElement('button');b.className='pill'+(p[f]?' on':'');b.textContent=k;
    b.onclick=()=>act({action:'set_pref',key:f,value:!p[f]},'agy-omo sl toggle '+k);tr.appendChild(b);
  });
  ctrl.appendChild(tr);drawGraph();
}
function toggleTheme(){const r=document.documentElement;r.dataset.theme=r.dataset.theme==='light'?'dark':'light';}
draw();if(INIT.live)setInterval(async()=>{const r=await fetch('/api/state');if(r.ok){S=await r.json();draw();}},1000);
"""


def render_studio_html(state: JsonMap, live_mode: bool = False, api_token: str = "") -> str:
    """Render self-contained HTML5/SVG Statusline & Pipeline Graph Studio."""
    clean_state = dict(state)
    clean_state["preview"] = statusline_prefs.strip_ansi(str(state.get("preview") or ""))
    init_json = json.dumps({"state": clean_state, "live": bool(live_mode), "token": api_token}, ensure_ascii=False).replace("</", "<\\/")
    badge = "LIVE SYNC (127.0.0.1)" if live_mode else "OFFLINE SNAPSHOT"
    js_body = _JS.replace("__INIT__", init_json)
    return (
        "<!doctype html><html lang='en' data-theme='dark'><head><meta charset='utf-8'/>"
        "<meta name='viewport' content='width=device-width,initial-scale=1'/>"
        "<title>Antigravity Statusline &amp; Pipeline Studio</title>"
        f"<style>{_CSS}</style></head><body>"
        "<div class='top'><div><b>Antigravity Statusline &amp; Pipeline Studio</b> "
        f"<span class='pill on'>{badge}</span></div><div class='row'>"
        "<button class='pill' onclick=\"act({action:'clear_focus'},'agy-omo sl focus clear')\">Clear Focus</button>"
        "<button class='pill' onclick=\"act({action:'refresh'},'agy-omo sl refresh')\">Refresh</button>"
        "<button class='pill' onclick='toggleTheme()'>Theme</button></div></div>"
        "<div class='card'><div class='lbl'>Live Statusline Preview</div><pre id='preview'></pre>"
        "<div id='cmd' class='lbl' style='margin-top:8px'></div></div>"
        "<div class='card' id='ctrl'></div>"
        "<div class='grid'><div class='card'><div class='lbl'>Pipeline &amp; Workflow Graph</div>"
        "<svg id='dagSvg' width='100%' style='min-height:180px'></svg></div>"
        "<div class='card'><div class='lbl'>Node Inspector</div><div id='insp' style='margin-top:8px'>"
        "Click any DAG node to inspect details, pin focus, or retry.</div></div></div>"
        f"<script>{js_body}</script></body></html>"
    )
