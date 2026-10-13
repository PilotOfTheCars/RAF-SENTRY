"""Tiny browser-rendered world map for contacts already present in SENTRY memory."""
import json
import time
from aiohttp import web

from sentry.headless_probe import headless_probe
from sentry.registry import classify_callsign


def radar_payload():
    now = time.monotonic()
    contacts = []
    for item in headless_probe.contacts.values():
        co = item.get("co") or []
        if len(co) < 3:
            continue
        try:
            lat, lon, alt = float(co[0]), float(co[1]), float(co[2])
        except (TypeError, ValueError):
            continue
        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            continue
        callsign = str(item.get("callsign") or "UNKNOWN")[:64]
        classification = classify_callsign(callsign)
        contacts.append({
            "id": str(item.get("id") or "")[:64],
            "callsign": callsign,
            "aircraft": item.get("aircraft"),
            "lat": lat,
            "lon": lon,
            "alt_m": alt,
            "alt_ft": round(alt * 3.28084),
            "heading": round(float(co[3]) % 360, 1) if len(co) > 3 else 0,
            "status": classification.get("status") or "UNKNOWN",
            "force": classification.get("name") or "Unknown",
            "age_s": round(max(0.0, now - float(item.get("seen", now))), 1),
        })
    contacts.sort(key=lambda c: (c["callsign"].upper(), c["id"]))
    return {
        "service": "RAF SENTRY GLOBAL RADAR",
        "experimental": True,
        "source_state": headless_probe.status(),
        "contacts": contacts,
    }


async def radar_api(request):
    response = web.json_response(radar_payload())
    response.headers["Cache-Control"] = "no-store"
    return response


RADAR_HTML = r'''<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>RAF SENTRY Global Radar</title>
<link rel="stylesheet" href="https://unpkg.com/leaflet@1.9.4/dist/leaflet.css">
<style>
html,body,#map{height:100%;margin:0;background:#050805;color:#d7ffdc;font:14px system-ui,sans-serif}
#hud{position:absolute;z-index:1000;top:12px;left:12px;width:min(390px,calc(100% - 24px));background:rgba(3,12,5,.94);border:1px solid #3ac45b;border-radius:10px;box-shadow:0 0 24px #000;padding:12px;box-sizing:border-box}
h1{font-size:17px;margin:0 0 4px;color:#7cff96;letter-spacing:.06em}.sub{font-size:11px;opacity:.7;margin-bottom:8px}.row{display:flex;gap:8px;align-items:center;flex-wrap:wrap}.pill{border:1px solid #315d3a;border-radius:999px;padding:3px 7px;background:#08140a}input{flex:1;min-width:130px;background:#071009;color:#eaffed;border:1px solid #315d3a;border-radius:7px;padding:7px}.status{margin-top:8px;font-family:ui-monospace,monospace;font-size:12px}.list{margin-top:8px;max-height:210px;overflow:auto;border-top:1px solid #24442a}.contact{padding:7px 2px;border-bottom:1px solid #162d1b;cursor:pointer}.contact:hover{background:#0a190d}.cs{font-weight:700;color:#fff}.meta{font-size:11px;opacity:.72}.leaflet-popup-content-wrapper,.leaflet-popup-tip{background:#071009;color:#eaffed}.leaflet-control-attribution{font-size:9px}
</style>
</head><body><div id="map"></div><div id="hud">
<h1>RAF SENTRY — GLOBAL GEOFS RADAR</h1>
<div class="sub">Experimental live operational picture. Displays every fresh contact currently delivered to SENTRY.</div>
<div class="row"><span class="pill" id="count">0 contacts</span><span class="pill" id="state">starting</span><span class="pill" id="server">server ?</span></div>
<div class="row" style="margin-top:8px"><input id="search" placeholder="Search callsign / force / aircraft"></div>
<div class="status" id="diag"></div><div class="list" id="list"></div></div>
<script src="https://unpkg.com/leaflet@1.9.4/dist/leaflet.js"></script>
<script>
const map=L.map('map',{worldCopyJump:true}).setView([20,0],2);
L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png',{maxZoom:18,attribution:'© OpenStreetMap'}).addTo(map);
const layer=L.layerGroup().addTo(map), markers=new Map(); let data=[];
const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
function visible(c){const q=document.getElementById('search').value.trim().toUpperCase();return !q||[c.callsign,c.force,c.status,c.aircraft].join(' ').toUpperCase().includes(q)}
function render(){layer.clearLayers();markers.clear();const list=document.getElementById('list');list.textContent='';let shown=0;
 for(const c of data){if(!visible(c))continue;shown++;const icon=L.divIcon({className:'',html:`<div style="transform:rotate(${Number(c.heading)||0}deg);font-size:20px;text-shadow:0 0 3px #000">▲</div>`,iconSize:[20,20],iconAnchor:[10,10]});const m=L.marker([c.lat,c.lon],{icon}).addTo(layer);markers.set(c.id,m);m.bindPopup(`<b>${esc(c.callsign)}</b><br>${esc(c.force)} — ${esc(c.status)}<br>AC ${esc(c.aircraft)} · ${Number(c.alt_ft).toLocaleString()} ft · HDG ${esc(c.heading)}°<br>${c.lat.toFixed(4)}, ${c.lon.toFixed(4)}<br>age ${esc(c.age_s)} s`);
 const d=document.createElement('div');d.className='contact';const a=document.createElement('div');a.className='cs';a.textContent=c.callsign;const b=document.createElement('div');b.className='meta';b.textContent=`${c.force} · AC ${c.aircraft ?? '?'} · ${Number(c.alt_ft).toLocaleString()} ft · ${c.age_s}s`;d.append(a,b);d.onclick=()=>{map.setView([c.lat,c.lon],Math.max(map.getZoom(),6));m.openPopup()};list.appendChild(d)}
 document.getElementById('count').textContent=`${shown}/${data.length} contacts`}
async function refresh(){try{const r=await fetch('/api/radar',{cache:'no-store'}),j=await r.json();data=j.contacts||[];const s=j.source_state||{};document.getElementById('state').textContent=s.state||'unknown';document.getElementById('server').textContent=`server ${s.server_user_count ?? '?'}`;document.getElementById('diag').textContent=`HTTP ${s.last_http_status ?? '?'} · polls ${s.poll_successes ?? 0} · myId ${s.my_id_assigned?'yes':'no'} · payload ${s.last_response_bytes ?? 0} B`;render()}catch(e){document.getElementById('state').textContent='radar API error'}}
document.getElementById('search').addEventListener('input',render);refresh();setInterval(refresh,2000);
</script></body></html>'''


async def radar_page(request):
    return web.Response(text=RADAR_HTML, content_type="text/html", headers={"Cache-Control": "no-store"})
