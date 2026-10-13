"""Tiny browser-rendered world map for contacts already present in SENTRY memory."""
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
#hud{position:absolute;z-index:1000;top:12px;left:12px;width:min(410px,calc(100% - 24px));background:rgba(3,12,5,.94);border:1px solid #3ac45b;border-radius:10px;box-shadow:0 0 24px #000;padding:12px;box-sizing:border-box}
h1{font-size:17px;margin:0 0 4px;color:#7cff96;letter-spacing:.06em}.sub{font-size:11px;opacity:.72;margin-bottom:8px}.row{display:flex;gap:8px;align-items:center;flex-wrap:wrap}.pill{border:1px solid #315d3a;border-radius:999px;padding:3px 7px;background:#08140a}input{flex:1;min-width:130px;background:#071009;color:#eaffed;border:1px solid #315d3a;border-radius:7px;padding:7px}.status{margin-top:8px;font-family:ui-monospace,monospace;font-size:12px}.list{margin-top:8px;max-height:210px;overflow:auto;border-top:1px solid #24442a}.contact{padding:7px 2px;border-bottom:1px solid #162d1b;cursor:pointer}.contact:hover{background:#0a190d}.cs{font-weight:700;color:#fff}.meta{font-size:11px;opacity:.72}.legend{margin-top:8px;border-top:1px solid #24442a;padding-top:7px;font-size:11px;line-height:1.6}.sw{display:inline-block;width:18px;height:3px;margin-right:6px;vertical-align:middle}.sw.land{background:#74ff90}.sw.coast{background:#d5ffe0}.sw.sea{height:8px;background:rgba(44,136,255,.45);border:1px solid #4fa3ff}.icao-label{background:rgba(2,12,6,.86);border:1px solid #63f59a;border-radius:4px;color:#b6ffd0;font:bold 11px ui-monospace,monospace;padding:2px 4px;white-space:nowrap;box-shadow:0 1px 4px #000}.leaflet-popup-content-wrapper,.leaflet-popup-tip{background:#071009;color:#eaffed}.leaflet-control-attribution{font-size:9px}.leaflet-control-layers{background:rgba(3,12,5,.92);color:#d7ffdc;border:1px solid #315d3a}
</style>
</head><body><div id="map"></div><div id="hud">
<h1>RAF SENTRY — GLOBAL GEOFS RADAR</h1>
<div class="sub">Experimental radar. Satellite imagery and territorial boundaries are separate layers; aircraft appear only after verified multiplayer telemetry.</div>
<div class="row"><span class="pill" id="count">0 contacts</span><span class="pill" id="state">starting</span><span class="pill" id="server">server ?</span></div>
<div class="row" style="margin-top:8px"><input id="search" placeholder="Search callsign / force / aircraft"></div>
<div class="status" id="diag"></div>
<div class="legend"><div><span class="sw land"></span>land borders</div><div><span class="sw coast"></span>coastline</div><div><span class="sw sea"></span>territorial sea (12 NM)</div></div>
<div class="list" id="list"></div></div>
<script src="https://unpkg.com/leaflet@1.9.4/dist/leaflet.js"></script>
<script>
const map=L.map('map',{worldCopyJump:true,preferCanvas:true}).setView([20,0],2);
const street=L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png',{maxZoom:18,attribution:'© OpenStreetMap contributors'});
const satellite=L.tileLayer('https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}',{maxZoom:19,attribution:'Tiles © Esri, Maxar, Earthstar Geographics and the GIS User Community'}).addTo(map);
const base=satellite;

// Explicit sovereign boundary overlays so the radar does not depend on a basemap style.
const borderPane=map.createPane('borderPane'); borderPane.style.zIndex=430; borderPane.style.pointerEvents='none';
const seaPane=map.createPane('seaPane'); seaPane.style.zIndex=420; seaPane.style.pointerEvents='none';
const radarPane=map.createPane('radarPane'); radarPane.style.zIndex=650;

const landBorders=L.layerGroup().addTo(map);
const coastlines=L.layerGroup().addTo(map);
const territorialSea=L.tileLayer.wms('https://geo.vliz.be/geoserver/MarineRegions/wms',{
  layers:'MarineRegions:eez_12nm',format:'image/png',transparent:true,version:'1.1.1',
  opacity:0.48,pane:'seaPane',attribution:'Marine Regions / VLIZ — Territorial Seas (12 NM)'
}).addTo(map);

async function loadGeoJSON(url,target,style){
 try{
  const r=await fetch(url,{cache:'force-cache'}); if(!r.ok)throw new Error(`HTTP ${r.status}`);
  const j=await r.json(); L.geoJSON(j,{pane:'borderPane',interactive:false,style}).addTo(target);
 }catch(e){console.warn('Boundary overlay failed:',url,e)}
}
loadGeoJSON('https://raw.githubusercontent.com/nvkelso/natural-earth-vector/master/geojson/ne_10m_admin_0_boundary_lines_land.geojson',landBorders,{color:'#65ff87',weight:1.25,opacity:.92});
loadGeoJSON('https://raw.githubusercontent.com/nvkelso/natural-earth-vector/master/geojson/ne_10m_coastline.geojson',coastlines,{color:'#dcffe4',weight:.85,opacity:.78});
L.control.layers({'Satellite imagery':satellite,'OpenStreetMap':street},{'Land borders':landBorders,'Coastline':coastlines,'Territorial sea (12 NM)':territorialSea,'Airport ICAO labels':airportLayer},{collapsed:true,position:'topright'}).addTo(map);

// Airport labels are loaded once on first useful zoom, and filtered to viewport.
// Source: OurAirports open dataset. Client-side only: zero extra Render RAM.
const airportLayer=L.layerGroup().addTo(map);
let airports=null, airportLoading=false, airportError=false;
function csvRows(csv){
 const rows=[];let row=[],field='',quoted=false;
 for(let i=0;i<csv.length;i++){const ch=csv[i];
  if(ch==='"'){if(quoted&&csv[i+1]==='"'){field+='"';i++}else quoted=!quoted}
  else if(ch===','&&!quoted){row.push(field);field=''}
  else if((ch==='\\n'||ch==='\\r')&&!quoted){if(ch==='\\r'&&csv[i+1]==='\\n')i++;row.push(field);if(row.length>1)rows.push(row);row=[];field=''}
  else field+=ch;
 }
 if(field||row.length){row.push(field);rows.push(row)}return rows;
}
async function loadAirports(){
 if(airports||airportLoading||airportError)return;
 airportLoading=true;
 try{
  const response=await fetch('https://raw.githubusercontent.com/datasets/airport-codes/master/data/airport-codes.csv');
  if(!response.ok)throw Error('Airport dataset HTTP '+response.status);
  const rows=csvRows(await response.text()),header=rows.shift();
  const ix=name=>header.indexOf(name), ident=ix('ident'),icao=ix('gps_code'),type=ix('type'),latlon=ix('coordinates'),name=ix('name'),iata=ix('iata_code');
  if([ident,icao,type,latlon,name,iata].some(n=>n<0))throw Error('Airport dataset schema changed');
  airports=[];
  for(const row of rows){
   const t=row[type],code=(row[icao]||row[ident]||'').trim().toUpperCase();
   if(!['large_airport','medium_airport','small_airport'].includes(t)||!/^[A-Z]{4}$/.test(code))continue;
   const pair=(row[latlon]||'').split(',').map(Number);
   if(pair.length!==2||!Number.isFinite(pair[0])||!Number.isFinite(pair[1]))continue;
   airports.push({lat:pair[1],lon:pair[0],code,type:t,name:row[name],iata:row[iata]});
  }
  renderAirports();
 }catch(e){airportError=true;console.warn('Airport labels unavailable:',e)}
 finally{airportLoading=false}
}
function renderAirports(){
 airportLayer.clearLayers();if(!map.hasLayer(airportLayer))return;
 const z=map.getZoom();if(z<6||!airports)return;
 const bounds=map.getBounds().pad(.1),max=z<9?200:z<12?450:850;
 let shown=0;
 for(const a of airports){
  if(z<9&&a.type!=='large_airport')continue;
  if(z<12&&a.type==='small_airport')continue;
  if(!bounds.contains([a.lat,a.lon]))continue;
  const marker=L.marker([a.lat,a.lon],{icon:L.divIcon({className:'',html:'<span class="icao-label">'+a.code+'</span>',iconSize:[48,18],iconAnchor:[24,9]}),interactive:true});
  marker.bindPopup('<b>'+esc(a.code)+'</b> — '+esc(a.name)+'<br>IATA: '+esc(a.iata||'N/A')+'<br>'+a.lat.toFixed(5)+', '+a.lon.toFixed(5));
  marker.addTo(airportLayer);if(++shown>=max)break;
 }
}
map.on('moveend zoomend',()=>{if(map.getZoom()>=6&&!airports)loadAirports();renderAirports()});
const layer=L.layerGroup().addTo(map), markers=new Map(); let data=[];
const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
function visible(c){const q=document.getElementById('search').value.trim().toUpperCase();return !q||[c.callsign,c.force,c.status,c.aircraft].join(' ').toUpperCase().includes(q)}
function render(){layer.clearLayers();markers.clear();const list=document.getElementById('list');list.textContent='';let shown=0;
 for(const c of data){if(!visible(c))continue;shown++;const icon=L.divIcon({className:'',html:`<div style="transform:rotate(${Number(c.heading)||0}deg);font-size:20px;text-shadow:0 0 3px #000;color:#ffef7a">▲</div>`,iconSize:[20,20],iconAnchor:[10,10]});const m=L.marker([c.lat,c.lon],{icon,pane:'radarPane'}).addTo(layer);markers.set(c.id,m);m.bindPopup(`<b>${esc(c.callsign)}</b><br>${esc(c.force)} — ${esc(c.status)}<br>AC ${esc(c.aircraft)} · ${Number(c.alt_ft).toLocaleString()} ft · HDG ${esc(c.heading)}°<br>${c.lat.toFixed(4)}, ${c.lon.toFixed(4)}<br>age ${esc(c.age_s)} s`);
 const d=document.createElement('div');d.className='contact';const a=document.createElement('div');a.className='cs';a.textContent=c.callsign;const b=document.createElement('div');b.className='meta';b.textContent=`${c.force} · AC ${c.aircraft ?? '?'} · ${Number(c.alt_ft).toLocaleString()} ft · ${c.age_s}s`;d.append(a,b);d.onclick=()=>{map.setView([c.lat,c.lon],Math.max(map.getZoom(),6));m.openPopup()};list.appendChild(d)}
 document.getElementById('count').textContent=`${shown}/${data.length} contacts`}
async function refresh(){try{const r=await fetch('/api/radar',{cache:'no-store'}),j=await r.json();data=j.contacts||[];const s=j.source_state||{};document.getElementById('state').textContent=s.my_id_assigned?(s.state||'unknown'):'NO GEOFS SESSION';document.getElementById('server').textContent=`server ${s.server_user_count ?? '?'}`;document.getElementById('diag').textContent=`HTTP ${s.last_http_status ?? '?'} · polls ${s.poll_successes ?? 0} · myId ${s.my_id_assigned?'yes':'no'} · payload ${s.last_response_bytes ?? 0} B · keys ${(s.last_response_keys||[]).join(',')}`;render()}catch(e){document.getElementById('state').textContent='radar API error'}}
document.getElementById('search').addEventListener('input',render);refresh();setInterval(refresh,2000);
</script></body></html>'''


async def radar_page(request):
    return web.Response(text=RADAR_HTML, content_type="text/html", headers={"Cache-Control": "no-store"})
