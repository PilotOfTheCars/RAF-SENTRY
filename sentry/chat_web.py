"""Staff-authenticated web console for RAF SENTRY bot-simulation chat intelligence."""
import asyncio
import base64
import csv
import hmac
import io
import os

from aiohttp import web

from sentry.chat_store import chat_archive
from sentry.chat_query import export_rows, search_filtered

WEB_USER = os.getenv("SENTRY_CHAT_WEB_USER", "").strip()
WEB_PASSWORD = os.getenv("SENTRY_CHAT_WEB_PASSWORD", "").strip()


def _actor(request):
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
        return "web:" + user[:80]
    return None


def _deny():
    if not WEB_USER or not WEB_PASSWORD:
        return web.Response(text="SENTRY Chat Intelligence web authentication is not configured.", status=503)
    return web.Response(
        text="RAF SENTRY staff authentication required.",
        status=401,
        headers={"WWW-Authenticate": 'Basic realm="RAF SENTRY Chat Intelligence"'},
    )


def _params(request, max_limit=250):
    try:
        limit = min(max(int(request.query.get("limit", "100")), 1), max_limit)
    except ValueError:
        limit = 100
    try:
        before = int(request.query.get("before", "0")) or None
    except ValueError:
        before = None
    return {
        "query": request.query.get("q", "")[:240],
        "bot_id": request.query.get("bot_id", "")[:96],
        "callsign": request.query.get("callsign", "")[:64],
        "force_tag": request.query.get("tag", "")[:32],
        "category": request.query.get("category", "")[:24],
        "operational": request.query.get("ops", "0") == "1",
        "mrp_only": request.query.get("mrp", "0") == "1",
        "limit": limit,
        "before_id": before,
        "ascending": request.query.get("order", "desc").lower() == "asc",
    }


async def chat_api(request):
    actor = _actor(request)
    if not actor:
        return _deny()
    params = _params(request)
    rows = await asyncio.to_thread(search_filtered, **params)
    stats = await asyncio.to_thread(chat_archive.stats)
    audit_text = " | ".join(f"{k}={v}" for k, v in params.items() if v not in ("", False, None))
    await asyncio.to_thread(chat_archive.audit, actor, "web_search", audit_text)
    response = web.json_response({"messages": rows, "stats": stats})
    response.headers["Cache-Control"] = "no-store"
    return response


async def chat_context_api(request):
    actor = _actor(request)
    if not actor:
        return _deny()
    try:
        message_id = int(request.match_info["message_id"])
        radius = min(max(int(request.query.get("radius", "5")), 1), 15)
    except (TypeError, ValueError):
        return web.json_response({"error": "invalid message id/radius"}, status=400)
    rows = await asyncio.to_thread(chat_archive.context, message_id, radius)
    await asyncio.to_thread(chat_archive.audit, actor, "web_context", str(message_id))
    response = web.json_response({"messages": rows})
    response.headers["Cache-Control"] = "no-store"
    return response


async def chat_export_csv(request):
    actor = _actor(request)
    if not actor:
        return _deny()
    params = _params(request, max_limit=20000)
    requested = min(max(int(request.query.get("limit", "5000") or 5000), 1), 20000)
    params.pop("limit", None)
    rows = await asyncio.to_thread(export_rows, requested, **params)
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["archive_id", "source_msg_id", "bot_uid", "bot_account_id", "callsign", "mrp_tag", "category", "ops_score", "message", "received_at"])
    for row in rows:
        writer.writerow([
            row.get("id"), row.get("source_msg_id"), row.get("bot_uid"), row.get("bot_account_id"),
            row.get("callsign"), row.get("mrp_tag"), row.get("category"), row.get("ops_score"),
            row.get("message"), row.get("received_at"),
        ])
    await asyncio.to_thread(chat_archive.audit, actor, "csv_export", f"rows={len(rows)}")
    return web.Response(
        text=output.getvalue(),
        content_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=sentry-chat-export.csv", "Cache-Control": "no-store"},
    )


CHAT_HTML = r'''<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta name="theme-color" content="#020704"><title>RAF SENTRY Chat Intelligence</title>
<style>
:root{--bg:#020704;--panel:#071009;--line:#285b36;--green:#65ff88;--muted:#91aa97;--blue:#61c8ff;--gold:#ffd76a;--red:#ff6868}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:#eaffed;font:14px system-ui,-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif}a{color:var(--blue);text-decoration:none}
header{position:sticky;top:0;z-index:5;background:rgba(2,7,4,.97);border-bottom:1px solid var(--line);padding:12px max(12px,env(safe-area-inset-left));backdrop-filter:blur(9px)}
h1{font-size:17px;letter-spacing:.06em;color:var(--green);margin:0}.sub{font-size:11px;color:var(--muted);margin:4px 0 10px}.grid{display:grid;grid-template-columns:1.5fr 1fr 1fr .7fr .8fr auto;gap:7px}
input,select,button{min-width:0;background:#071009;color:#eaffed;border:1px solid #315d3a;border-radius:8px;padding:8px 9px}button{cursor:pointer;font-weight:750}.active{border-color:var(--green);color:var(--green)}
.metrics{display:flex;gap:6px;flex-wrap:wrap;margin-top:8px}.pill{border:1px solid #315d3a;border-radius:999px;padding:4px 8px;font-size:11px;color:#c8dfcd;background:#08140a}
main{max-width:1260px;margin:auto;padding:12px}.msg{border:1px solid #173820;background:var(--panel);border-radius:9px;padding:9px 10px;margin-bottom:8px}.head{display:flex;gap:7px;align-items:center;flex-wrap:wrap}.time{color:#82a48a;font:11px ui-monospace,monospace}.cs{font-weight:800;color:#fff}.tag{font:11px ui-monospace,monospace;color:var(--gold)}.id{font:10px ui-monospace,monospace;color:#819b87}.cat{font:10px ui-monospace,monospace;border:1px solid #395f42;border-radius:999px;padding:2px 6px}.cat.COMBAT{color:var(--red);border-color:#8b3f3f}.cat.OPERATIONAL{color:#ffb66a;border-color:#7e5b35}.cat.MRP{color:var(--gold)}.cat.ATC{color:var(--blue)}.text{margin-top:5px;white-space:pre-wrap;overflow-wrap:anywhere;line-height:1.42}.row-actions{margin-left:auto}.ctx{font-size:10px;padding:3px 6px}.empty{color:var(--muted);padding:34px;text-align:center}.footerbar{display:flex;justify-content:center;gap:8px;padding:8px 0 22px}
#modal{display:none;position:fixed;inset:0;z-index:20;background:rgba(0,0,0,.72);padding:5vh 12px}#modal.open{display:block}.modalbox{max-width:900px;max-height:90vh;overflow:auto;margin:auto;background:#061009;border:1px solid #39774a;border-radius:12px;padding:12px}.modalhead{display:flex;justify-content:space-between;gap:8px;align-items:center;margin-bottom:8px}.modalhead b{color:var(--green)}
@media(max-width:900px){.grid{grid-template-columns:1fr 1fr}.grid input:first-child{grid-column:1/-1}.grid button{min-height:38px}}
</style></head><body>
<header><h1>RAF SENTRY — CHAT INTELLIGENCE</h1><div class="sub">Permanent archive for the configured bot-only simulation feed. Staff-authenticated. Operational/code matching is heuristic.</div>
<div class="grid"><input id="q" placeholder="Search message / callsign"><input id="bot" placeholder="Bot UID / account ID"><input id="cs" placeholder="Callsign"><input id="tag" placeholder="MRP tag"><select id="cat"><option value="">All categories</option><option>COMBAT</option><option>OPERATIONAL</option><option>ATC</option><option>MRP</option><option>GENERAL</option></select><button id="go">SEARCH</button></div>
<div class="metrics"><button id="mrp">MRP ONLY</button><button id="ops">OPS/CODE</button><button id="live">LIVE AUTO</button><span class="pill" id="total">0 messages</span><span class="pill" id="day">0 / 24h</span><span class="pill" id="mrpn">0 MRP</span><span class="pill" id="opsn">0 ops</span><span class="pill" id="combatn">0 combat</span><span class="pill" id="gaps">0 gaps</span><span class="pill"><a href="/radar">GLOBAL RADAR</a></span><span class="pill"><a id="export" href="/api/chatlog/export.csv">EXPORT CSV</a></span></div></header>
<main id="list"><div class="empty">Loading archive…</div></main><div class="footerbar"><button id="older">LOAD OLDER</button></div>
<div id="modal"><div class="modalbox"><div class="modalhead"><b>MESSAGE CONTEXT</b><button id="closeModal">CLOSE</button></div><div id="contextList"></div></div></div>
<script>
const q=document.getElementById('q'),bot=document.getElementById('bot'),cs=document.getElementById('cs'),tag=document.getElementById('tag'),cat=document.getElementById('cat'),go=document.getElementById('go'),mrp=document.getElementById('mrp'),ops=document.getElementById('ops'),live=document.getElementById('live'),older=document.getElementById('older'),list=document.getElementById('list'),exportLink=document.getElementById('export'),modal=document.getElementById('modal'),contextList=document.getElementById('contextList');
let mrpOnly=false,opsOnly=false,liveMode=true,pageCursor=null;
const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
function params(includeCursor=true){const p=new URLSearchParams({limit:'150'});if(q.value)p.set('q',q.value);if(bot.value)p.set('bot_id',bot.value);if(cs.value)p.set('callsign',cs.value);if(tag.value)p.set('tag',tag.value);if(cat.value)p.set('category',cat.value);if(mrpOnly)p.set('mrp','1');if(opsOnly)p.set('ops','1');if(includeCursor&&pageCursor)p.set('before',pageCursor);return p}
function updateExport(){const p=params(false);p.set('limit','5000');exportLink.href='/api/chatlog/export.csv?'+p.toString()}
function card(x){return `<div class="msg"><div class="head"><span class="time">${esc(x.received_at)}</span><span class="cs">${esc(x.callsign)}</span>${x.mrp_tag?`<span class="tag">[${esc(x.mrp_tag)}]</span>`:''}<span class="cat ${esc(x.category)}">${esc(x.category)}</span><span class="id">archive #${esc(x.id)} · uid ${esc(x.bot_uid||'-')} · acid ${esc(x.bot_account_id||'-')}</span><span class="row-actions"><button class="ctx" onclick="context(${Number(x.id)})">CONTEXT</button></span></div><div class="text">${esc(x.message)}</div></div>`}
async function load(append=false){try{if(!append)pageCursor=null;const r=await fetch('/api/chatlog?'+params(true),{cache:'no-store'});if(!r.ok)throw Error('HTTP '+r.status);const j=await r.json(),s=j.stats||{},rows=j.messages||[];document.getElementById('total').textContent=(s.messages||0)+' messages';document.getElementById('day').textContent=(s.last_24h||0)+' / 24h';document.getElementById('mrpn').textContent=(s.mrp_messages||0)+' MRP';document.getElementById('opsn').textContent=(s.operational_messages||0)+' ops';document.getElementById('combatn').textContent=(s.combat_messages||0)+' combat';document.getElementById('gaps').textContent=(s.collection_gaps||0)+' gaps';const html=rows.map(card).join('');if(append)list.insertAdjacentHTML('beforeend',html);else list.innerHTML=html||'<div class="empty">No matching archived messages.</div>';if(rows.length)pageCursor=rows[rows.length-1].id;updateExport()}catch(e){if(!append)list.innerHTML='<div class="empty">Chat archive unavailable: '+esc(e.message)+'</div>'}}
async function context(id){try{const r=await fetch('/api/chatlog/context/'+id+'?radius=6',{cache:'no-store'});if(!r.ok)throw Error('HTTP '+r.status);const j=await r.json(),rows=j.messages||[];contextList.innerHTML=rows.map(card).join('')||'<div class="empty">No context found.</div>';modal.classList.add('open')}catch(e){contextList.innerHTML='<div class="empty">Context unavailable: '+esc(e.message)+'</div>';modal.classList.add('open')}}
mrp.onclick=()=>{mrpOnly=!mrpOnly;mrp.classList.toggle('active',mrpOnly);load(false)};ops.onclick=()=>{opsOnly=!opsOnly;ops.classList.toggle('active',opsOnly);load(false)};live.onclick=()=>{liveMode=!liveMode;live.classList.toggle('active',liveMode)};go.onclick=()=>load(false);older.onclick=()=>load(true);[q,bot,cs,tag].forEach(el=>el.onkeydown=e=>{if(e.key==='Enter')load(false)});cat.onchange=()=>load(false);document.getElementById('closeModal').onclick=()=>modal.classList.remove('open');modal.onclick=e=>{if(e.target===modal)modal.classList.remove('open')};live.classList.add('active');load(false);setInterval(()=>{if(liveMode)load(false)},5000);
</script></body></html>'''


async def chat_page(request):
    if not _actor(request):
        return _deny()
    response = web.Response(text=CHAT_HTML, content_type="text/html")
    response.headers["Cache-Control"] = "no-store"
    return response
