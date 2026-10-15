"""Staff-authenticated GeoFS chat intelligence pages for RAF SENTRY."""
import base64
import hmac
import os

from aiohttp import web

from sentry.chat_archive import chat_archive

WEB_USER = os.getenv("SENTRY_CHAT_WEB_USER", "").strip()
WEB_PASSWORD = os.getenv("SENTRY_CHAT_WEB_PASSWORD", "").strip()


def _auth(request):
    if not WEB_USER or not WEB_PASSWORD:
        return None
    value = request.headers.get("Authorization", "")
    if not value.startswith("Basic "):
        return None
    try:
        decoded = base64.b64decode(value[6:]).decode("utf-8")
        user, password = decoded.split(":", 1)
    except Exception:
        return None
    if hmac.compare_digest(user, WEB_USER) and hmac.compare_digest(password, WEB_PASSWORD):
        return user
    return None


def _deny():
    if not WEB_USER or not WEB_PASSWORD:
        return web.Response(text="SENTRY Chat Intelligence web access is not configured.", status=503)
    return web.Response(
        text="RAF SENTRY staff authentication required.",
        status=401,
        headers={"WWW-Authenticate": 'Basic realm="RAF SENTRY Chat Intelligence"'},
    )


async def chat_api(request):
    if not _auth(request):
        return _deny()
    q = request.query.get("q", "")[:200]
    callsign = request.query.get("callsign", "")[:64]
    mrp = request.query.get("mrp", "0") == "1"
    ops = request.query.get("ops", "0") == "1"
    try:
        limit = min(max(int(request.query.get("limit", "100")), 1), 250)
    except ValueError:
        limit = 100
    try:
        before = int(request.query.get("before", "0")) or None
    except ValueError:
        before = None
    rows = chat_archive.search(
        query=q, callsign=callsign, mrp_only=mrp, ops_only=ops,
        limit=limit, before_id=before,
    )
    response = web.json_response({"messages": rows, "stats": chat_archive.stats()})
    response.headers["Cache-Control"] = "no-store"
    return response


CHAT_HTML = r'''<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="theme-color" content="#020704"><title>RAF SENTRY Chat Intelligence</title>
<style>
:root{--bg:#020704;--panel:#071009;--line:#285b36;--green:#65ff88;--muted:#99b6a0;--raf:#61c8ff;--gold:#ffd76a;--red:#ff6666}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:#eaffed;font:14px system-ui,-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif}a{color:var(--raf)}
header{position:sticky;top:0;z-index:5;background:rgba(2,7,4,.96);border-bottom:1px solid var(--line);padding:12px 14px;backdrop-filter:blur(8px)}
h1{font-size:17px;letter-spacing:.06em;color:var(--green);margin:0 0 8px}.sub{font-size:11px;color:var(--muted);margin-bottom:9px}
.controls{display:grid;grid-template-columns:2fr 1fr auto auto auto;gap:7px}input,button{background:#071009;color:#eaffed;border:1px solid #315d3a;border-radius:8px;padding:8px 9px}button{cursor:pointer;font-weight:700}.active{border-color:var(--green);color:var(--green)}
.metrics{display:flex;gap:7px;flex-wrap:wrap;margin-top:8px}.pill{border:1px solid #315d3a;border-radius:999px;padding:4px 8px;font-size:11px;color:#c8dfcd}
main{max-width:1180px;margin:auto;padding:12px}.msg{border:1px solid #183a22;background:var(--panel);border-radius:9px;padding:9px 10px;margin-bottom:8px}.head{display:flex;gap:8px;align-items:center;flex-wrap:wrap}.time{color:#83a78b;font:11px ui-monospace,monospace}.cs{font-weight:800;color:#fff}.tag{font:11px ui-monospace,monospace;color:var(--gold)}.cat{font:10px ui-monospace,monospace;border:1px solid #395f42;border-radius:999px;padding:2px 6px}.cat.OPERATIONAL{color:var(--red);border-color:#7b3737}.cat.MRP{color:var(--gold)}.cat.ATC{color:var(--raf)}.text{margin-top:5px;white-space:pre-wrap;overflow-wrap:anywhere;line-height:1.4}.empty{color:var(--muted);padding:30px;text-align:center}
@media(max-width:720px){.controls{grid-template-columns:1fr 1fr}.controls input:first-child{grid-column:1/-1}}
</style></head><body>
<header><h1>RAF SENTRY — CHAT INTELLIGENCE</h1><div class="sub">Staff view of retained public GeoFS chat. Search by message or callsign; operational matching is heuristic.</div>
<div class="controls"><input id="q" placeholder="Search message"><input id="cs" placeholder="Callsign"><button id="mrpBtn">MRP ONLY</button><button id="opsBtn">OPS/CODE</button><button id="goBtn">SEARCH</button></div>
<div class="metrics"><span class="pill" id="total">0 retained</span><span class="pill" id="day">0 / 24h</span><span class="pill" id="mrpn">0 MRP</span><span class="pill" id="opsn">0 operational</span><span class="pill"><a href="/radar">RADAR</a></span></div></header>
<main id="list"><div class="empty">Loading…</div></main>
<script>
const q=document.getElementById('q'),cs=document.getElementById('cs'),mrpBtn=document.getElementById('mrpBtn'),opsBtn=document.getElementById('opsBtn'),goBtn=document.getElementById('goBtn'),list=document.getElementById('list');
let mrpOnly=false,opsOnly=false;
const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
function params(){const p=new URLSearchParams({limit:'150'});if(q.value)p.set('q',q.value);if(cs.value)p.set('callsign',cs.value);if(mrpOnly)p.set('mrp','1');if(opsOnly)p.set('ops','1');return p}
async function load(){try{const r=await fetch('/api/chatlog?'+params(),{cache:'no-store'});if(!r.ok)throw Error('HTTP '+r.status);const j=await r.json(),s=j.stats||{},rows=j.messages||[];document.getElementById('total').textContent=(s.messages||0)+' retained';document.getElementById('day').textContent=(s.last_24h||0)+' / 24h';document.getElementById('mrpn').textContent=(s.mrp_messages||0)+' MRP';document.getElementById('opsn').textContent=(s.operational_messages||0)+' operational';list.innerHTML=rows.length?rows.map(x=>`<div class="msg"><div class="head"><span class="time">${esc(x.received_at)}</span><span class="cs">${esc(x.callsign)}</span>${x.force_tag?`<span class="tag">[${esc(x.force_tag)}]</span>`:''}<span class="cat ${esc(x.category)}">${esc(x.category)}</span>${x.ops_score?`<span class="time">score ${x.ops_score}</span>`:''}</div><div class="text">${esc(x.message)}</div></div>`).join(''):'<div class="empty">No matching retained messages.</div>'}catch(e){list.innerHTML='<div class="empty">Chat feed unavailable: '+esc(e.message)+'</div>'}}
mrpBtn.onclick=()=>{mrpOnly=!mrpOnly;mrpBtn.classList.toggle('active',mrpOnly);load()};opsBtn.onclick=()=>{opsOnly=!opsOnly;opsBtn.classList.toggle('active',opsOnly);load()};goBtn.onclick=load;q.onkeydown=e=>{if(e.key==='Enter')load()};cs.onkeydown=e=>{if(e.key==='Enter')load()};load();setInterval(load,5000);
</script></body></html>'''


async def chat_page(request):
    if not _auth(request):
        return _deny()
    response = web.Response(text=CHAT_HTML, content_type="text/html")
    response.headers["Cache-Control"] = "no-store"
    return response
