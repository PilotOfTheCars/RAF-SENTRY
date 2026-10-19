"""Public aggregate strategic-intelligence dashboard for RAF SENTRY.

Only force/sector-level observations and collector-health metrics are exposed.
Operational-memory records and staff-only data are not served here.
"""
import asyncio

from aiohttp import web

from sentry.headless_probe import headless_probe
from sentry.strategic_store import strategic_store, summarise_contacts
from sentry.territory import territory_engine


def _live(status):
    return status.get("map_state") == "connected" or status.get("state") in {"connected", "global_map_connected"}


def intelligence_payload():
    status = headless_probe.status()
    current = summarise_contacts(list(headless_probe.contacts.values()), territory_engine)
    activity = strategic_store.activity_summary(24)
    reliability = activity.get("reliability") or strategic_store.reliability(24)
    return {
        "service": "RAF SENTRY STRATEGIC INTELLIGENCE",
        "feed_live": _live(status),
        "current": current,
        "activity_24h": activity,
        "reliability_24h": reliability,
        "anomalies": strategic_store.detect_anomalies(current.get("force_counts") or {}, days=7),
        "sector_pressure_6h": strategic_store.recent_sector_pressure(6),
        "intrusions_24h": strategic_store.intrusion_summary(24),
        "disclaimer": "Aggregate observational intelligence from claimed callsign tags. Activity deviations do not establish affiliation, hostility or intent.",
    }


async def intelligence_api(request):
    payload = await asyncio.to_thread(intelligence_payload)
    response = web.json_response(payload)
    response.headers["Cache-Control"] = "no-store"
    return response


INTEL_HTML = r'''<!doctype html><html lang="en"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta name="theme-color" content="#030805"><title>RAF SENTRY Intelligence</title>
<style>
:root{--bg:#020604;--panel:#071009;--line:#1f5730;--green:#65ff88;--blue:#61c8ff;--amber:#ffd76a;--red:#ff6666;--muted:#92ae99;--text:#eaffed}
*{box-sizing:border-box}body{margin:0;background:radial-gradient(circle at 50% -30%,#102618 0,#020604 45%);color:var(--text);font:14px system-ui,-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;min-height:100vh}a{color:var(--blue);text-decoration:none}
header{position:sticky;top:0;z-index:4;background:rgba(2,6,4,.95);backdrop-filter:blur(12px);border-bottom:1px solid var(--line);padding:14px max(14px,calc((100vw - 1280px)/2))}.top{display:flex;align-items:center;gap:10px;flex-wrap:wrap}.brand{font-weight:900;letter-spacing:.08em;color:var(--green);font-size:17px}.mode{font:11px ui-monospace,monospace;border:1px solid var(--line);border-radius:999px;padding:4px 8px}.mode.live{color:var(--green)}.mode.bad{color:var(--red);border-color:#653636}.nav{margin-left:auto;display:flex;gap:12px;font-size:12px}.sub{color:var(--muted);font-size:11px;margin-top:4px}
main{max-width:1280px;margin:auto;padding:15px}.hero{display:grid;grid-template-columns:repeat(5,1fr);gap:9px}.card,.panel{background:rgba(7,16,9,.92);border:1px solid #1c4427;border-radius:12px;box-shadow:0 8px 26px rgba(0,0,0,.18)}.card{padding:13px}.k{font-size:10px;letter-spacing:.08em;color:var(--muted);text-transform:uppercase}.v{font:800 26px ui-monospace,SFMono-Regular,Menlo,monospace;margin-top:5px}.v.green{color:var(--green)}.v.blue{color:var(--blue)}.v.amber{color:var(--amber)}.v.red{color:var(--red)}
.grid{display:grid;grid-template-columns:1.35fr 1fr;gap:10px;margin-top:10px}.panel{padding:13px;min-height:150px}.panel h2{font-size:12px;letter-spacing:.08em;margin:0 0 10px;color:#bfffc9}.rows{display:flex;flex-direction:column;gap:6px}.row{display:grid;grid-template-columns:minmax(90px,1fr) 4fr auto;gap:8px;align-items:center}.label{font:700 12px ui-monospace,monospace;overflow:hidden;text-overflow:ellipsis}.bar{height:7px;border-radius:999px;background:#0f2515;overflow:hidden}.fill{height:100%;background:linear-gradient(90deg,#3b9e55,#65ff88);border-radius:inherit}.num{font:11px ui-monospace,monospace;color:#cce7d2}.event{border-top:1px solid #15341e;padding:8px 0}.event:first-child{border-top:0;padding-top:0}.event strong{color:var(--amber)}.high{color:var(--red)!important}.muted{color:var(--muted)}.good{color:var(--green)}.bad{color:var(--red)}.metricline{display:flex;gap:10px;flex-wrap:wrap}.metricline span{background:#08150b;border:1px solid #1c4427;border-radius:999px;padding:5px 8px;font:11px ui-monospace,monospace}.foot{margin:14px 0 4px;color:#789481;font-size:10px;line-height:1.5}
@media(max-width:850px){.hero{grid-template-columns:repeat(2,1fr)}.hero .card:first-child{grid-column:1/-1}.grid{grid-template-columns:1fr}.nav{width:100%;margin-left:0}.v{font-size:22px}}
</style></head><body>
<header><div class="top"><div class="brand">RAF SENTRY — INTELLIGENCE</div><span id="mode" class="mode">CONNECTING</span><div class="nav"><a href="/radar">RADAR</a><a href="/health">SYSTEM</a></div></div><div class="sub">Strategic picture · historical baselines · anomaly detection · territorial pressure · measured collection reliability</div></header>
<main><section class="hero"><div class="card"><div class="k">Observed tracks</div><div class="v blue" id="tracks">—</div></div><div class="card"><div class="k">Recognised foreign</div><div class="v" id="foreign">—</div></div><div class="card"><div class="k">Inside RAF territory</div><div class="v amber" id="inside">—</div></div><div class="card"><div class="k">24h peak traffic</div><div class="v" id="peak">—</div></div><div class="card"><div class="k">24h collection</div><div class="v green" id="coverage">—</div></div></section>
<section class="grid"><div class="panel"><h2>CURRENT FORCE CONCENTRATION</h2><div class="rows" id="forces"><div class="muted">Waiting for data…</div></div></div><div class="panel"><h2>ACTIVITY ANOMALIES</h2><div id="anomalies" class="muted">Waiting for baseline…</div></div></section>
<section class="grid"><div class="panel"><h2>RAF TERRITORIAL PRESSURE · LAST 6H</h2><div id="sectors" class="muted">Waiting for history…</div></div><div class="panel"><h2>COLLECTION RELIABILITY</h2><div class="metricline"><span id="livepct">feed-live —</span><span id="samples">samples —</span><span id="age">latest —</span></div><div class="foot">Coverage is measured from SENTRY's own scheduled historical snapshots. It is evidence about collection continuity, not a promised SLA.</div></div></section>
<section class="grid"><div class="panel"><h2>24-HOUR TERRITORY ENTRY SUMMARY</h2><div id="entries" class="muted">Waiting for intrusion history…</div></div><div class="panel"><h2>24-HOUR OPERATING PICTURE</h2><div id="activity" class="muted">Waiting for historical snapshots…</div></div></section>
<div class="foot" id="disclaimer">Aggregate observational intelligence only. Force tags are claimed callsign tags; unusual activity is not proof of intent.</div></main>
<script>
const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
function pct(n){return Number.isFinite(Number(n))?Number(n).toFixed(1)+'%':'—'}
function forces(counts){const a=Object.entries(counts||{}).filter(([k])=>k!=='UNTAGGED').sort((x,y)=>y[1]-x[1]);const max=Math.max(1,...a.map(x=>x[1]));return a.length?a.slice(0,14).map(([k,n])=>`<div class="row"><div class="label">[${esc(k)}]</div><div class="bar"><div class="fill" style="width:${Math.max(2,n/max*100)}%"></div></div><div class="num">${n}</div></div>`).join(''):'<div class="muted">No recognised force tags in the current picture.</div>'}
function anomalies(a){return a?.length?a.slice(0,10).map(x=>`<div class="event"><strong class="${x.severity==='HIGH'?'high':''}">[${esc(x.tag)}] ${esc(x.severity)} · ${esc(x.label)}</strong><br><span class="muted">${x.current} now · baseline avg ${x.mean} · p95 ${x.p95} · historical max ${x.max}</span></div>`).join(''):'<div class="good">No statistically notable recognised-force surge detected with the available baseline.</div>'}
function sectors(a){return a?.length?a.slice(0,10).map(x=>`<div class="event"><strong>${esc(x.sector)}</strong><br><span class="muted">peak foreign ${x.peak_foreign} · average ${x.avg_foreign}</span></div>`).join(''):'<div class="muted">No recorded foreign-force pressure in RAF sectors during the available window.</div>'}
function entries(x){const g=x?.groups||[];return g.length?g.slice(0,10).map(v=>`<div class="event"><strong>[${esc(v.force_tag)}] ${esc(v.zone)}</strong><br><span class="muted">${v.n} entries · max depth ${Number(v.max_depth||0).toFixed(1)} NM</span></div>`).join(''):`<div class="muted">${x?.total||0} recorded entries in the last 24 hours.</div>`}
async function refresh(){try{const r=await fetch('/api/intelligence',{cache:'no-store'});if(!r.ok)throw Error('HTTP '+r.status);const j=await r.json(),c=j.current||{},a=j.activity_24h||{},q=j.reliability_24h||{};document.getElementById('tracks').textContent=c.total_tracks??'—';document.getElementById('foreign').textContent=c.foreign_tracks??'—';document.getElementById('inside').textContent=c.foreign_inside_raf??'—';document.getElementById('peak').textContent=a.peak_tracks??'—';document.getElementById('coverage').textContent=pct(q.coverage_pct);const m=document.getElementById('mode');m.textContent=j.feed_live?'GLOBAL FEED LIVE':'FEED DEGRADED';m.className='mode '+(j.feed_live?'live':'bad');document.getElementById('forces').innerHTML=forces(c.force_counts);document.getElementById('anomalies').innerHTML=anomalies(j.anomalies);document.getElementById('sectors').innerHTML=sectors(j.sector_pressure_6h);document.getElementById('entries').innerHTML=entries(j.intrusions_24h);document.getElementById('livepct').textContent='feed-live '+pct(q.feed_live_pct);document.getElementById('samples').textContent='samples '+(q.samples??0);document.getElementById('age').textContent='latest '+(q.latest_age_min==null?'—':q.latest_age_min+'m ago');document.getElementById('activity').innerHTML=a.samples?`<div class="event"><strong>Global traffic</strong><br><span class="muted">average ${a.avg_tracks} · peak ${a.peak_tracks}</span></div><div class="event"><strong>Recognised foreign-force traffic</strong><br><span class="muted">average ${a.avg_foreign} · peak ${a.peak_foreign}</span></div><div class="event"><strong>Peak simultaneous foreign presence inside RAF territory</strong><br><span class="muted">${a.peak_foreign_inside_raf}</span></div>`:'<div class="muted">Historical baseline is still being built.</div>';document.getElementById('disclaimer').textContent=j.disclaimer||''}catch(e){const m=document.getElementById('mode');m.textContent='INTELLIGENCE API ERROR';m.className='mode bad'}}
refresh();setInterval(()=>{if(!document.hidden)refresh()},15000);
</script></body></html>'''


async def intelligence_page(request):
    response = web.Response(text=INTEL_HTML, content_type="text/html")
    response.headers["Cache-Control"] = "no-store"
    return response
