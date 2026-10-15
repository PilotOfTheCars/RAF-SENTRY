"""Browser-rendered global GeoFS radar for RAF SENTRY."""
import math
import os
import time
from urllib.parse import quote

from aiohttp import web

from sentry.headless_probe import headless_probe
from sentry.registry import classify_callsign


def _finite_number(value, default=None):
    try:
        number = float(value)
        return number if math.isfinite(number) else default
    except (TypeError, ValueError):
        return default


def _category(classification):
    tag = str(classification.get("tag") or "").upper()
    status = classification.get("status")
    if tag == "UK":
        return "RAF"
    if status == "HOSTILE_BY_RAF_POLICY":
        return "HOSTILE"
    if status == "DIPLOMACY_UNDETERMINED":
        return "RECOGNISED"
    return "UNKNOWN"


def radar_payload():
    now = time.monotonic()
    contacts = []
    counts = {"RAF": 0, "HOSTILE": 0, "RECOGNISED": 0, "UNKNOWN": 0}

    for item in headless_probe.contacts.values():
        co = item.get("co") or []
        if len(co) < 3:
            continue

        lat = _finite_number(co[0])
        lon = _finite_number(co[1])
        alt = _finite_number(co[2])
        if lat is None or lon is None or alt is None:
            continue
        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            continue

        heading = _finite_number(co[3], 0.0) if len(co) > 3 else 0.0
        callsign = " ".join(str(item.get("callsign") or "UNKNOWN").split())[:64] or "UNKNOWN"
        classification = classify_callsign(callsign)
        category = _category(classification)
        counts[category] += 1

        state = item.get("st") if isinstance(item.get("st"), dict) else {}
        speed = _finite_number(state.get("as"))
        if speed is not None and not (0 <= speed <= 5000):
            speed = None

        gear_raw = state.get("gr")
        gear = None
        if isinstance(gear_raw, bool):
            gear = "DOWN" if gear_raw else "UP"
        elif isinstance(gear_raw, (int, float)):
            gear = "DOWN" if gear_raw >= 0.5 else "UP"

        contacts.append({
            "id": str(item.get("id") or "")[:64],
            "callsign": callsign,
            "aircraft": item.get("aircraft"),
            "lat": round(lat, 6),
            "lon": round(lon, 6),
            "alt_m": round(alt, 1),
            "alt_ft": round(alt * 3.28084),
            "heading": round(heading % 360, 1),
            "speed_kt": round(speed) if speed is not None else None,
            "gear": gear,
            "tag": classification.get("tag") or "",
            "status": classification.get("status") or "UNKNOWN",
            "force": classification.get("name") or "Unknown",
            "category": category,
            "is_mrp": bool(classification.get("tag")),
            "age_s": round(max(0.0, now - float(item.get("seen", now))), 1),
            "source": item.get("source") or "unknown",
        })

    priority = {"HOSTILE": 0, "RAF": 1, "RECOGNISED": 2, "UNKNOWN": 3}
    contacts.sort(key=lambda c: (priority.get(c["category"], 9), c["callsign"].upper(), c["id"]))

    return {
        "service": "RAF SENTRY GLOBAL RADAR",
        "experimental": True,
        "source_state": headless_probe.status(),
        "counts": counts,
        "contacts": contacts,
    }


async def radar_api(request):
    response = web.json_response(radar_payload())
    response.headers["Cache-Control"] = "no-store"
    return response


RADAR_HTML = r'''<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta name="theme-color" content="#020704">
<title>RAF SENTRY Global Radar</title>
<link rel="stylesheet" href="https://unpkg.com/leaflet@1.9.4/dist/leaflet.css">
<style>
:root{--bg:#030a05;--panel:rgba(2,11,5,.94);--line:#245f34;--green:#65ff88;--muted:#9fb9a5;--raf:#61c8ff;--hostile:#ff5757;--recognised:#ffd76a;--unknown:#d8e6d8}
*{box-sizing:border-box}html,body,#map{height:100%;margin:0;background:#020603;color:#dfffe6;font:14px system-ui,-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif}body{overflow:hidden}
#hud{position:absolute;z-index:1000;top:max(12px,env(safe-area-inset-top));left:max(12px,env(safe-area-inset-left));width:min(440px,calc(100% - 24px));max-height:calc(100vh - 24px);display:flex;flex-direction:column;background:var(--panel);border:1px solid #39bd58;border-radius:12px;box-shadow:0 10px 34px #000;padding:12px;backdrop-filter:blur(8px)}
.head{display:flex;align-items:flex-start;gap:8px}.titlewrap{min-width:0;flex:1}h1{font-size:17px;margin:0;color:#7cff96;letter-spacing:.06em;line-height:1.25}.sub{font-size:11px;color:var(--muted);margin-top:4px;line-height:1.35}.hudbtn{border:1px solid #315d3a;background:#07110a;color:#dfffe6;border-radius:8px;padding:6px 9px;font-weight:700;cursor:pointer}.hudbtn:active{transform:translateY(1px)}
#hud.collapsed{width:auto;max-width:calc(100% - 24px)}#hud.collapsed .hide-collapsed{display:none}#hud.collapsed h1{font-size:14px;white-space:nowrap}#hud.collapsed .titlewrap{overflow:hidden}
.row{display:flex;gap:7px;align-items:center;flex-wrap:wrap}.metrics{margin-top:9px}.pill{border:1px solid #315d3a;border-radius:999px;padding:4px 8px;background:#08140a;font-size:12px;white-space:nowrap}.pill.live{border-color:#36c35a;color:#aaffb9}.pill.warn{border-color:#9a7926;color:#ffe292}.pill.bad{border-color:#963838;color:#ffaaaa}
.toolbar{display:grid;grid-template-columns:1fr auto auto;gap:7px;margin-top:9px}input{min-width:0;background:#071009;color:#eaffed;border:1px solid #315d3a;border-radius:8px;padding:8px 9px;outline:none}input:focus{border-color:#64d77e}.smallbtn{border:1px solid #315d3a;background:#071009;color:#dfffe6;border-radius:8px;padding:7px 9px;cursor:pointer}
.mrp-toggle{display:flex;align-items:center;gap:7px;margin-top:9px;font-size:12px;color:#dfffe6;cursor:pointer}.mrp-toggle input{accent-color:#65ff88;width:17px;height:17px;min-width:17px}.filters{display:flex;gap:5px;flex-wrap:wrap;margin-top:8px}.filter{border:1px solid #294c32;background:#071009;color:#bed0c2;border-radius:7px;padding:5px 7px;font-size:11px;cursor:pointer}.filter.active{color:#fff;border-color:#67d77f;background:#102616}.filter[data-f="RAF"].active{border-color:var(--raf);color:var(--raf)}.filter[data-f="HOSTILE"].active{border-color:var(--hostile);color:var(--hostile)}.filter[data-f="RECOGNISED"].active{border-color:var(--recognised);color:var(--recognised)}
.status{margin-top:8px;font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:11px;line-height:1.45;color:#bcd3c1}.legend{display:flex;gap:10px;flex-wrap:wrap;margin-top:8px;padding-top:7px;border-top:1px solid #24442a;font-size:10px;color:#afc8b4}.dot{display:inline-block;width:9px;height:9px;border-radius:50%;margin-right:4px}.dot.raf{background:var(--raf)}.dot.hostile{background:var(--hostile)}.dot.recognised{background:var(--recognised)}.dot.unknown{background:var(--unknown)}
.list{margin-top:8px;overflow:auto;border-top:1px solid #24442a;min-height:0;max-height:min(38vh,360px);overscroll-behavior:contain}.contact{padding:7px 4px;border-bottom:1px solid #142d19;cursor:pointer}.contact:hover,.contact:active{background:#0b1b0f}.csrow{display:flex;align-items:center;gap:7px;min-width:0}.sig{width:7px;height:7px;border-radius:50%;flex:none}.cs{font-weight:750;color:#fff;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;flex:1}.age{font:10px ui-monospace,monospace;color:#8daa94;flex:none}.meta{font-size:11px;color:#9fb9a5;margin:2px 0 0 14px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.more{padding:7px 4px;color:#8daa94;font-size:11px;text-align:center}
.plane-marker{width:27px;height:27px;display:flex;align-items:center;justify-content:center;transform-origin:50% 50%;filter:drop-shadow(0 1px 2px #000) drop-shadow(0 0 2px #000)}.plane-marker svg{width:26px;height:26px;display:block;overflow:visible}.plane-marker.raf{color:var(--raf)}.plane-marker.hostile{color:var(--hostile)}.plane-marker.recognised{color:var(--recognised)}.plane-marker.unknown{color:var(--unknown)}.plane-marker.stale{opacity:.38}.plane-marker svg path{fill:currentColor;stroke:#17251b;stroke-width:1.5;stroke-linejoin:round}.plane-marker svg .shine{fill:none;stroke:#ffffff;stroke-opacity:.5;stroke-width:1;stroke-linecap:round}
.icao-label{background:rgba(2,12,6,.88);border:1px solid #63f59a;border-radius:4px;color:#b6ffd0;font:bold 11px ui-monospace,monospace;padding:2px 4px;white-space:nowrap;box-shadow:0 1px 4px #000}.leaflet-popup-content-wrapper,.leaflet-popup-tip{background:#071009;color:#eaffed}.leaflet-popup-content{margin:10px 12px;line-height:1.5}.leaflet-control-attribution{font-size:9px}.leaflet-control-layers{background:rgba(3,12,5,.94);color:#d7ffdc;border:1px solid #315d3a}.leaflet-bar a{background:#071009;color:#dfffe6;border-color:#315d3a}.leaflet-bar a:hover{background:#102616;color:#fff}
@media(max-width:600px){#hud{top:8px;left:8px;width:calc(100% - 16px);max-height:62vh;padding:10px}.sub{display:none}.list{max-height:24vh}.toolbar{grid-template-columns:1fr auto}.toolbar .fit{display:none}h1{font-size:15px}}
</style>
</head><body><div id="map"></div><div id="hud">
<div class="head"><div class="titlewrap"><h1>RAF SENTRY — GLOBAL GEOFS RADAR</h1><div class="sub hide-collapsed">Worldwide GeoFS multiplayer picture from the broad <b>/map</b> snapshot. Classification is based on claimed callsign tags, not identity verification.</div></div><button id="collapse" class="hudbtn" title="Collapse panel">−</button></div>
<div class="hide-collapsed">
<div class="row metrics"><span class="pill" id="tracks">0 tracks</span><span class="pill live" id="feed">GLOBAL /map</span><span class="pill" id="snapshot">snapshot ?</span><span class="pill" id="fresh">age ?</span></div>
<div class="toolbar"><input id="search" autocomplete="off" placeholder="Search callsign / force / aircraft"><button class="smallbtn fit" id="fit">Fit</button><button class="smallbtn" id="clear">Clear</button></div>
<label class="mrp-toggle"><input type="checkbox" id="mrp-only"> MRP traffic only <span class="pill" id="mrp-count">0</span></label>
<div class="filters"><button class="filter active" data-f="ALL">ALL <span id="n-all">0</span></button><button class="filter" data-f="RAF">RAF <span id="n-raf">0</span></button><button class="filter" data-f="HOSTILE">HOSTILE <span id="n-hostile">0</span></button><button class="filter" data-f="RECOGNISED">FORCES <span id="n-recognised">0</span></button><button class="filter" data-f="UNKNOWN">UNKNOWN <span id="n-unknown">0</span></button></div>
<div class="status" id="diag">waiting for global feed…</div>
<div class="legend"><span><i class="dot raf"></i>RAF</span><span><i class="dot hostile"></i>hostile by RAF policy</span><span><i class="dot recognised"></i>registered force</span><span><i class="dot unknown"></i>unrecognised</span></div>
<div class="list" id="list"></div></div></div>
<script src="https://unpkg.com/leaflet@1.9.4/dist/leaflet.js"></script>
<script>
const lowMemory=/iPad|iPhone|iPod|Android/i.test(navigator.userAgent)||window.innerWidth<800;
const map=L.map('map',{worldCopyJump:false,preferCanvas:true,zoomControl:true,fadeAnimation:!lowMemory,markerZoomAnimation:!lowMemory,zoomAnimation:!lowMemory}).setView([24,18],2);
const street=L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png',{maxZoom:18,attribution:'© OpenStreetMap contributors'});
const tactical=L.tileLayer('https://{s}.basemaps.cartocdn.com/dark_all/{z}/{x}/{y}{r}.png__CARTO_KEY_QUERY__',{maxZoom:19,subdomains:'abcd',attribution:'© OpenStreetMap © CARTO'});
const satellite=L.tileLayer('https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}',{maxZoom:19,keepBuffer:1,updateWhenIdle:true,attribution:'Tiles © Esri, Maxar, Earthstar Geographics and the GIS User Community'});
if(lowMemory)street.addTo(map);else satellite.addTo(map);

const borderPane=map.createPane('borderPane');borderPane.style.zIndex=430;borderPane.style.pointerEvents='none';
const seaPane=map.createPane('seaPane');seaPane.style.zIndex=420;seaPane.style.pointerEvents='none';
const radarPane=map.createPane('radarPane');radarPane.style.zIndex=650;
const landBorders=L.layerGroup().addTo(map),coastlines=L.layerGroup().addTo(map),airportLayer=L.layerGroup();
const territorialSea=L.tileLayer.wms('https://geo.vliz.be/geoserver/MarineRegions/wms',{layers:'MarineRegions:eez_12nm',format:'image/png',transparent:true,version:'1.1.1',opacity:.4,pane:'seaPane',attribution:'Marine Regions / VLIZ — Territorial Seas (12 NM)'});

async function loadGeoJSON(url,target,style){try{const r=await fetch(url,{cache:'force-cache'});if(!r.ok)throw Error(`HTTP ${r.status}`);L.geoJSON(await r.json(),{pane:'borderPane',interactive:false,style}).addTo(target)}catch(e){console.warn('Boundary overlay failed:',e)}}
if(!lowMemory)loadGeoJSON('https://raw.githubusercontent.com/nvkelso/natural-earth-vector/master/geojson/ne_10m_admin_0_boundary_lines_land.geojson',landBorders,{color:'#56e676',weight:1.05,opacity:.78});
if(!lowMemory)loadGeoJSON('https://raw.githubusercontent.com/nvkelso/natural-earth-vector/master/geojson/ne_10m_coastline.geojson',coastlines,{color:'#d7f7df',weight:.7,opacity:.58});
L.control.layers({'Satellite':satellite,'Tactical dark':tactical,'OpenStreetMap':street},{'Land borders':landBorders,'Coastline':coastlines,'Territorial sea (12 NM)':territorialSea,'Airport ICAO labels':airportLayer},{collapsed:true,position:'topright'}).addTo(map);

const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const cssCat=c=>({RAF:'raf',HOSTILE:'hostile',RECOGNISED:'recognised',UNKNOWN:'unknown'}[c]||'unknown');
const fmtAlt=n=>Number.isFinite(Number(n))?Number(n).toLocaleString()+' ft':'? ft';
const fmtSpeed=n=>n==null?'':' · '+Number(n).toLocaleString()+' kt';

let airports=null,airportLoading=false,airportError=false;
function csvRows(csv){const rows=[];let row=[],field='',quoted=false;for(let i=0;i<csv.length;i++){const ch=csv[i];if(ch==='"'){if(quoted&&csv[i+1]==='"'){field+='"';i++}else quoted=!quoted}else if(ch===','&&!quoted){row.push(field);field=''}else if((ch==='\n'||ch==='\r')&&!quoted){if(ch==='\r'&&csv[i+1]==='\n')i++;row.push(field);if(row.length>1)rows.push(row);row=[];field=''}else field+=ch}if(field||row.length){row.push(field);rows.push(row)}return rows}
async function loadAirports(){if(airports||airportLoading||airportError)return;airportLoading=true;try{const r=await fetch('https://raw.githubusercontent.com/davidmegginson/ourairports-data/main/airports.csv',{cache:'force-cache'});if(!r.ok)throw Error('HTTP '+r.status);const rows=csvRows(await r.text()),header=rows.shift(),ix=n=>header.indexOf(n),ident=ix('ident'),gps=ix('gps_code'),type=ix('type'),lat=ix('latitude_deg'),lon=ix('longitude_deg'),name=ix('name'),iata=ix('iata_code');airports=[];for(const row of rows){const t=row[type],code=((gps>=0?row[gps]:'')||row[ident]||'').trim().toUpperCase(),la=Number(row[lat]),lo=Number(row[lon]);if(!['large_airport','medium_airport','small_airport'].includes(t)||!/^[A-Z]{4}$/.test(code)||!Number.isFinite(la)||!Number.isFinite(lo))continue;airports.push({lat:la,lon:lo,code,type:t,name:row[name],iata:iata>=0?row[iata]:''})}renderAirports()}catch(e){airportError=true;console.warn('Airport labels unavailable:',e)}finally{airportLoading=false}}
function renderAirports(){airportLayer.clearLayers();if(!map.hasLayer(airportLayer))return;const z=map.getZoom();if(z<6||!airports)return;const bounds=map.getBounds().pad(.1),max=z<9?160:z<12?350:650;let shown=0;for(const a of airports){if(z<9&&a.type!=='large_airport')continue;if(z<12&&a.type==='small_airport')continue;if(!bounds.contains([a.lat,a.lon]))continue;L.marker([a.lat,a.lon],{icon:L.divIcon({className:'',html:'<span class="icao-label">'+a.code+'</span>',iconSize:[48,18],iconAnchor:[24,9]}),interactive:true}).bindPopup('<b>'+esc(a.code)+'</b> — '+esc(a.name)+'<br>IATA: '+esc(a.iata||'N/A')).addTo(airportLayer);if(++shown>=max)break}}
map.on('moveend zoomend',()=>{if(map.getZoom()>=6&&!airports)loadAirports();renderAirports()});
map.on('overlayadd',e=>{if(e.layer===airportLayer){loadAirports();renderAirports()}});

const routeLayer=L.layerGroup().addTo(map);let selectedTrack=null;
async function showRoute(id){selectedTrack=String(id);routeLayer.clearLayers();try{const r=await fetch('/api/route/'+encodeURIComponent(selectedTrack),{cache:'no-store'});if(!r.ok)throw Error('Track unavailable');const j=await r.json();const pts=(j.points||[]).map(p=>[p.lat,p.lon]);if(pts.length>1){const line=L.polyline(pts,{color:'#00f5ff',weight:3,opacity:.95,dashArray:'8 5'}).addTo(routeLayer);map.fitBounds(line.getBounds(),{padding:[45,45],maxZoom:10})}else if(pts.length===1)map.setView(pts[0],8);document.getElementById('diag').textContent='Observed route: '+pts.length+' points (last 15 minutes). Destination not verified.'}catch(e){document.getElementById('diag').textContent='Route unavailable: '+String(e)}}
window.showRoute=showRoute;
const trackLayer=L.layerGroup().addTo(map),markers=new Map();let lastMarkerCount=0;let data=[],activeFilter='ALL',lastSnapshotAt=0,mrpOnly=false;
function matches(c){const q=document.getElementById('search').value.trim().toUpperCase();if(mrpOnly&&!c.is_mrp)return false;if(activeFilter!=='ALL'&&c.category!==activeFilter)return false;return !q||[c.callsign,c.force,c.status,c.tag,c.aircraft].join(' ').toUpperCase().includes(q)}
// Transparent, recolourable top-down aircraft silhouette; north/up = heading zero.
const planeSvg='<svg viewBox="0 0 48 48" aria-hidden="true"><path d="M24 2c-2 0-3 3-3 6v13L5 30v6l16-5v9l-5 3v3l8-2 8 2v-3l-5-3v-9l16 5v-6l-16-9V8c0-3-1-6-3-6Z"/><path class="shine" d="M23 7v29"/></svg>';
function markerIcon(c){const stale=Number(c.age_s)>22?' stale':'';const heading=Number(c.heading)||0;return L.divIcon({className:'',html:`<div class="plane-marker ${cssCat(c.category)}${stale}" style="transform:rotate(${heading}deg)">${planeSvg}</div>`,iconSize:[28,28],iconAnchor:[14,14]})}
function popupHtml(c){return `<b>${esc(c.callsign)}</b><br>${esc(c.force)} · ${esc(c.category)}<br>Aircraft ID ${esc(c.aircraft??'?')} · ${fmtAlt(c.alt_ft)}${fmtSpeed(c.speed_kt)}<br>HDG ${esc(c.heading)}°${c.gear?' · gear '+esc(c.gear):''}<br>${Number(c.lat).toFixed(5)}, ${Number(c.lon).toFixed(5)}<br>track age ${esc(c.age_s)} s · source ${esc(c.source)}<br>RAF verified: ${c.raf_verified?'YES':'NO'}<br>Recent route points: ${esc(c.observed_route_points??0)}<br>Nearest: ${c.nearest_contact?esc(c.nearest_contact.distance_nm)+' NM':'unavailable'}<br>Tap aircraft to display observed route`}
function syncMarkers(){
 const wanted=new Set(),bounds=map.getBounds().pad(.15);
 let shown=0;const limit=lowMemory?350:2000;
 for(const c of data){
  if(!matches(c)||!bounds.contains([c.lat,c.lon])||shown>=limit)continue;
  shown++;wanted.add(c.id);let m=markers.get(c.id);
  const signature=[Math.round(c.heading/5),c.category,Number(c.age_s)>22].join(':');
  if(!m){m=L.marker([c.lat,c.lon],{icon:markerIcon(c),pane:'radarPane',riseOnHover:true}).addTo(trackLayer);m._sentrySignature=signature;markers.set(c.id,m)}
  else{m.setLatLng([c.lat,c.lon]);if(m._sentrySignature!==signature){m.setIcon(markerIcon(c));m._sentrySignature=signature}}
  m.bindPopup(popupHtml(c));m.off('click');m.on('click',()=>showRoute(c.id));
 }
 for(const [id,m] of markers){if(!wanted.has(id)){trackLayer.removeLayer(m);markers.delete(id)}}
 lastMarkerCount=shown;
}
map.on('moveend zoomend',()=>syncMarkers());
function renderList(){const list=document.getElementById('list');list.textContent='';const filtered=data.filter(matches),limit=120;for(const c of filtered.slice(0,limit)){const d=document.createElement('div');d.className='contact';const r=document.createElement('div');r.className='csrow';const sig=document.createElement('i');sig.className='sig';sig.style.background=`var(--${cssCat(c.category)})`;const cs=document.createElement('div');cs.className='cs';cs.textContent=c.callsign;cs.title=c.callsign;const age=document.createElement('div');age.className='age';age.textContent=c.age_s+'s';r.append(sig,cs,age);const meta=document.createElement('div');meta.className='meta';meta.textContent=`${c.force} · AC ${c.aircraft??'?'} · ${fmtAlt(c.alt_ft)}${fmtSpeed(c.speed_kt)}`;d.append(r,meta);d.onclick=()=>{const m=markers.get(c.id);map.setView([c.lat,c.lon],Math.max(map.getZoom(),7));if(m)m.openPopup();showRoute(c.id)};list.appendChild(d)}if(filtered.length>limit){const more=document.createElement('div');more.className='more';more.textContent=`${filtered.length-limit} more tracks — narrow the search/filter`;list.appendChild(more)}document.getElementById('tracks').textContent=`${filtered.length}/${data.length} tracks`}
function render(){syncMarkers();renderList()}
function updateCounts(j){const c=j.counts||{};document.getElementById('n-all').textContent=data.length;document.getElementById('mrp-count').textContent=data.filter(c=>c.is_mrp).length;document.getElementById('n-raf').textContent=c.RAF||0;document.getElementById('n-hostile').textContent=c.HOSTILE||0;document.getElementById('n-recognised').textContent=c.RECOGNISED||0;document.getElementById('n-unknown').textContent=c.UNKNOWN||0}
async function refresh(){try{const r=await fetch('/api/radar',{cache:'no-store'});if(!r.ok)throw Error('HTTP '+r.status);const j=await r.json(),s=j.source_state||{};data=j.contacts||[];updateCounts(j);const good=s.map_state==='connected';document.getElementById('feed').textContent=good?'GLOBAL /map LIVE':`GLOBAL /map ${s.map_state||'?'}`;document.getElementById('feed').className='pill '+(good?'live':'bad');document.getElementById('snapshot').textContent=`snapshot ${s.map_user_count??s.server_user_count??'?'}`;lastSnapshotAt=Date.now();const ages=data.map(x=>Number(x.age_s)).filter(Number.isFinite);const newest=ages.length?Math.min(...ages):null;document.getElementById('fresh').textContent=newest==null?'age ?':`age ${newest.toFixed(0)}s`;const kb=s.map_last_response_bytes!=null?Math.round(s.map_last_response_bytes/1024):'?';document.getElementById('diag').textContent=`/map HTTP ${s.map_last_http_status??'?'} · snapshots ${s.map_poll_successes??0} · users ${s.map_last_users_in_response??0} · ${kb} KB · stored tracks ${data.length}`;render()}catch(e){const f=document.getElementById('feed');f.textContent='RADAR API ERROR';f.className='pill bad';document.getElementById('diag').textContent=String(e)}}

document.getElementById('mrp-only').addEventListener('change',e=>{mrpOnly=e.target.checked;render()});document.getElementById('search').addEventListener('input',render);document.getElementById('clear').onclick=()=>{document.getElementById('search').value='';activeFilter='ALL';document.querySelectorAll('.filter').forEach(x=>x.classList.toggle('active',x.dataset.f==='ALL'));render()};document.querySelectorAll('.filter').forEach(b=>b.onclick=()=>{activeFilter=b.dataset.f;document.querySelectorAll('.filter').forEach(x=>x.classList.toggle('active',x===b));render()});document.getElementById('fit').onclick=()=>{const pts=data.filter(matches).map(c=>[c.lat,c.lon]);if(pts.length)map.fitBounds(pts,{padding:[35,35],maxZoom:6})};document.getElementById('collapse').onclick=()=>{const hud=document.getElementById('hud'),c=hud.classList.toggle('collapsed');document.getElementById('collapse').textContent=c?'+':'−';setTimeout(()=>map.invalidateSize(),120)};
refresh();setInterval(()=>{if(!document.hidden)refresh()},lowMemory?15000:10000);
</script></body></html>'''


async def radar_page(request):
    key = os.getenv("CARTO_BASEMAPS_API_KEY", "").strip()
    # Browser tile requests necessarily expose the key; restrict it to the radar domain.
    query = "?key=" + quote(key, safe="") if key else ""
    html = RADAR_HTML.replace("__CARTO_KEY_QUERY__", query)
    return web.Response(text=html, content_type="text/html", headers={"Cache-Control": "no-store"})
