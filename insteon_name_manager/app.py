#!/usr/bin/env python3
"""Insteon Name Manager — HA add-on. Stdlib only.
Union grid over three locations: HA device registry, inventory CSV file,
and imported web CSV (connect.insteon.com extract). Three sync-status
columns show presence + name in each location. Push device name_by_user +
entity friendly names (never entity_ids), pull HA names back into grid/CSV.
Dry-run preview before both directions.
"""
import base64, csv, hashlib, io, json, os, re, socket, ssl, struct, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

DATA = os.environ.get("DATA_DIR", "/data")
CSV_PATH = os.path.join(DATA, "insteon_inventory.csv")
WEB_PATH = os.path.join(DATA, "insteon_web.csv")
SEED = os.path.join(os.path.dirname(os.path.abspath(__file__)), "seed.csv")
WEB_SEED = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web_seed.csv")
PORT = int(os.environ.get("PORT", "8099"))
HA_WS = os.environ.get("HA_WS_URL", "ws://supervisor/core/websocket")
HA_TOKEN = os.environ.get("SUPERVISOR_TOKEN") or os.environ.get("HA_TOKEN", "")
MOCK = os.environ.get("INSTEON_MOCK") == "1"
COLUMNS = ["#", "Room", "Name", "Address", "Type", "Full Name", "Note", "PLM DB"]
lock = threading.Lock()

def norm_addr(a):
    return re.sub(r"[^0-9a-f]", "", (a or "").lower())

def ensure_csv():
    os.makedirs(os.path.join(DATA, "backups"), exist_ok=True)
    if not os.path.exists(CSV_PATH) and os.path.exists(SEED):
        with open(SEED, "rb") as f, open(CSV_PATH, "wb") as g:
            g.write(f.read())
    if not os.path.exists(WEB_PATH) and os.path.exists(WEB_SEED):
        with open(WEB_SEED, "rb") as f, open(WEB_PATH, "wb") as g:
            g.write(f.read())
    if not os.path.exists(CSV_PATH):
        with open(CSV_PATH, "w", newline="", encoding="utf-8") as f:
            csv.writer(f).writerow(COLUMNS)

def backup(tag):
    ensure_csv()
    if os.path.exists(CSV_PATH):
        dst = os.path.join(DATA, "backups", f"insteon_inventory.{tag}-{time.strftime('%Y%m%d-%H%M%S')}.csv")
        with open(CSV_PATH, "rb") as f, open(dst, "wb") as g:
            g.write(f.read())
        return os.path.basename(dst)
    return None

def read_rows():
    ensure_csv()
    with open(CSV_PATH, newline="", encoding="utf-8-sig") as f:
        rdr = csv.DictReader(f)
        cols = [c for c in (rdr.fieldnames or COLUMNS) if c]
        rows = [{c: (r.get(c) or "") for c in cols} for r in rdr]
    return cols, rows

def write_rows(cols, rows):
    ensure_csv()
    tmp = CSV_PATH + ".tmp"
    with open(tmp, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        for r in rows:
            w.writerow({c: r.get(c, "") for c in cols})
    os.replace(tmp, CSV_PATH)

# ---------- minimal websocket client (RFC6455, client-masked) ----------
class WS:
    def __init__(self, url, token, timeout=30):
        u = urlparse(url)
        self.sock = socket.create_connection((u.hostname, u.port or (443 if u.scheme == "wss" else 80)), timeout=timeout)
        if u.scheme == "wss":
            self.sock = ssl.create_default_context().wrap_socket(self.sock, server_hostname=u.hostname)
        key = base64.b64encode(os.urandom(16)).decode()
        path = u.path or "/"
        req = (f"GET {path} HTTP/1.1\r\nHost: {u.hostname}\r\nUpgrade: websocket\r\n"
               f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n")
        self.sock.sendall(req.encode())
        buf = b""
        while b"\r\n\r\n" not in buf:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise ConnectionError("websocket handshake closed")
            buf += chunk
        head, self.buf = buf.split(b"\r\n\r\n", 1)
        if b" 101" not in head.split(b"\r\n")[0]:
            raise ConnectionError(f"websocket handshake failed: {head.splitlines()[0]!r}")
        self.token = token
        self.mid = 0
        msg = self.recv()
        if msg.get("type") == "auth_required":
            self.send({"type": "auth", "access_token": token})
            msg = self.recv()
            if msg.get("type") != "auth_ok":
                raise ConnectionError(f"HA auth failed: {msg.get('type')}")

    def send(self, obj):
        data = json.dumps(obj).encode()
        mask = os.urandom(4)
        n = len(data)
        hdr = bytearray([0x81])
        if n < 126:
            hdr.append(0x80 | n)
        elif n < 65536:
            hdr.append(0x80 | 126); hdr += struct.pack(">H", n)
        else:
            hdr.append(0x80 | 127); hdr += struct.pack(">Q", n)
        hdr += mask
        self.sock.sendall(bytes(hdr) + bytes(b ^ mask[i % 4] for i, b in enumerate(data)))

    def _read(self, n):
        while len(self.buf) < n:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise ConnectionError("websocket closed")
            self.buf += chunk
        out, self.buf = self.buf[:n], self.buf[n:]
        return out

    def recv(self):
        payload = b""
        while True:
            b0, b1 = self._read(2)
            fin, op = b0 & 0x80, b0 & 0x0F
            ln = b1 & 0x7F
            if ln == 126:
                ln = struct.unpack(">H", self._read(2))[0]
            elif ln == 127:
                ln = struct.unpack(">Q", self._read(8))[0]
            if b1 & 0x80:
                mask = self._read(4)
                data = bytes(c ^ mask[i % 4] for i, c in enumerate(self._read(ln)))
            else:
                data = self._read(ln)
            if op == 9:  # ping -> pong
                self.sock.sendall(bytes([0x8A, 0x80]) + os.urandom(4))
                continue
            if op == 8:
                raise ConnectionError("websocket closed by HA")
            payload += data
            if fin:
                return json.loads(payload.decode())

    def cmd(self, type_, **kw):
        self.mid += 1
        mid = self.mid
        self.send({"id": mid, "type": type_, **kw})
        while True:
            msg = self.recv()
            if msg.get("id") == mid:
                if not msg.get("success", True):
                    raise RuntimeError(f"{type_}: {msg.get('error')}")
                return msg.get("result")

    def close(self):
        try: self.sock.close()
        except Exception: pass

def ha_registries():
    if MOCK:
        _, rows = read_rows()
        devices, entities = [], []
        for i, r in enumerate(rows[:70]):
            did = f"mockdev{i}"
            devices.append({"id": did, "name": f"Insteon {r['Address']}", "name_by_user": None,
                            "identifiers": [["insteon", r["Address"].lower()]], "manufacturer": "Insteon"})
            entities.append({"entity_id": f"light.insteon_{norm_addr(r['Address'])}", "device_id": did,
                             "platform": "insteon", "name": None, "original_name": f"Insteon {r['Address']}",
                             "entity_category": None})
        return devices, entities
    ws = WS(HA_WS, HA_TOKEN)
    try:
        devices = ws.cmd("config/device_registry/list")
        entities = ws.cmd("config/entity_registry/list")
        return devices, entities
    finally:
        ws.close()

def dotted(a):
    n = norm_addr(a)
    return ".".join(n[i:i+2] for i in range(0, len(n), 2)) if n else (a or "")

def read_web():
    """Imported web CSV (connect.insteon.com extract). Flexible headers."""
    ensure_csv()
    if not os.path.exists(WEB_PATH):
        return {}
    with open(WEB_PATH, newline="", encoding="utf-8-sig") as f:
        rdr = csv.DictReader(f)
        out = {}
        for r in rdr:
            addr = (r.get("DeviceInsteonID") or r.get("Insteon ID") or r.get("Address")
                    or r.get("Insteon Address") or "")
            key = norm_addr(addr)
            if not key:
                continue
            out[key] = {"address": dotted(addr),
                        "name": (r.get("DeviceName") or r.get("Device Name") or r.get("Name") or "").strip(),
                        "rooms": (r.get("Rooms") or r.get("Room") or "").strip(),
                        "model": (r.get("Model") or "").strip(),
                        "part": (r.get("PartNumber") or r.get("Part #") or r.get("Type") or "").strip()}
        return out

def suggested_row(addr_key, ha_name, web):
    rooms = [x.strip() for x in (web.get("rooms", "") if web else "").split(",")
             if x.strip() and x.strip().lower() != "favorites"]
    name = (web.get("name") if web else "") or ha_name or ""
    return {"#": "", "Room": rooms[0] if rooms else "", "Name": name,
            "Address": dotted(addr_key), "Type": (web.get("part") if web else "") or "",
            "Full Name": name, "Note": "added from union grid", "PLM DB": ""}

def match(rows):
    """Full union of HA registry, file rows, and web rows, keyed by address."""
    devices, entities = ha_registries()
    ha_by_addr = {}
    for d in devices:
        for ident in d.get("identifiers") or []:
            if isinstance(ident, (list, tuple)) and len(ident) >= 2 and str(ident[0]).lower() == "insteon":
                ha_by_addr[norm_addr(str(ident[1]))] = d
    ents_by_dev = {}
    for e in entities:
        if e.get("device_id"):
            ents_by_dev.setdefault(e["device_id"], []).append(e)
    web_by_addr = read_web()
    file_by_addr, file_order = {}, []
    for r in rows:
        key = norm_addr(r.get("Address", ""))
        if key and key not in file_by_addr:
            file_by_addr[key] = r
            file_order.append(key)
    keys = file_order + sorted((set(ha_by_addr) | set(web_by_addr)) - set(file_by_addr))
    out = []
    for key in keys:
        d, r, w = ha_by_addr.get(key), file_by_addr.get(key), web_by_addr.get(key)
        ha_name = (d.get("name_by_user") or d.get("name") or "") if d else ""
        item = {"address": dotted(key), "in_ha": bool(d), "in_file": bool(r),
                "in_web": bool(w), "matched": bool(d and r),
                "ha_name": ha_name, "ha_device_name": ha_name,
                "file_name": (r.get("Full Name", "") if r else ""),
                "web_name": (w.get("name", "") if w else ""),
                "web": w, "row": r or suggested_row(key, ha_name, w),
                "entities": []}
        if d:
            item["device_id"] = d["id"]
            item["entities"] = [{"entity_id": e["entity_id"],
                                 "name": e.get("name") or e.get("original_name") or "",
                                 "platform": e.get("platform"),
                                 "entity_category": e.get("entity_category")}
                                for e in ents_by_dev.get(d["id"], [])]
        out.append(item)
    stats = {"union": len(out), "ha": len(ha_by_addr), "file": len(file_by_addr),
             "web": len(web_by_addr),
             "all_three": sum(1 for i in out if i["in_ha"] and i["in_file"] and i["in_web"]),
             "csv_rows": len(rows),
             "matched": sum(1 for i in out if i["matched"]),
             "unmatched": sum(1 for i in out if i["in_file"] and not i["in_ha"]),
             "ha_insteon_devices": len(ha_by_addr)}
    return out, stats

def rename_entities_for(item, full_name):
    """Entities to rename: Insteon-platform, no entity_category; if several,
    only those with generic/address-like names (keypad buttons keep theirs)."""
    ents = [e for e in item.get("entities", []) if e["platform"] == "insteon" and not e["entity_category"]]
    if len(ents) <= 1:
        return ents
    main = [e for e in ents if e["name"].strip().lower() == "main"]
    if main:
        return main[:1]
    addr = norm_addr(item["row"].get("Address", ""))
    generic = [e for e in ents if addr in norm_addr(e["name"]) or "insteon" in e["name"].lower()
               or e["name"].strip().lower() in ("", "light", "switch", "fan", "top")]
    return generic[:1] or ents[:1]

PAGE = r"""<!doctype html><html><head><meta charset=utf-8><title>Insteon Name Manager</title>
<style>body{font-family:system-ui,sans-serif;margin:16px;background:#111;color:#eee}
button{background:#2b6cb0;color:#fff;border:0;padding:8px 14px;border-radius:6px;cursor:pointer;margin-right:8px}
button.warn{background:#975a16}button.mini{padding:2px 8px;font-size:12px}
table{border-collapse:collapse;font-size:13px;margin-top:12px}
td,th{border:1px solid #444;padding:3px 6px;vertical-align:top}input{background:#222;color:#eee;border:0;width:100%;min-width:60px}
input.full{min-width:180px;font-weight:600}input:disabled{opacity:.45}
.yes{color:#7ee787;font-weight:700}.no{color:#f85149;font-weight:700}
tr.notfile{background:#1d2433}tr.notha{background:#2a1d1d}.small{color:#aaa;font-size:12px}
#modal{display:none;position:fixed;inset:5% 8%;background:#1c1c1c;border:1px solid #555;overflow:auto;padding:16px;z-index:9}
</style></head><body>
<h2>Insteon Name Manager</h2>
<div id=stats class=small>loading…</div><p>
<input type=file id=up accept=.csv style="width:auto">
<button onclick=upload()>Upload inventory CSV</button>
<input type=file id=upweb accept=.csv style="width:auto">
<button onclick=uploadWeb()>Import web CSV</button></p><p>
<button onclick=save()>Save grid to CSV</button>
<button onclick="location='api/download'">Download CSV</button>
<button class=warn onclick=preview('push')>Push names to HA…</button>
<button class=warn onclick=preview('pull')>Pull names from HA…</button>
<span id=msg class=small></span></p>
<div class=small>Every row is one address in the union of HA, file, and web. ✓/— columns show where it exists and the name there. Rows not in the file show suggested values; Add to file, then Save. Push skips rows not in HA (nothing to rename) and rows not in the file. Entity IDs are never changed. Both directions preview first; files are backed up before every overwrite.</div>
<table id=grid></table>
<div id=modal></div>
<script>
let COLS=[],ITEMS=[];
const $=id=>document.getElementById(id);
const esc=s=>(s||'').replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/"/g,'&quot;');
function status(present,name){return present?`<span class=yes>✓</span> ${esc(name)}`:'<span class=no>—</span>'}
async function load(){const r=await fetch('api/rows');const d=await r.json();
 if(d.error){$('stats').textContent='Error: '+d.error;return}
 COLS=d.columns;ITEMS=d.items;const s=d.stats;
 $('stats').textContent=`Union ${s.union} addresses · In HA ${s.ha} · In File ${s.file} · In Web ${s.web} · all three ${s.all_three}`;
 let h='<tr><th>Address</th><th>In HA</th><th>In File</th><th>In Web</th>'+COLS.filter(c=>c!='Address').map(c=>`<th>${c}</th>`).join('')+'<th>Entities</th></tr>';
 ITEMS.forEach((it,i)=>{
  h+=`<tr class="${it.in_file?(it.in_ha?'':'notha'):'notfile'}"><td>${it.address}</td>`
  +`<td>${status(it.in_ha,it.ha_name)}</td>`
  +`<td>${status(it.in_file,it.file_name)}${it.in_file?'':` <button class=mini onclick=addToFile(${i})>Add to file</button>`}</td>`
  +`<td>${status(it.in_web,it.web_name)}${it.web&&it.web.rooms?`<div class=small>${esc(it.web.rooms)}</div>`:''}</td>`
  +COLS.filter(c=>c!='Address').map(c=>`<td><input data-i=${i} data-c="${c}" ${it.in_file?'':'disabled'} class="${c=='Full Name'?'full':''}" value="${esc(it.row[c])}"></td>`).join('')
  +`<td class=small>${(it.entities||[]).map(e=>e.entity_id).join('<br>')}</td></tr>`});
 $('grid').innerHTML=h;}
function addToFile(i){ITEMS[i].in_file=true;ITEMS[i].file_name=ITEMS[i].row['Full Name'];
 document.querySelectorAll(`#grid input[data-i="${i}"]`).forEach(x=>x.disabled=false);
 $('msg').textContent=ITEMS[i].address+' added to grid; edit then Save to write the CSV.';loadSoft(i)}
function loadSoft(i){/* keep edits: only re-render status cell via full collect+render */
 const rows=collectAll();ITEMS.forEach((it,j)=>it.row=rows[j]);renderKeep()}
function renderKeep(){const keep=ITEMS;$('grid').innerHTML='';loadFrom(keep)}
function loadFrom(items){/* re-render without refetch */
 let h='<tr><th>Address</th><th>In HA</th><th>In File</th><th>In Web</th>'+COLS.filter(c=>c!='Address').map(c=>`<th>${c}</th>`).join('')+'<th>Entities</th></tr>';
 items.forEach((it,i)=>{h+=`<tr class="${it.in_file?(it.in_ha?'':'notha'):'notfile'}"><td>${it.address}</td>`
  +`<td>${status(it.in_ha,it.ha_name)}</td><td>${status(it.in_file,it.row['Full Name'])}${it.in_file?'':` <button class=mini onclick=addToFile(${i})>Add to file</button>`}</td>`
  +`<td>${status(it.in_web,it.web_name)}</td>`
  +COLS.filter(c=>c!='Address').map(c=>`<td><input data-i=${i} data-c="${c}" ${it.in_file?'':'disabled'} class="${c=='Full Name'?'full':''}" value="${esc(it.row[c])}"></td>`).join('')
  +`<td class=small>${(it.entities||[]).map(e=>e.entity_id).join('<br>')}</td></tr>`});
 $('grid').innerHTML=h}
function collectAll(){const rows=ITEMS.map(it=>({...it.row}));
 document.querySelectorAll('#grid input[data-i]').forEach(inp=>rows[inp.dataset.i][inp.dataset.c]=inp.value);
 rows.forEach((r,i)=>r.Address=ITEMS[i].address);return rows}
function collect(){const rows=collectAll();return rows.filter((r,i)=>ITEMS[i].in_file)}
async function post(u,b){const r=await fetch(u,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(b)});return r.json()}
async function save(){const d=await post('api/save',{columns:COLS,rows:collect()});
 $('msg').textContent=d.error||`Saved ${d.rows} file rows (backup ${d.backup})`;load()}
async function upload(){const f=$('up').files[0];if(!f){alert('Choose an inventory CSV first');return}
 const d=await post('api/upload',{csv:await f.text()});
 $('msg').textContent=d.error||`Uploaded ${d.rows} inventory rows (backup ${d.backup})`;load()}
async function uploadWeb(){const f=$('upweb').files[0];if(!f){alert('Choose a web CSV first (Insteon export)');return}
 const d=await post('api/upload_web',{csv:await f.text()});
 $('msg').textContent=d.error||`Imported ${d.rows} web rows (backup ${d.backup})`;load()}
async function preview(kind){await post('api/save',{columns:COLS,rows:collect()});
 const d=await post('api/preview',{kind});
 if(d.error){alert(d.error);return}
 let h=`<h3>${kind=='push'?'Push file names to HA':'Pull HA names into file'} — preview</h3>
 <p class=small>Uncheck rows to skip. ${d.changes.length} change(s). Skipped: ${d.skipped_not_ha} file row(s) not in HA, ${d.skipped_not_file} union row(s) not in file.</p>
 <table><tr><th></th><th>Address</th><th>From</th><th>To</th><th>Entities renamed</th></tr>`;
 d.changes.forEach(c=>{h+=`<tr><td><input type=checkbox checked data-a="${c.address}"></td><td>${c.address}</td><td>${esc(c.from)}</td><td class=yes>${esc(c.to)}</td><td class=small>${(c.entities||[]).join('<br>')}</td></tr>`});
 h+=`</table><p><button onclick="apply('${kind}')">Apply checked</button> <button onclick="$('modal').style.display='none'">Cancel</button></p>`;
 $('modal').innerHTML=h;$('modal').style.display='block'}
async function apply(kind){const addrs=[...document.querySelectorAll('#modal input:checked')].map(x=>x.dataset.a);
 const d=await post('api/apply',{kind,addresses:addrs});$('modal').style.display='none';
 $('msg').textContent=d.error||`Applied ${d.applied} row(s)`+(d.errors&&d.errors.length?(' errors: '+d.errors.join('; ')):'');load()}
load();
</script></body></html>"""

class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def send_json(self, obj, code=200):
        body = json.dumps(obj).encode()
        self.send_response(code); self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)
    def body_json(self):
        n = int(self.headers.get("Content-Length", 0))
        return json.loads(self.rfile.read(n) or b"{}")
    def do_GET(self):
        p = urlparse(self.path).path.rstrip("/") or "/"
        try:
            if p == "/":
                body = PAGE.encode()
                self.send_response(200); self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)
            elif p.endswith("/api/rows") or p == "/api/rows":
                cols, rows = read_rows()
                items, stats = match(rows)
                self.send_json({"columns": cols, "items": items, "stats": stats})
            elif p.endswith("/api/download"):
                ensure_csv()
                body = open(CSV_PATH, "rb").read()
                self.send_response(200); self.send_header("Content-Type", "text/csv")
                self.send_header("Content-Disposition", "attachment; filename=insteon_inventory.csv")
                self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)
            elif p.endswith("/api/health"):
                self.send_json({"ok": True, "mock": MOCK})
            else:
                self.send_json({"error": "not found"}, 404)
        except Exception as e:
            self.send_json({"error": str(e)}, 500)
    def do_POST(self):
        p = urlparse(self.path).path
        try:
            d = self.body_json()
            with lock:
                if p.endswith("/api/save"):
                    cols = d.get("columns") or COLUMNS
                    b = backup("save"); write_rows(cols, d["rows"])
                    self.send_json({"rows": len(d["rows"]), "backup": b})
                elif p.endswith("/api/upload_web"):
                    rdr = csv.DictReader(io.StringIO(d["csv"]))
                    cols = [c for c in (rdr.fieldnames or []) if c]
                    if not ({"DeviceInsteonID", "Insteon ID", "Address"} & set(cols)):
                        raise ValueError(f"Web CSV must have DeviceInsteonID/Insteon ID column, got {cols}")
                    rows = list(rdr)
                    ensure_csv()
                    b = None
                    if os.path.exists(WEB_PATH):
                        b = f"insteon_web.upload-{time.strftime('%Y%m%d-%H%M%S')}.csv"
                        with open(WEB_PATH, "rb") as f, open(os.path.join(DATA, "backups", b), "wb") as g:
                            g.write(f.read())
                    with open(WEB_PATH, "w", newline="", encoding="utf-8") as f:
                        f.write(d["csv"])
                    self.send_json({"rows": len(rows), "backup": b})
                elif p.endswith("/api/upload"):
                    rdr = csv.DictReader(io.StringIO(d["csv"]))
                    cols = [c for c in (rdr.fieldnames or []) if c]
                    if "Address" not in cols or "Full Name" not in cols:
                        raise ValueError(f"CSV must have Address and Full Name columns, got {cols}")
                    rows = [{c: (r.get(c) or "") for c in cols} for r in rdr]
                    b = backup("upload"); write_rows(cols, rows)
                    self.send_json({"rows": len(rows), "backup": b})
                elif p.endswith("/api/preview"):
                    cols, rows = read_rows(); items, stats = match(rows); changes = []
                    for it in items:
                        if not it["matched"]:
                            continue
                        full = it["row"].get("Full Name", "").strip()
                        if d["kind"] == "push" and full and full != it["ha_device_name"]:
                            changes.append({"address": it["row"]["Address"], "from": it["ha_device_name"],
                                            "to": full,
                                            "entities": [e["entity_id"] for e in rename_entities_for(it, full)]})
                        elif d["kind"] == "pull" and it["ha_device_name"] and it["ha_device_name"] != full:
                            changes.append({"address": it["row"]["Address"], "from": full,
                                            "to": it["ha_device_name"], "entities": []})
                    self.send_json({"changes": changes, "stats": stats,
                                    "skipped_not_ha": sum(1 for i in items if i["in_file"] and not i["in_ha"]),
                                    "skipped_not_file": sum(1 for i in items if not i["in_file"])})
                elif p.endswith("/api/apply"):
                    cols, rows = read_rows(); items, stats = match(rows)
                    want = {norm_addr(a) for a in d.get("addresses", [])}
                    applied, errors = 0, []
                    if d["kind"] == "pull":
                        b = backup("pull")
                        for it in items:
                            if it["matched"] and norm_addr(it["row"]["Address"]) in want and it["ha_device_name"]:
                                it["row"]["Full Name"] = it["ha_device_name"]; applied += 1
                        write_rows(cols, [it["row"] for it in items if it["in_file"]])
                    else:
                        b = backup("push")
                        ws = None if MOCK else WS(HA_WS, HA_TOKEN)
                        try:
                            for it in items:
                                if not it["matched"] or norm_addr(it["row"]["Address"]) not in want:
                                    continue
                                full = it["row"].get("Full Name", "").strip()
                                if not full:
                                    continue
                                try:
                                    if ws:
                                        ws.cmd("config/device_registry/update",
                                               device_id=it["device_id"], name_by_user=full)
                                        for e in rename_entities_for(it, full):
                                            ws.cmd("config/entity_registry/update",
                                                   entity_id=e["entity_id"], name=full)
                                    applied += 1
                                except Exception as e:
                                    errors.append(f"{it['row']['Address']}: {e}")
                        finally:
                            if ws: ws.close()
                    self.send_json({"applied": applied, "errors": errors, "backup": b})
                else:
                    self.send_json({"error": "not found"}, 404)
        except Exception as e:
            self.send_json({"error": str(e)}, 500)

if __name__ == "__main__":
    ensure_csv()
    print(f"Insteon Name Manager on :{PORT} mock={MOCK} ws={HA_WS}", flush=True)
    ThreadingHTTPServer(("0.0.0.0", PORT), H).serve_forever()
