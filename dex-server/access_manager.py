#!/usr/bin/env python3
from contextlib import closing
import hashlib,json,os,secrets,sqlite3,time,threading
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from urllib.parse import urlparse
DB=os.environ.get("DEX_DB","/opt/dex/data/access.sqlite3")
def db():
 os.makedirs(os.path.dirname(DB),exist_ok=True); c=sqlite3.connect(DB,timeout=15); c.row_factory=sqlite3.Row; c.execute("PRAGMA journal_mode=WAL"); return c
def init():
 with closing(db()) as c:c.executescript("""
 CREATE TABLE IF NOT EXISTS settings(k TEXT PRIMARY KEY,v TEXT NOT NULL);
 INSERT OR IGNORE INTO settings VALUES('require_registration_key','0'),('require_relay_key','0');
 CREATE TABLE IF NOT EXISTS computers(id TEXT PRIMARY KEY,name TEXT,first_seen INTEGER,last_seen INTEGER,revoked INTEGER DEFAULT 0);
 CREATE TABLE IF NOT EXISTS keys(id INTEGER PRIMARY KEY,hash TEXT UNIQUE,hint TEXT,kind TEXT,created INTEGER,uses INTEGER DEFAULT 0,max_uses INTEGER DEFAULT 1,revoked INTEGER DEFAULT 0,comment TEXT);
 CREATE TABLE IF NOT EXISTS grants(computer_id TEXT PRIMARY KEY,registration INTEGER DEFAULT 0,relay INTEGER DEFAULT 0,source TEXT,updated INTEGER);
 CREATE TABLE IF NOT EXISTS key_grants(key_id INTEGER NOT NULL,computer_id TEXT NOT NULL,registration INTEGER NOT NULL,relay INTEGER NOT NULL,PRIMARY KEY(key_id,computer_id));
 CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY,at INTEGER,kind TEXT,computer_id TEXT,detail TEXT);
 CREATE TABLE IF NOT EXISTS relay_tickets(
  session_id TEXT PRIMARY KEY,initiator TEXT NOT NULL,target TEXT NOT NULL,
  initiator_hash TEXT NOT NULL,target_hash TEXT NOT NULL,expires INTEGER NOT NULL,
  initiator_used INTEGER NOT NULL DEFAULT 0,target_used INTEGER NOT NULL DEFAULT 0
 );
 CREATE INDEX IF NOT EXISTS relay_tickets_expiry ON relay_tickets(expires);""")
 with closing(db()) as c, c:
  columns = {row["name"] for row in c.execute("PRAGMA table_info(relay_tickets)")}
  if "initiator_pk" not in columns:
   c.execute("BEGIN IMMEDIATE")
   c.execute("ALTER TABLE relay_tickets ADD COLUMN initiator_pk TEXT")
   c.execute("ALTER TABLE relay_tickets ADD COLUMN target_pk TEXT")

def val(c,k):return c.execute("SELECT v FROM settings WHERE k=?",(k,)).fetchone()[0]
def log(c,k,cid="",detail=""):c.execute("INSERT INTO events(at,kind,computer_id,detail) VALUES(?,?,?,?)",(int(time.time()),k,cid,detail))
# Only hbbs and hbbr use the loopback ticket API.
RELAY_TICKET_TTL=60
MAX_RELAY_TICKETS=4096

def relay_allowed(c,cid):
 comp=c.execute("SELECT revoked FROM computers WHERE id=?",(cid,)).fetchone()
 g=c.execute("SELECT relay,source FROM grants WHERE computer_id=?",(cid,)).fetchone()
 required=val(c,"require_relay_key")=="1"
 return bool((comp and not comp["revoked"]) and (not required or (comp and g and g["relay"] and g["source"]!="open")))

def ticket_id(value):
 if not isinstance(value,str) or not value or len(value)>128 or not value.isascii() or any(ord(ch)<33 or ord(ch)>126 for ch in value):
  raise ValueError("invalid ticket identifier")
 return value

def ticket_hash(token):
 return hashlib.sha256(token.encode("ascii")).hexdigest()

def issue_relay_ticket(c,session_id,initiator,target,now=None):
 session_id,initiator,target=map(ticket_id,(session_id,initiator,target))
 now=int(time.time()) if now is None else now
 if initiator==target or not relay_allowed(c,initiator):return 403,{"error":"relay denied"}
 peer=c.execute("SELECT revoked FROM computers WHERE id=?",(target,)).fetchone()
 if not peer or peer["revoked"]:return 403,{"error":"target unavailable"}
 c.execute("DELETE FROM relay_tickets WHERE expires<=?",(now,))
 if c.execute("SELECT 1 FROM relay_tickets WHERE session_id=?",(session_id,)).fetchone():
  return 409,{"error":"session already issued"}
 if c.execute("SELECT COUNT(*) FROM relay_tickets").fetchone()[0]>=MAX_RELAY_TICKETS:
  return 503,{"error":"ticket capacity reached"}
 first,second=secrets.token_urlsafe(32),secrets.token_urlsafe(32)
 expires=now+RELAY_TICKET_TTL
 c.execute("INSERT INTO relay_tickets(session_id,initiator,target,initiator_hash,target_hash,expires) VALUES(?,?,?,?,?,?)",(session_id,initiator,target,ticket_hash(first),ticket_hash(second),expires))
 return 200,{"session_id":session_id,"initiator_ticket":first,"target_ticket":second,"expires":expires}

def consume_relay_ticket(c,session_id,role,token,now=None):
 session_id=ticket_id(session_id)
 if role not in ("initiator","target"):raise ValueError("invalid ticket role")
 if not isinstance(token,str) or len(token)!=43 or not token.isascii():return 403,{"allowed":False}
 now=int(time.time()) if now is None else now
 row=c.execute("SELECT * FROM relay_tickets WHERE session_id=?",(session_id,)).fetchone()
 if not row or row["expires"]<=now or row[role+"_used"]:return 403,{"allowed":False}
 if not secrets.compare_digest(row[role+"_hash"],ticket_hash(token)):return 403,{"allowed":False}
 if not relay_allowed(c,row["initiator"]):return 403,{"allowed":False}
 target=c.execute("SELECT revoked FROM computers WHERE id=?",(row["target"],)).fetchone()
 if not target or target["revoked"]:return 403,{"allowed":False}
 # role is strictly selected above; the enclosing BEGIN IMMEDIATE serializes both legs.
 c.execute("UPDATE relay_tickets SET "+role+"_used=1 WHERE session_id=?",(session_id,))
 return 200,{"allowed":True}

PAGE="""<!doctype html><meta charset=utf-8><meta name=viewport content='width=device-width'><title>DEX Server</title><style>
:root{color-scheme:light dark;--a:#43B4BD;--bg:#f3f6f7;--p:#fff;--fg:#17272a;--line:#dce5e6}@media(prefers-color-scheme:dark){:root{--bg:#151b1d;--p:#20292b;--fg:#e8f0f0;--line:#394648}}body{margin:0;background:var(--bg);color:var(--fg);font:14px system-ui}header,main{max-width:1050px;margin:auto;padding:18px}header{background:var(--p);border-bottom:1px solid var(--line)}.card{background:var(--p);border:1px solid var(--line);border-radius:12px;padding:18px;margin:14px 0}button{background:var(--a);border:0;border-radius:7px;padding:9px 13px;color:#102c30;font-weight:bold}input,select{padding:8px;background:var(--bg);color:var(--fg);border:1px solid var(--line);border-radius:6px}label{display:block;margin:13px 0}table{width:100%;border-collapse:collapse}td,th{text-align:left;padding:8px;border-bottom:1px solid var(--line)}.muted{opacity:.7}.row{display:flex;gap:8px;flex-wrap:wrap}.scroll{overflow:auto}#msg{white-space:pre-wrap;color:var(--a)}</style>
<header><b style='background:#43B4BD;padding:9px;border-radius:8px;color:#102c30'>DEX</b> <b>DEX Server — администрирование</b><span style=float:right>SSH only</span></header><main><div id=msg></div>
<div class=card><h3>Политика доступа</h3><p class=muted>Обе защиты выключены по умолчанию. До интеграции enforcement с hbbs/hbbr переключатели сохраняют политику, но не блокируют штатный протокол.</p><label><input id=reg type=checkbox> Регистрация только с ключом</label><label><input id=relay type=checkbox> Relay только с ключом</label><button onclick=savePolicy()>Сохранить</button></div>
<div class=card><h3>Компьютеры</h3><input id=q placeholder='Поиск' oninput=render()><button onclick=load()>Обновить</button><p><button onclick=bulk()>Выдать Full выбранным</button> <button onclick=all(1)>Выбрать все</button> <button onclick=all(0)>Снять выбор</button></p><div class=scroll><table><thead><tr><th></th><th>ID</th><th>Имя</th><th>Последняя активность</th><th>Reg</th><th>Relay</th></tr></thead><tbody id=rows></tbody></table></div></div>
<div class=card><h3>Ключи</h3><div class=row><select id=kind><option value=full>Full</option><option value=registration>Registration</option><option value=relay>Relay</option></select><input id=count type=number min=1 max=500 value=1><input id=comment placeholder=Комментарий><button onclick=createKeys()>Создать ключи</button></div><pre id=created></pre><div class=scroll><table><tbody id=keys></tbody></table></div></div><div class=card><h3>Журнал</h3><div class=scroll><table><tbody id=events></tbody></table></div></div></main>
<script>
var pcs=[];async function api(p,d){var r=await fetch(p,d?{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(d)}:{});var x=await r.json();if(!r.ok)throw Error(x.error||r.status);return x}
function say(s){document.getElementById('msg').textContent=s}
async function load(){try{var x=await api('/admin/data');pcs=x.computers;reg.checked=x.policy.require_registration_key;relay.checked=x.policy.require_relay_key;render();keys.innerHTML=x.keys.map(function(k){return '<tr><td>'+k.hint+'</td><td>'+k.kind+'</td><td>'+k.uses+'/'+k.max_uses+'</td><td>'+(k.revoked?'Отозван':'Активен')+'</td><td><button onclick=revokeKey('+k.id+')>Отозвать</button></td></tr>'}).join('');events.innerHTML=x.events.map(function(e){return '<tr><td>'+new Date(e.at*1000).toLocaleString()+'</td><td>'+e.kind+'</td><td>'+e.computer_id+'</td><td>'+e.detail+'</td></tr>'}).join('')}catch(e){say(e.message)}}
function render(){var q=document.getElementById('q').value.toLowerCase();rows.innerHTML=pcs.filter(function(c){return (c.id+c.name).toLowerCase().includes(q)}).map(function(c){return '<tr><td><input class=pick type=checkbox value=\"'+c.id+'\"></td><td>'+c.id+'</td><td>'+c.name+'</td><td>'+new Date(c.last_seen*1000).toLocaleString()+'</td><td>'+c.registration+'</td><td>'+c.relay+'</td><td><button onclick="revokeComputer(\''+encodeURIComponent(c.id)+'\')">Отозвать</button></td></tr>'}).join('')}
function all(v){document.querySelectorAll('.pick').forEach(function(x){x.checked=!!v})}
async function savePolicy(){try{await api('/admin/policy',{require_registration_key:reg.checked,require_relay_key:relay.checked});say('Политика сохранена. Enforcement hbbs/hbbr пока не реализован.');load()}catch(e){say(e.message)}}
async function createKeys(){try{var x=await api('/admin/keys',{kind:kind.value,count:+count.value,comment:comment.value});created.textContent=x.keys.join('\\n');load()}catch(e){say(e.message)}}
async function revokeKey(id){if(confirm('Отозвать ключ?')){await api('/admin/revoke-key',{id:id});load()}}
async function revokeComputer(id){if(confirm('Отозвать компьютер и снять его разрешения?')){await api('/admin/revoke-computer',{id:decodeURIComponent(id)});load()}}
async function bulk(){var ids=Array.from(document.querySelectorAll('.pick:checked')).map(function(x){return x.value});if(!ids.length)return say('Выберите компьютеры');if(confirm('Выдать Full-разрешение для '+ids.length+' ПК?')){var x=await api('/admin/bulk-grant',{ids:ids});say('Выдано: '+x.issued+'; пропущено: '+x.skipped);load()}}
load();
</script>"""
def bind_relay(c, request):
    import base64
    keys = [request[role+"_pk"] for role in ("initiator", "target")]
    if any(not isinstance(key, str) or len(base64.b64decode(key, validate=True)) != 32 for key in keys):
        raise ValueError("invalid device key")
    if keys[0] == keys[1]:
        return 403, {"allowed": False}
    session = request["session_id"]
    status, result = issue_relay_ticket(c, session, request["initiator"], request["target"])
    if status != 200:
        return status, result
    c.execute("UPDATE relay_tickets SET initiator_pk=?,target_pk=? WHERE session_id=?", (*keys,session))
    return 200, {"expires": result["expires"]}


def relay_leg(c, request, consume=False):
    role = request["role"]
    if role not in ("initiator", "target"):
        raise ValueError("invalid role")
    session = ticket_id(request["session_id"])
    row = c.execute("SELECT * FROM relay_tickets WHERE session_id=?", (session,)).fetchone()
    denied = 403, {"allowed": False}
    if not row or row["expires"] <= time.time() or row[role+"_used"]:
        return denied
    if row[role] != request["id"] or not row[role+"_pk"]:
        return denied
    if not relay_allowed(c, row["initiator"]):
        return denied
    if not c.execute("SELECT 1 FROM computers WHERE id=? AND revoked=0", (row["target"],)).fetchone():
        return denied
    # The generation prevents a delayed proof from consuming a reissued session.
    generation = row["initiator_hash"]
    if not consume:
        return 200, {"pk": row[role+"_pk"], "generation": generation}
    if generation != request["generation"]:
        return denied
    c.execute("UPDATE relay_tickets SET "+role+"_used=1 WHERE session_id=?", (session,))
    return 200, {"allowed": True}


class H(BaseHTTPRequestHandler):
 kind="api"
 def log_message(self,*a):pass
 def out(self,s,o):
  b=json.dumps(o,ensure_ascii=False).encode();self.send_response(s);self.send_header("Content-Type","application/json; charset=utf-8");self.send_header("Cache-Control","no-store");self.send_header("Content-Length",str(len(b)));self.end_headers();self.wfile.write(b)
 def body(self):
  n=min(int(self.headers.get("Content-Length","0")),65536);return json.loads(self.rfile.read(n) or b"{}")
 def do_GET(self):
  p=urlparse(self.path).path
  if self.kind=="admin" and p=="/":
   b=PAGE.encode();self.send_response(200);self.send_header("Content-Type","text/html; charset=utf-8");self.send_header("Content-Length",str(len(b)));self.end_headers();self.wfile.write(b);return
  with closing(db()) as c, c:
   if self.kind=="admin" and p=="/admin/data":
    pcs=[dict(r) for r in c.execute("SELECT c.*,COALESCE(g.registration,0) registration,COALESCE(g.relay,0) relay FROM computers c LEFT JOIN grants g ON c.id=g.computer_id ORDER BY last_seen DESC")]
    ks=[dict(r) for r in c.execute("SELECT id,hint,kind,uses,max_uses,revoked FROM keys ORDER BY id DESC")]
    ev=[dict(r) for r in c.execute("SELECT at,kind,computer_id,detail FROM events ORDER BY id DESC LIMIT 200")]
    self.out(200,{"computers":pcs,"keys":ks,"events":ev,"policy":{"require_registration_key":val(c,"require_registration_key")=="1","require_relay_key":val(c,"require_relay_key")=="1"}});return
   if self.kind=="api" and p=="/v1/policy":self.out(200,{"require_registration_key":val(c,"require_registration_key")=="1","require_relay_key":val(c,"require_relay_key")=="1"});return
  self.out(404,{"error":"not found"})
 def do_POST(self):
  try:d=self.body()
  except Exception:self.out(400,{"error":"invalid json"});return
  p=urlparse(self.path).path
  try:
   with closing(db()) as c, c:
    c.execute("BEGIN IMMEDIATE")
    if self.kind=="admin":
     if p=="/admin/policy":
      for k in ("require_registration_key","require_relay_key"):c.execute("UPDATE settings SET v=? WHERE k=?",("1" if d.get(k) else "0",k))
      log(c,"policy_changed",detail=str(d));c.commit();self.out(200,{"ok":True});return
     if p=="/admin/keys":
      kind=d.get("kind","full");n=max(1,min(int(d.get("count",1)),500))
      if kind not in ("full","registration","relay"):raise ValueError("invalid kind")
      codes=[]
      for _ in range(n):
       code="DEX-"+kind[:3].upper()+"-"+secrets.token_hex(8).upper();c.execute("INSERT INTO keys(hash,hint,kind,created,max_uses,comment) VALUES(?,?,?,?,1,?)",(hashlib.sha256(code.encode()).hexdigest(),code[-4:],kind,int(time.time()),str(d.get("comment",""))[:200]));codes.append(code)
      log(c,"keys_created",detail=str(n));c.commit();self.out(200,{"keys":codes});return
     if p=="/admin/revoke-key":
      c.execute("UPDATE keys SET revoked=1 WHERE id=?",(int(d["id"]),));
      c.execute("""UPDATE grants SET registration=COALESCE((SELECT MAX(kg.registration) FROM key_grants kg JOIN keys k ON k.id=kg.key_id WHERE kg.computer_id=grants.computer_id AND k.revoked=0),0),relay=COALESCE((SELECT MAX(kg.relay) FROM key_grants kg JOIN keys k ON k.id=kg.key_id WHERE kg.computer_id=grants.computer_id AND k.revoked=0),0) WHERE source='key' AND computer_id IN (SELECT computer_id FROM key_grants WHERE key_id=?)""",(int(d["id"]),));log(c,"key_revoked",detail=str(d["id"]));c.commit();self.out(200,{"ok":True});return
     if p=="/admin/revoke-computer":
      cid=str(d["id"]).strip()[:128]
      c.execute("UPDATE computers SET revoked=1 WHERE id=?",(cid,))
      c.execute("UPDATE grants SET registration=0,relay=0,updated=? WHERE computer_id=?",(int(time.time()),cid))
      log(c,"computer_revoked",cid);c.commit();self.out(200,{"ok":True});return
     if p=="/admin/bulk-grant":
      ids=list(dict.fromkeys(str(x)[:128] for x in d.get("ids",[]) if x));ok=skip=0
      for cid in ids[:5000]:
       r=c.execute("SELECT revoked FROM computers WHERE id=?",(cid,)).fetchone()
       if not r or r["revoked"]:skip+=1;continue
       c.execute("INSERT INTO grants(computer_id,registration,relay,source,updated) VALUES(?,1,1,'bulk-admin',?) ON CONFLICT(computer_id) DO UPDATE SET registration=1,relay=1,source='bulk-admin',updated=excluded.updated",(cid,int(time.time())));ok+=1
      log(c,"bulk_grant",detail="issued=%d skipped=%d"%(ok,skip));c.commit();self.out(200,{"issued":ok,"skipped":skip});return
    else:
     if p=="/v1/relay-ticket/issue":
      status,result=bind_relay(c,d)
      c.commit();self.out(status,result);return
     if p in ("/v1/relay-ticket/inspect","/v1/relay-ticket/consume"):
      status,result=relay_leg(c,d,p.endswith("/consume"))
      c.commit();self.out(status,result);return
     if p=="/v1/register":
      cid=str(d.get("id","")).strip()[:128];name=str(d.get("name","")).strip()[:128]
      if not cid:raise ValueError("id required")
      old=c.execute("SELECT revoked FROM computers WHERE id=?",(cid,)).fetchone()
      if old and old["revoked"]:self.out(403,{"error":"revoked"});return
      code=d.get("key");k=None
      reg_required=val(c,"require_registration_key")=="1"
      key_kinds="('registration','full')" if reg_required else "('registration','relay','full')"
      if code:
       k=c.execute("SELECT * FROM keys WHERE hash=? AND revoked=0 AND uses<max_uses AND kind IN "+key_kinds,(hashlib.sha256(code.strip().upper().encode()).hexdigest(),)).fetchone()
      g=c.execute("SELECT registration,relay,source FROM grants WHERE computer_id=?",(cid,)).fetchone()
      if reg_required and not k and not (g and g["registration"] and g["source"]!="open"):log(c,"registration_denied",cid);c.commit();self.out(403,{"error":"key required"});return
      now=int(time.time());c.execute("INSERT INTO computers(id,name,first_seen,last_seen) VALUES(?,?,?,?) ON CONFLICT(id) DO UPDATE SET name=excluded.name,last_seen=excluded.last_seen",(cid,name,now,now))
      if k:
       relay_grant=1 if k["kind"] in ("full","relay") else 0
       c.execute("UPDATE keys SET uses=uses+1 WHERE id=?",(k["id"],))
       c.execute("INSERT INTO key_grants VALUES(?,?,?,?)",(k["id"],cid,int(k["kind"] in ("registration","full")),relay_grant))
       c.execute("INSERT INTO grants(computer_id,registration,relay,source,updated) VALUES(?,?,?,'key',?) ON CONFLICT(computer_id) DO UPDATE SET registration=MAX(CASE WHEN source='open' THEN 0 ELSE registration END,excluded.registration),relay=MAX(relay,excluded.relay),source=CASE WHEN source='bulk-admin' THEN source ELSE 'key' END,updated=excluded.updated",(cid,int(k["kind"] in ("registration","full")),relay_grant,now))
      elif not reg_required:
       c.execute("INSERT OR IGNORE INTO grants(computer_id,registration,relay,source,updated) VALUES(?,1,0,'open',?)",(cid,now))
      log(c,"registered",cid);c.commit();self.out(200,{"ok":True,"id":cid});return
     if p=="/v1/authorize":
      cid=str(d.get("id",""))[:128];action=d.get("action","registration")
      if action not in ("registration","relay"):raise ValueError("invalid action")
      comp=c.execute("SELECT revoked FROM computers WHERE id=?",(cid,)).fetchone();g=c.execute("SELECT registration,relay,source FROM grants WHERE computer_id=?",(cid,)).fetchone()
      required=val(c,"require_"+action+"_key")=="1"
      # Open policy permits legacy clients with no DEX identity. Revoked known
      # computers are still denied; once policy is enabled, a registered grant
      # is mandatory.
      allowed=(not comp or not comp["revoked"]) and (not required or bool(comp and g and g[action] and g["source"]!="open"))
      self.out(200 if allowed else 403,{"allowed":allowed,"action":action});return
  except (ValueError,KeyError,TypeError) as e:self.out(400,{"error":str(e)});return
  except Exception:self.out(500,{"error":"internal"});return
  self.out(404,{"error":"not found"})
def serve(host,port,kind):
 cls=type("DEX"+kind,(H,),{"kind":kind});ThreadingHTTPServer((host,port),cls).serve_forever()
if __name__=="__main__":
 init();threading.Thread(target=serve,args=("127.0.0.1",8080,"admin"),daemon=True).start();serve("127.0.0.1",21120,"api")
