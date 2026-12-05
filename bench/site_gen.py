"""Public benchmark site: bench/site/index.html and methodology.html.

Called by report.py. Styled to match the presentation deck (paper background,
red accent, Schibsted Grotesk and Martian Mono). Every benchmark number is
computed from bench/results/*.json through report.py's helpers. The one
exception is the example receipt, quoted from the prepared demo bump PR
(nl-demo-20261202-235305-prep PR #1, 2026-12-03) and labeled with its source.
"""
from __future__ import annotations

import html
import json
import statistics

import report as R

FONTS = ("https://fonts.googleapis.com/css2?family=Schibsted+Grotesk:wght@400..900"
         "&family=Martian+Mono:wght@400;600&display=swap")

# Quoted from the receipt comment on the prepared demo bump PR (2026-12-03).
RECEIPT = {"hit": "100.0% (779 of 779)", "split": "0 / 37 / 742", "wall": "1 min 2 s",
           "cold": "7 min 12 s faster than a cold build with no cache (a different commit)",
           "url": "https://github.com/devarispbrown/nl-demo-20261202-235305-prep/pull/1"}

JOB_LABEL = {
    ("S5", "dep2"): ("Dependency bump", "other branch, same bump", "dep"),
    ("S5", "dep1-rerun"): ("Dependency bump", "rerun, same branch", "dep"),
    ("S5", "dep1"): ("Dependency bump", "first build of the bump", "dep"),
    ("S3", "pr2-planner"): ("Two PRs, same edit", "second PR", "edit"),
    ("S3", "pr1-planner"): ("Two PRs, same edit", "first PR", "edit"),
    ("S2", "agent1-planner"): ("Chained branches", "branch 1", "edit"),
    ("S2", "agent2-api"): ("Chained branches", "branch 2", "edit"),
    ("S2", "agent3-telemetry"): ("Chained branches", "branch 3", "edit"),
    ("S1", "agent-api"): ("Parallel branches", "api", "edit"),
    ("S1", "agent-control"): ("Parallel branches", "control", "edit"),
    ("S1", "agent-planner"): ("Parallel branches", "planner", "edit"),
    ("S1", "agent-telemetry"): ("Parallel branches", "telemetry", "edit"),
    ("S4", "warm0"): ("Warm rebuild", "unchanged commit", "edit"),
    ("S4", "warm3"): ("Warm rebuild", "after 3 commits", "edit"),
}

CSS = """
:root{--ink:#0A0A0A;--ink-soft:#5E5E5A;--paper:#FAFAF7;--paper-2:#F1EFEA;--night:#0A0A0A;--night-2:#1A1A19;
--on-night:#FAFAF7;--on-night-soft:#A3A39C;--accent:#DC3F33;--accent-text:#BE2F2A;--accent-tint:#F3BDB7;
--accent-night:#FF7063;--grey-mark:#9A9A93;--rule:#E5E3DE}
*{box-sizing:border-box}
body{margin:0;background:var(--paper);color:var(--ink);font:20px/1.45 'Schibsted Grotesk',Arial,sans-serif}
.band{padding:88px 24px}.band.dark{background:var(--night);color:var(--on-night)}.band.alt{background:var(--paper-2)}
.wrap{max-width:1180px;margin:0 auto}
h1,h2,h3{margin:0;letter-spacing:-.02em;text-wrap:balance}
h1{font-size:clamp(40px,6vw,76px);font-weight:800;line-height:1.03;letter-spacing:-.03em}
h2{font-size:clamp(30px,4vw,48px);font-weight:700;line-height:1.08;margin-bottom:28px}
h3{font-size:22px;font-weight:600;line-height:1.25}
p{margin:0}
.eyebrow{font-family:'Martian Mono','Courier New',monospace;font-size:13px;letter-spacing:.08em;text-transform:uppercase;
color:var(--ink-soft);display:flex;align-items:center;gap:14px;margin-bottom:22px}
.eyebrow::before{content:"";flex:0 0 28px;height:3px;background:var(--accent);border-radius:1px}
.dark .eyebrow{color:var(--on-night-soft)}.dark .eyebrow::before{background:var(--accent-night)}
.lede{font-size:22px;color:var(--ink-soft);max-width:820px}.dark .lede{color:var(--on-night-soft)}
.small{font-size:16px;color:var(--ink-soft)}.dark .small{color:var(--on-night-soft)}
.mono{font-family:'Martian Mono','Courier New',monospace;font-size:.82em}
a{color:inherit;text-decoration-color:var(--accent);text-underline-offset:3px}
nav{display:flex;flex-wrap:wrap;gap:10px 22px;font-family:'Martian Mono',monospace;font-size:13px;letter-spacing:.06em;text-transform:uppercase;margin-bottom:56px}
nav a{color:var(--on-night-soft);text-decoration:none}nav a:hover{color:var(--on-night)}
.light nav a{color:var(--ink-soft)}.light nav a:hover{color:var(--ink)}
.stats{display:grid;grid-template-columns:repeat(auto-fit,minmax(240px,1fr));gap:20px;margin:48px 0 28px}
.stat .v{font-size:clamp(44px,6vw,72px);font-weight:800;letter-spacing:-.03em;line-height:1;color:var(--accent-night)}
.stat .from{font-size:20px;color:var(--on-night-soft);margin-top:6px}.stat .k{font-size:16px;color:var(--on-night-soft);margin-top:10px}
.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(240px,1fr));gap:16px}
.card{background:var(--paper-2);border-radius:8px;padding:22px 24px;display:flex;flex-direction:column;gap:8px}
.alt .card{background:var(--paper)}.dark .card{background:var(--night-2)}
.card .body{font-size:16px;color:var(--ink-soft);line-height:1.45}.dark .card .body{color:var(--on-night-soft)}
.num{font-size:40px;font-weight:700;letter-spacing:-.02em;line-height:1;color:var(--accent-text)}
.step{font-family:'Martian Mono',monospace;font-size:13px;color:var(--accent-text)}
.key{display:flex;gap:22px;flex-wrap:wrap;font-size:15px;color:var(--ink-soft);margin:6px 0 10px}
.key i{display:inline-block;width:12px;height:12px;border-radius:50%;margin-right:7px;vertical-align:-1px}
.seg{display:inline-flex;border:1px solid var(--rule);border-radius:999px;padding:3px;margin-bottom:8px}
.seg button{font:inherit;font-size:14px;border:0;background:none;padding:6px 14px;border-radius:999px;cursor:pointer;color:var(--ink-soft)}
.seg button[aria-pressed=true]{background:var(--ink);color:var(--paper)}
svg{display:block;width:100%;height:auto}svg text{font-family:'Schibsted Grotesk',Arial,sans-serif}
#tip{position:fixed;pointer-events:none;background:var(--ink);color:var(--paper);border-radius:6px;padding:7px 11px;font-size:14px;display:none;z-index:5}
.be{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr);gap:48px;align-items:center}
.be .big{font-size:clamp(64px,9vw,120px);font-weight:800;letter-spacing:-.03em;line-height:1;color:var(--accent)}
input[type=range]{width:100%;accent-color:var(--accent);margin:14px 0}
.calcout{font-size:26px;font-weight:600}
.receipt{background:var(--paper);border:1px solid var(--rule);border-radius:8px;padding:18px 20px;font-size:15px}
.receipt table{width:100%;border-collapse:collapse}.receipt td{padding:6px 0;border-bottom:1px solid var(--rule)}
.receipt td:last-child{text-align:right;font-weight:600}
.chips{display:flex;flex-wrap:wrap;gap:10px;margin:22px 0}
.chip{font-size:15px;border:1px solid var(--rule);border-radius:999px;padding:7px 14px;background:var(--paper)}
.scen{display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:14px}
.scen .card{padding:16px}.scen svg{margin:4px 0 6px}
table.t{width:100%;min-width:560px;border-collapse:collapse;font-size:16px}
table.t th{text-align:left;font-family:'Martian Mono',monospace;font-weight:400;font-size:12px;letter-spacing:.06em;text-transform:uppercase;color:var(--ink-soft);border-bottom:1px solid var(--ink);padding:8px 16px 8px 0}
table.t td{text-align:left;vertical-align:top;border-bottom:1px solid var(--rule);padding:9px 16px 9px 0}
ol.flow{list-style:none;padding:0;margin:0;display:grid;gap:10px;counter-reset:s}
ol.flow li{counter-increment:s;display:grid;grid-template-columns:44px 1fr;gap:8px;align-items:baseline}
ol.flow li::before{content:counter(s,decimal-leading-zero);font-family:'Martian Mono',monospace;font-size:13px;color:var(--accent-text)}
pre{background:#141413;color:var(--on-night);border-radius:8px;padding:18px;overflow-x:auto;font:13px/1.6 'Martian Mono',monospace}
footer{font-size:14px;color:var(--on-night-soft)}
.tscroll{overflow-x:auto;-webkit-overflow-scrolling:touch;max-width:100%}
p,li,h1,h2,h3,td,.k,.body{overflow-wrap:anywhere}
pre{max-width:100%;white-space:pre}
html,body{overflow-x:hidden}
@media (max-width:760px){h2{margin-bottom:20px}.stats{gap:24px}.be{grid-template-columns:1fr}.band{padding:56px 16px}}
"""


def head(title, desc):
    return (f'<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<title>{title}</title><meta name="description" content="{html.escape(desc)}"><meta name="robots" content="noindex,nofollow">'
            f'<link rel="preconnect" href="https://fonts.googleapis.com"><link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>'
            f'<link rel="stylesheet" href="{FONTS}"><style>{CSS}</style></head><body>')


def nav(here):
    items = [("index.html", "Results"), ("methodology.html", "Methodology"), ("scenarios.html", "All configurations"),
             ("report.html", "Full report")]
    return "<nav>" + "".join(f'<a href="{u}"{" aria-current=page" if u == here else ""}>{t}</a>' for u, t in items) + "</nav>"


# Mini branch diagrams, one per scenario. Main line in grey, scenario branches in red.
def diagram(kind):
    G, A, W = "var(--grey-mark)", "var(--accent)", 'stroke-width="3" fill="none" stroke-linecap="round"'
    dot = lambda x, y, c, r=6: f'<circle cx="{x}" cy="{y}" r="{r}" fill="{c}"/>'  # noqa: E731
    body = f'<line x1="10" y1="80" x2="210" y2="80" stroke="{G}" {W}/>' + dot(40, 80, G)
    if kind == "S1":
        for i, y in enumerate((14, 36, 58)):
            body += f'<path d="M40 80 C70 80 70 {y} 100 {y} L170 {y}" stroke="{A}" {W}/>' + dot(170, y, A)
        body += dot(170, 80, A)
    elif kind == "S2":
        body += (f'<path d="M40 80 C60 80 60 58 80 58 L100 58 C120 58 120 36 140 36 L150 36 C170 36 170 14 190 14" stroke="{A}" {W}/>'
                 + dot(95, 58, A) + dot(150, 36, A) + dot(195, 14, A))
    elif kind == "S3":
        for y in (22, 50):
            body += f'<path d="M40 80 C70 80 70 {y} 100 {y} L170 {y}" stroke="{A}" {W}/>' + dot(170, y, A)
    elif kind == "S4":
        body += dot(80, 80, A) + dot(115, 80, G, 4) + dot(140, 80, G, 4) + dot(165, 80, G, 4) + dot(200, 80, A)
    elif kind == "S5":
        body += (f'<path d="M40 80 C70 80 70 26 100 26 L190 26" stroke="{A}" {W}/>' + dot(110, 26, A) + dot(160, 26, A)
                 + f'<path d="M40 80 C70 80 70 54 100 54 L190 54" stroke="{A}" {W}/>' + dot(160, 54, A)
                 + '<rect x="96" y="14" width="26" height="24" rx="4" fill="none" stroke="var(--ink)" stroke-width="2"/>')
    return f'<svg viewBox="0 0 220 96" role="img" aria-label="{kind} branch diagram">{body}</svg>'


SCEN = [
    ("S1", "Parallel branches", "4 branches off a warm main, each editing a different crate, built at once. Models parallel agent sessions with scripted edits."),
    ("S2", "Chained branches", "Each branch starts from the previous one and edits one more crate. Models chained agent sessions with scripted edits."),
    ("S3", "Two PRs, same edit", "Sibling branches make the same change, one after the other."),
    ("S4", "Warm rebuild", "Rebuild a built commit, then again after 3 more commits."),
    ("S5", "Dependency bump", "Bump Cargo.lock, rerun it, then build a sibling with the same bump."),
]


def scenario_cards():
    return '<div class="scen">' + "".join(
        f'<div class="card"><p class="step">{k}</p>{diagram(k)}<h3>{t}</h3><p class="body">{d}</p></div>' for k, t, d in SCEN) + "</div>"


PLOT_JS = r"""
const D=__DATA__;let metric='build_s';const tip=document.getElementById('tip');
const fmt=v=>v>=10?Math.round(v).toLocaleString():v.toFixed(1);
function draw(){
  const rows=D.rows.map(r=>({...r,b:r[metric].before,a:r[metric].after})).map(r=>({...r,d:r.a.median-r.b.median,ov:r.a.min<=r.b.max&&r.b.min<=r.a.max})).sort((x,y)=>x.d-y.d);
  const box=document.getElementById('plot'),W=Math.max(300,Math.round(box.clientWidth||1180)),narrow=W<720;
  const L=narrow?6:340,Rt=narrow?70:120,RH=narrow?58:36,T=34,H=T+rows.length*RH+8,FS=narrow?14:16;
  const max=Math.max(...rows.flatMap(r=>[...r.b.values,...r.a.values]));
  const e=Math.pow(10,Math.floor(Math.log10(max))),st=(max/e<=2?.5:max/e<=5?1:2)*e*(narrow?2:1),top=Math.ceil(max/st)*st;
  const x=v=>L+(W-L-Rt)*v/top;let g='';
  for(let v=0;v<=top+1e-9;v+=st)g+=`<line x1="${x(v)}" x2="${x(v)}" y1="${T-8}" y2="${H}" stroke="var(--rule)"/><text x="${x(v)}" y="${T-16}" text-anchor="${v===0?'start':'middle'}" font-size="13" fill="var(--ink-soft)">${x(v)>W-Rt-14?'':v===0?'0 s':fmt(v)}</text>`;
  g+=`<text x="${W-Rt+(narrow?10:20)}" y="${T-16}" font-size="13" fill="var(--ink-soft)">change</text>`;
  rows.forEach((r,i)=>{const top_=T+i*RH,y=narrow?top_+RH-16:top_+RH/2;
    if(r.kind==='dep')g+=`<rect x="0" y="${top_}" width="${W}" height="${RH}" fill="var(--accent-tint)" fill-opacity=".28"/>`;
    g+=`<text x="${narrow?6:0}" y="${narrow?top_+18:y+5}" font-size="${FS}" fill="var(--ink)"><tspan font-weight="600">${r.group}</tspan><tspan fill="var(--ink-soft)"> · ${r.job}</tspan></text>`;
    g+=`<line x1="${x(r.b.median)}" x2="${x(r.a.median)}" y1="${y}" y2="${y}" stroke="var(--ink-soft)" stroke-width="2"/>`;
    for(const [k,c] of [['b','var(--grey-mark)'],['a','var(--accent)']]){const s=r[k];
      s.values.forEach(v=>g+=`<circle cx="${x(v)}" cy="${y}" r="4.5" fill="${c}" fill-opacity=".45"/>`);
      g+=`<g class="hit" data-i="${i}" data-k="${k}"><rect x="${x(s.median)-12}" y="${y-14}" width="24" height="28" fill="transparent"/><rect x="${x(s.median)-3}" y="${y-11}" width="6" height="22" rx="2" fill="${c}"/></g>`}
    const col=r.ov?'var(--grey-mark)':r.d<0?'var(--accent-text)':'var(--ink)';
    g+=`<text x="${W-Rt+(narrow?10:20)}" y="${y+5}" font-size="${FS}" font-weight="${r.ov?400:700}" fill="${col}">${r.d<0?'−':'+'}${fmt(Math.abs(r.d))} s${r.ov?' ~':''}</text>`});
  document.getElementById('plot').innerHTML=`<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="Per-job change, before vs after">${g}</svg>`;
  document.getElementById('mnote').textContent=D.note[metric];
  document.querySelectorAll('.hit').forEach(h=>{h.onmousemove=ev=>{const r=rows[h.dataset.i],s=r[h.dataset.k];
    tip.innerHTML=`<b>${h.dataset.k==='b'?'Before':'After'}</b> · ${r.group}, ${r.job}<br>median ${fmt(s.median)} s · trials ${s.values.map(fmt).join(', ')} s`;
    tip.style.display='block';tip.style.left=Math.min(ev.clientX+14,innerWidth-300)+'px';tip.style.top=(ev.clientY+14)+'px'};h.onclick=h.onmousemove;h.onmouseleave=()=>tip.style.display='none'})}
let rz;addEventListener('resize',()=>{clearTimeout(rz);rz=setTimeout(draw,150)});
document.querySelectorAll('.seg button').forEach(b=>b.onclick=()=>{metric=b.dataset.m;document.querySelectorAll('.seg button').forEach(x=>x.setAttribute('aria-pressed',x===b));draw()});
draw();
const BE=D.be,sh=document.getElementById('share');
function calc(){const p=sh.value/100,e=p*BE.gain+(1-p)*BE.other;document.getElementById('sharev').textContent=sh.value+'%';
 document.getElementById('calcout').textContent=`${e<0?'Faster':'Slower'} by ${Math.abs(e).toFixed(1)} s per job`;
 document.getElementById('calcsub').textContent=`${Math.abs(e*100/60).toFixed(0)} min per 100 jobs, build step`}
sh.oninput=calc;calc();
"""


def write_site(table, runs, rs, md, cost, sha):
    med = lambda sc, role, s, m: R.med(rs, sc, role, s, m)  # noqa: E731
    f, rng = R.f, R.rng
    rows, faster, slower, overlap = [], [], [], []
    for key, (group, job, kind) in JOB_LABEL.items():
        st = rs.get(key, {})
        if "disk-cache" not in st or "combined" not in st:
            continue
        row = {"group": group, "job": job, "kind": kind}
        for m in ("build_s", "job_nofetch_s", "job_s"):
            row[m] = {k: {x: round(st[s][m][x], 2) for x in ("median", "min", "max")} | {"values": [round(v, 2) for v in st[s][m]["values"]]}
                      for k, s in (("before", "disk-cache"), ("after", "combined"))}
        rows.append(row)
        b, a = st["disk-cache"]["build_s"], st["combined"]["build_s"]
        d = a["median"] - b["median"]
        (overlap if a["min"] <= b["max"] and b["min"] <= a["max"] else faster if d < 0 else slower).append(abs(d))
    be = R.breakeven(rs)
    fx = [R.job_metrics(r)["fetch_s"] for r in runs if R.job_metrics(r)["fetch_s"] is not None]
    nc = [R.job_metrics(r)["job_nofetch_s"] for r in runs if r["strategy"] == "no-cache"]
    B = {s: med("S5", "dep2", s, "build_s") for s in R.ORDER}
    JB = {s: med("S5", "dep2", s, "job_s") for s in R.ORDER}
    Br = {s: med("S5", "dep1-rerun", s, "build_s") for s in R.ORDER}
    X = {s: med("S5", "dep2", s, "executed") for s in R.ORDER}
    lk = {s: [med(sc, r, s, "lookup_p50_ms") for (sc, r) in rs if sc in ("S1", "S2") and med(sc, r, s, "lookup_p50_ms")]
          for s in ("disk-cache", "nativelink")}
    d1 = (med("S5", "dep1", "disk-cache", "build_s"), med("S5", "dep1", "combined", "build_s"))
    s5 = cost["S5 builds after a bump (rerun, sibling)"]
    data = {"rows": rows, "be": {"gain": round(be["gain"], 2), "other": round(be["other"], 2)},
            "note": {"build_s": "Build step: the bazel test command, the part a cache changes.",
                     "job_nofetch_s": "Whole job minus the bazel fetch step, which is the same in every setup.",
                     "job_s": f"Whole job as GitHub reports it, including a fetch step of {rng(fx, 's', 0)} that varies more than most differences here."}}
    pct = lambda x: f"{100 * x:.0f}%"  # noqa: E731

    page = head("NativeLink shared-cache benchmark (independent)", "Measured in GitHub Actions: Bazel disk cache vs. disk cache plus a shared NativeLink cache.")
    # 1. Hero
    page += f"""<section class="band dark"><div class="wrap">{nav("index.html")}
<p class="eyebrow">NativeLink shared cache · GitHub Actions benchmark</p>
<h1>After a dependency bump, the next build step took {f(B['combined'], 's', 0)} instead of {f(B['disk-cache'], 's', 0)}.</h1>
<div class="stats">
<div class="stat"><div class="v">{f(B['combined'], 's')}</div><div class="from">from {f(B['disk-cache'], 's')}</div><div class="k">build step, other branch with the same bump</div></div>
<div class="stat"><div class="v">{f(Br['combined'], 's')}</div><div class="from">from {f(Br['disk-cache'], 's')}</div><div class="k">build step, rerun on the same branch</div></div>
<div class="stat"><div class="v">{X['combined']:.0f}</div><div class="from">from {X['disk-cache']:.0f}</div><div class="k">actions rebuilt</div></div>
</div>
<p class="lede">Whole job, including checkout and fetch: {f(JB['combined'], 's', 0)} instead of {f(JB['disk-cache'], 's', 0)}. Before: Bazel's disk cache through setup-bazel, the usual free setup. After: the same disk cache plus one self-hosted NativeLink container. Median of 3 trials.</p>
<p class="lede" style="margin-top:14px">Averaged over every job, the gain is small: if 10% of a repository's jobs follow a dependency change, the build step saves {-(0.1 * be['gain'] + 0.9 * be['other']):.1f} s per job (see Is it worth it).</p>
</div></section>"""
    # 2. Every job
    page += f"""<section class="band"><div class="wrap">
<p class="eyebrow">Every job we measured</p>
<h2>Big gains after dependency changes. No gain, sometimes a loss, on small edits.</h2>
<div class="seg" role="group" aria-label="Metric"><button data-m="build_s" aria-pressed="true">Build step</button><button data-m="job_nofetch_s" aria-pressed="false">Job without fetch</button><button data-m="job_s" aria-pressed="false">Whole job</button></div>
<div class="key"><span><i style="background:var(--grey-mark)"></i>Before: disk cache</span><span><i style="background:var(--accent)"></i>After: disk + shared cache</span><span>Dots are trials · bars are medians · ~ means the before and after trials overlap · S1–S5 are the scenarios in How we tested</span></div>
<div id="plot"></div>
<p class="small" id="mnote" style="margin-top:8px"></p>
<div class="cards" style="margin-top:36px">
<div class="card"><p class="num">{len(faster)}</p><h3>faster</h3><p class="body">by {rng(faster, 's')}. setup-bazel's recommended cache key ignores <span class="mono">Cargo.lock</span>, so it rebuilds a bump on every branch and rerun; and a second PR with the same edit reuses the first one's outputs.</p></div>
<div class="card"><p class="num">{len(overlap)}</p><h3>trials overlap</h3><p class="body">Before and after trials overlap, so three trials can't separate them. Mostly small edits: both caches already hold main's outputs.</p></div>
<div class="card"><p class="num">{len(slower)}</p><h3>slower</h3><p class="body">by {rng(slower, 's')}. A disk-cache lookup takes {rng(lk['disk-cache'], 'ms', 1)}, a lookup over the network {rng(lk['nativelink'], 'ms')} (measured with the shared cache alone), and new outputs get uploaded.</p></div>
</div>
<p class="small" style="margin-top:18px;max-width:900px">The largest single loss is in the overlap group: the first build after a bump took {f(d1[1], 's')} instead of {f(d1[0], 's')}. Both setups rebuild the same 38 actions, and the shared cache also uploads them. The savings start with the next build of that bump.</p>
</div></section>"""
    # 3. Break-even
    page += f"""<section class="band alt"><div class="wrap be">
<div><p class="eyebrow">Is it worth it for your repo</p>
<p class="big">{pct(be['p'])}</p>
<h2 style="margin:12px 0 10px">of jobs following a dependency change is the break-even.</h2>
<p class="small">{pct(be['lo'])} to {pct(be['hi'])}: an 80% interval from resampling the 3 trials per job. Gain = the two builds that follow a bump (rerun, other branch); every other kind of job, including the bump's own first build, counts once with equal weight. The equal weights are an assumption, not a measured job mix, so treat this as illustrative. We did not measure how often real repositories bump dependencies, or how a disk cache ages over weeks (see <a href="methodology.html">Limits</a>).</p></div>
<div class="card"><label for="share" class="small">Share of your jobs that follow a dependency change: <b id="sharev"></b></label>
<input id="share" type="range" min="0" max="50" step="1" value="10">
<p class="calcout" id="calcout"></p><p class="small" id="calcsub"></p>
<p class="small" style="margin-top:12px">= share × {be['gain']:+.1f} s + (1 − share) × {be['other']:+.1f} s</p></div>
</div></section>"""
    # 4. What a team does
    page += f"""<section class="band"><div class="wrap">
<p class="eyebrow">What a team does</p>
<p class="lede" style="margin-bottom:20px">The "after" setup is a prototype GitHub App's template as of 2026-12-02. This is a team's path through it.</p>
<h2>One deploy command, one secret, one pull request.</h2>
<div class="cards">
<div class="card"><p class="step">01</p><h3>Deploy the cache</h3><p class="body">One command into your own cloud account: the stock NativeLink image with mTLS. The deploy target is Fly.io today. The App never holds cloud credentials.</p></div>
<div class="card"><p class="step">02</p><h3>Install the App</h3><p class="body">Paste the client bundle (certificate and key). The page tests the mTLS connection and names any failure. In the prototype that test runs on the App's server.</p></div>
<div class="card"><p class="step">03</p><h3>Add the secret</h3><p class="body">One Actions secret; the App writes none. If Dependabot opens PRs, add it as a Dependabot secret too, or bump PRs skip the shared cache.</p></div>
<div class="card"><p class="step">04</p><h3>Merge its PR</h3><p class="body">Workflow with setup-bazel's disk cache and nativelink-action, plus Copilot agent setup. Fork PRs skip the shared cache and still pass.</p></div>
<div class="card"><p class="step">05</p><h3>Read the receipt</h3>
<div class="receipt"><table><tr><td>Cache hit rate</td><td>{RECEIPT['hit']}</td></tr><tr><td>Executed / shared / disk</td><td>{RECEIPT['split']}</td></tr><tr><td>Wall time</td><td>{RECEIPT['wall']}</td></tr></table></div>
<p class="small">A dependency-bump PR: the 37 bumped actions came from the shared cache, the rest from the free disk cache. Its time row read "{RECEIPT['cold']}"; most of that saving is the disk cache's. From <a href="{RECEIPT['url']}">the prepared demo PR</a>.</p></div>
</div>
</div></section>"""
    # 5. How we tested
    page += f"""<section class="band alt"><div class="wrap">
<p class="eyebrow">How we tested</p>
<h2>Five scenarios, five cache setups, three trials each.</h2>
{scenario_cards()}
<div class="chips"><span class="chip">Same workflow; only the cache changes</span><span class="chip">Fresh cache namespace per trial</span><span class="chip">{len(runs)} GitHub Actions jobs</span><span class="chip">Every trial plotted</span><span class="chip">Queue time excluded</span></div>
<p class="small">Limits: one 779-action Rust workspace · one small cache server in Ashburn · scripted edits, not live agent sessions · the disk cache was a fresh copy of main in every trial. <a href="methodology.html">Full methodology</a></p>
</div></section>"""
    # 6. Footer
    page += f"""<section class="band dark"><div class="wrap">
<p class="eyebrow">Cost</p>
<h2 style="color:var(--on-night)">The gain is waiting time, not runner dollars.</h2>
<p class="lede">GitHub rounds each job up to a whole minute. Per 100 jobs after a dependency bump, the shared cache saved {f(s5[2], 'runner-minutes', 0)}: {R.usd(s5[2] * R.PRICE['usd_per_min'])} at ${R.PRICE['usd_per_min']:.3f}/min, the price of the 4-core runner size measured, for private repositories (<a href="{R.PRICE['url']}">GitHub pricing</a>, {R.PRICE['fetched']}); the benchmark itself ran free on public runners, and the cache server's cost is not included. Without any cache, jobs took {rng(nc, 's', 0)} excluding the fetch step.</p>
<footer style="margin-top:56px">Generated by <span class="mono">bench/report.py</span> from <a href="{R.GH.replace('/blob/', '/tree/')}/bench/results">bench/results</a> at commit <span class="mono">{sha}</span>. Benchmark numbers are computed, not typed. <a href="{R.GH}/bench/REPORT.md">Full report with every run link</a>.</footer>
</div></section>
<div id="tip" role="tooltip"></div><script>{PLOT_JS.replace('__DATA__', json.dumps(data))}</script></body></html>"""
    out = R.HERE / "site"
    out.mkdir(exist_ok=True)
    (out / "index.html").write_text(page)
    (out / "scenarios.html").write_text(scenarios_page())
    (out / "report.html").write_text(report_page(sha))
    (out / "methodology.html").write_text(methodology(runs, rs, be, sha, d1))


def methodology(runs, rs, be, sha, d1):
    f, rng = R.f, R.rng
    loc = {r["runner"].get("location") for r in runs if r["runner"].get("location")}
    fx = [R.job_metrics(r)["fetch_s"] for r in runs if R.job_metrics(r)["fetch_s"] is not None]
    qs = [r["time_s"]["queue"] for r in runs]
    nc = [R.job_metrics(r)["job_nofetch_s"] for r in runs if r["strategy"] == "no-cache"]
    rx_n = [R.med(rs, sc, r, "nativelink", "build_rx_mb") for (sc, r) in rs if sc in ("S1", "S2") and R.med(rs, sc, r, "nativelink", "build_rx_mb")]
    lk_n = [R.med(rs, sc, r, "nativelink", "lookup_p50_ms") for (sc, r) in rs if sc in ("S1", "S2") and R.med(rs, sc, r, "nativelink", "lookup_p50_ms")]
    WEST = {"westus", "westus2", "WestUS3", "westcentralus"}
    west = {s: (sum(1 for r in runs if r["strategy"] == s and r["runner"].get("location") in WEST),
                sum(1 for r in runs if r["strategy"] == s and r["runner"].get("location"))) for s in ("combined", "disk-cache")}
    T = lambda rows: '<div class="tscroll"><table class="t">' + "".join("<tr>" + "".join(f"<{'th' if i == 0 else 'td'}>{c}</{'th' if i == 0 else 'td'}>" for c in row) + "</tr>" for i, row in enumerate(rows)) + "</table></div>"  # noqa: E731
    conf = T([["Setup", "What runs", "Why it is here"],
              ["No cache", "Plain Bazel", "Floor"],
              ["<b>Before</b>: disk cache", "setup-bazel 0.19.2, configured as its README recommends", "The usual free setup"],
              ["<b>After</b>: disk + shared", "Before, plus nativelink-action, mTLS, <span class=mono>--remote_download_minimal</span>, <span class=mono>--remote_cache_compression</span>", "The App's template as of 2026-12-02. Added since and not benchmarked: <span class=mono>--remote_local_fallback</span>, <span class=mono>--bes_upload_mode=fully_async</span>, credential cleanup after each job"],
              ["Shared only", "The App's first version, no disk cache", "Shows why the disk cache was added"],
              ["Shared only + zstd", "Same, with compression", "Tests whether transfer size was the limit"]])
    meas = T([["Number", "Source"],
              ["Job and queue time", "GitHub Actions API"],
              ["Build and fetch step time", "Timestamps written by the job"],
              ["Actions executed, cache hits", "Bazel build events: <span class=mono>actionSummary.runnerCount</span>"],
              ["CPU time", "Bazel build events: <span class=mono>timingMetrics.cpuTimeInMs</span>"],
              ["Disk-cache restore, save, archive size", "setup-bazel log and the Actions cache API"],
              ["Bytes moved", "<span class=mono>/proc/net/dev</span> before and after each step"],
              ["Cache lookup latency", "Bazel JSON profile"]])
    page = head("Benchmark Methodology", "How the NativeLink shared-cache benchmark was run.")
    page += f"""<section class="band dark"><div class="wrap">{nav("methodology.html")}
<p class="eyebrow">Methodology</p>
<h1>What a shared cache adds on top of the free disk cache, and where it adds nothing.</h1>
<div class="stats">
<div class="stat"><div class="v">{len(runs)}</div><div class="k">GitHub Actions jobs measured</div></div>
<div class="stat"><div class="v">779</div><div class="k">cacheable actions in the workspace</div></div>
<div class="stat"><div class="v">3</div><div class="k">trials per setup and scenario</div></div>
</div>
</div></section>
<section class="band"><div class="wrap">
<p class="eyebrow">Setup</p>
<h2>One workspace, one runner type, one cache server.</h2>
<div class="cards">
<div class="card"><h3>Workspace</h3><p class="body"><a href="{R.REPO}">nativelink-demo-rust</a>: five Rust crates on Bazel 9.3.3 with rules_rust. An edit rebuilds the crate and everything that depends on it.</p></div>
<div class="card"><h3>Runners</h3><p class="body">GitHub-hosted <span class="mono">ubuntu-latest</span>, 4 vCPU, 16 GB, across {len(loc)} Azure regions. These are public-repository runners; on a private repository <span class="mono">ubuntu-latest</span> has 2 vCPU, which was not measured.</p></div>
<div class="card"><h3>Cache server</h3><p class="body">Released NativeLink v1.9.1 image on one Fly.io <span class="mono">shared-cpu-1x</span> machine, 1 GB, Ashburn. Local volume with R2 behind it, mTLS. <a href="{R.GH}/deploy/config/cache.json5">Config</a></p></div>
</div>
<h2 style="margin-top:64px">Five cache setups. Only the cache changes.</h2>
{conf}
</div></section>
<section class="band alt"><div class="wrap">
<p class="eyebrow">Scenarios</p>
<h2>Each one models a real CI pattern.</h2>
{scenario_cards()}
</div></section>
<section class="band"><div class="wrap">
<p class="eyebrow">Each trial</p>
<h2>Isolated, cold-started, run in order.</h2>
<ol class="flow">
<li><span>A fresh namespace goes into every action key (<span class="mono">--remote_default_exec_properties</span>) and the disk-cache name, so trials never share outputs. Checked: same value 5 of 5 hits, new value 0 of 5.</span></li>
<li><span>A cold build of main fills that trial's caches. Not measured.</span></li>
<li><span><a href="{R.GH}/bench/run.py">run.py</a> creates the branches and runs each scenario's jobs in the order a real workflow would.</span></li>
<li><span>Only one shared-cache trial uses the server at a time. Queue time is recorded and left out: median {f(statistics.median(qs), 's')}.</span></li>
</ol>
<h2 style="margin-top:64px">What we measured</h2>
{meas}
<p class="small" style="margin-top:14px"><a href="{R.GH}/bench/collect.py">collect.py</a> writes one JSON file per job. <a href="{R.GH}/bench/report.py">report.py</a> computes every number on this site from those files.</p>
</div></section>
<section class="band alt"><div class="wrap">
<p class="eyebrow">Limits</p>
<h2>What these numbers do not show.</h2>
<div class="cards">
<div class="card"><h3>Small effects</h3><p class="body">Three trials catch large differences only. Overlapping trials are marked as noise. Break-even range: {100 * be['lo']:.0f}% to {100 * be['hi']:.0f}%.</p></div>
<div class="card"><h3>Larger workspaces</h3><p class="body">One small graph. Cold build {rng(nc, 's', 0)} without fetch. Bigger dependency graphs were not tested.</p></div>
<div class="card"><h3>Real agents</h3><p class="body">Edits are scripted: one constant in one crate. No live agent sessions.</p></div>
<div class="card"><h3>Server size</h3><p class="body">A shared-CPU machine. Server CPU was not measured, so a larger server might close the small-edit gap.</p></div>
<div class="card"><h3>Fetch noise</h3><p class="body">setup-bazel's repository cache did not save here, so each job fetched toolchains ({rng(fx, 's', 0)}). Same in every setup; the build-step view leaves it out.</p></div>
<div class="card"><h3>Disk cache at its freshest</h3><p class="body">Every trial's disk cache was a fresh copy of main. setup-bazel keys it on <span class="mono">MODULE.bazel</span>, <span class="mono">WORKSPACE</span> and BUILD files only (<a href="https://github.com/bazel-contrib/setup-bazel/blob/f34d6a05eae3c24acab7fa54587492daeaeffdab/config.js#L67-L72">config.js</a>), and an Actions cache key can't be overwritten, so in a real repository the saved disk cache stays as it was until one of those files changes. How much that ages it was not measured; it would likely widen the shared cache's lead.</p></div>
<div class="card"><h3>Persistent self-hosted runners</h3><p class="body">Here the disk cache is restored from the Actions cache in every job. A persistent self-hosted runner keeps a local disk cache with no restore step, and the shared cache's value there is sharing across runners. Not measured.</p></div>
<div class="card"><h3>Runner location</h3><p class="body">Median network lookups ranged {rng(lk_n, 'ms')} across jobs. With a known region, {west['combined'][0]} of {west['combined'][1]} after-setup jobs ran in western US regions, against {west['disk-cache'][0]} of {west['disk-cache'][1]} disk-cache jobs; those are farther from Ashburn. A cache near your runners changes the small-edit result.</p></div>
<div class="card"><h3>Download size</h3><p class="body">Without the disk cache, the shared cache downloaded {rng(rx_n, 'MB')} per edit job on this 779-action workspace, even with <span class="mono">--remote_download_minimal</span>. Workspaces with larger outputs would likely move more; one 7 GB fast tier was the only size tested.</p></div>
<div class="card"><h3>Custom cache keys</h3><p class="body">A key that includes Cargo.lock would save more often, but sibling branches still could not see it. Not tested.</p></div>
</div>
<p class="small" style="margin-top:18px">Results come from sessions p6 and p7 (p7 added the after setup in the warm-rebuild scenario). Sessions p4 and p5 overlapped on the server and were dropped. p6 paused 31 minutes for a storage key rotation; interrupted scenarios re-ran.</p>
</div></section>
<section class="band dark"><div class="wrap">
<p class="eyebrow">Reproduce</p>
<h2 style="color:var(--on-night)">Anyone can recompute every number. Rerunning needs your own cache.</h2>
<pre>git clone https://github.com/devarispbrown/nativelink-shared-cache && cd nativelink-shared-cache
python3 bench/report.py                   # recompute from bench/results/*.json
python3 bench/collect.py --session p6     # re-pull any job from GitHub
# Rerunning: fork nativelink-demo-rust and this repo, deploy your own cache (deploy/README.md),
# set the secrets in bench/README.md, point run.py at your fork, then:
python3 bench/run.py --session mine --trials 3 --plan disk-cache=S1,S2,S3,S4,S5 combined=S1,S2,S3,S4,S5</pre>
<footer style="margin-top:32px">Commit <span class="mono">{sha}</span>. Every run link: <a href="{R.GH}/bench/REPORT.md">REPORT.md</a>. The App, template and receipt: <a href="{R.GH.replace('/blob/main', '')}">nativelink-shared-cache</a>.</footer>
</div></section></body></html>"""
    return page


SUB_CSS = """
.top{background:var(--night);padding:28px 24px 8px}.top .wrap{max-width:1180px;margin:0 auto}
.top nav{margin-bottom:20px}
"""


def scenarios_page():
    """chart.html with the site's nav and mobile fixes."""
    t = (R.HERE / "chart.html").read_text()
    css = ("<style>" + CSS + SUB_CSS + "main{padding-top:24px}"
           ".grid{grid-template-columns:repeat(auto-fit,minmax(min(100%,400px),1fr))!important}"
           "#table{overflow-x:auto}#table table{min-width:640px}"
           ".controls,.legend{flex-wrap:wrap}h1{font-size:clamp(28px,5vw,40px)!important}</style>")
    t = t.replace("</head>", css + "</head>", 1)
    i0 = t.index('<p style="font:13px')
    i1 = t.index("</p>", i0) + 4
    t = t[:i0] + t[i1:]
    t = t.replace("<main>", f'<header class="top"><div class="wrap">{nav("scenarios.html")}</div></header><main>', 1)
    t = t.replace("<body>", '<body style="background:var(--paper)">', 1)
    return t


def md_to_html(md):
    """Enough Markdown for the generated REPORT.md: headings, paragraphs, lists,
    tables, fenced code, <details>, bold, code and links."""
    import re

    def inline(x):
        x = html.escape(x, quote=False)
        x = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", x)
        x = re.sub(r"`([^`]+)`", r"<code>\1</code>", x)
        x = re.sub(r"\[([^\]]+)\]\(([^)\s]+)\)", lambda m: f'<a href="{m.group(2)}">{m.group(1)}</a>', x)
        return x

    out, lines, i = [], md.split("\n"), 0
    while i < len(lines):
        ln = lines[i]
        if ln.startswith("```"):
            j = i + 1
            while j < len(lines) and not lines[j].startswith("```"):
                j += 1
            out.append("<pre>" + html.escape("\n".join(lines[i + 1:j])) + "</pre>")
            i = j + 1
            continue
        if ln.startswith("<details") or ln.startswith("</details"):
            out.append(ln.replace("<summary>", "<summary class=\"small\" style=\"cursor:pointer\">"))
            i += 1
            continue
        m = re.match(r"^(#{1,3}) (.+)", ln)
        if m:
            lvl = len(m.group(1))
            text = inline(m.group(2))
            slug = re.sub(r"[^\w\- ]", "", m.group(2).lower()).replace(" ", "-")
            out.append(f'<h{lvl + (1 if lvl == 1 else 0)} id="{slug}" style="margin-top:{48 if lvl < 3 else 32}px">{text}</h{lvl + (1 if lvl == 1 else 0)}>')
            i += 1
            continue
        if ln.startswith("|"):
            rows = []
            while i < len(lines) and lines[i].startswith("|"):
                if not re.match(r"^\|[-| ]+\|$", lines[i]):
                    rows.append([c.strip() for c in lines[i].strip("|").split("|")])
                i += 1
            h = '<div class="tscroll"><table class="t">'
            for k, r in enumerate(rows):
                tag = "th" if k == 0 else "td"
                h += "<tr>" + "".join(f"<{tag}>{inline(c)}</{tag}>" for c in r) + "</tr>"
            out.append(h + "</table></div>")
            continue
        if ln.startswith("- "):
            items = []
            while i < len(lines) and lines[i].startswith("- "):
                items.append(f"<li>{inline(lines[i][2:])}</li>")
                i += 1
            out.append('<ul class="rl">' + "".join(items) + "</ul>")
            continue
        if ln.strip():
            para = [ln]
            i += 1
            while i < len(lines) and lines[i].strip() and not re.match(r"^(#|\||- |```|<)", lines[i]):
                para.append(lines[i])
                i += 1
            out.append(f"<p>{inline(' '.join(para))}</p>")
            continue
        i += 1
    return "\n".join(out)


def report_page(sha):
    md = (R.HERE / "REPORT.md").read_text()
    body = md_to_html(md)
    body = body.replace('href="chart.html"', 'href="scenarios.html"')
    extra = (".rep p,.rep li{max-width:900px;margin:12px 0}.rep h2{font-size:clamp(26px,4vw,36px)}.rep h3{margin-bottom:8px}"
             ".rep table.t{min-width:720px;font-size:14px}.rep table.t td,.rep table.t th{padding:7px 12px 7px 0}"
             ".rep code{font-family:'Martian Mono',monospace;font-size:.8em}.rep ul.rl{padding-left:20px}")
    page = head("Benchmark Report", "Full generated benchmark report with every run link.")
    page = page.replace("</style>", SUB_CSS + extra + "</style>", 1)
    page += f'<header class="top"><div class="wrap">{nav("report.html")}</div></header>'
    page += f'<section class="band"><div class="wrap rep"><p class="eyebrow">Full report · generated from bench/results</p>{body}'
    page += (f'<p class="small" style="margin-top:40px">Source: <a href="{R.GH}/bench/REPORT.md">bench/REPORT.md</a> on GitHub, '
             f'commit <span class="mono">{sha}</span>.</p></div></section></body></html>')
    return page
