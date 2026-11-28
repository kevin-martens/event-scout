"""Event Scout web UI and scheduled collector. All persistent paths are checkout-relative."""
import argparse
import hashlib
import json
import math
import os
import re
import smtplib
import sqlite3
import ssl
import sys
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from email.message import EmailMessage
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from zoneinfo import ZoneInfo

from sources import collect, fold, item, link, newsletters, ticketmaster

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
HOME = os.getenv("RADAR_HOME_REGION","east-flanders")
TZ = ZoneInfo(os.getenv("RADAR_TIMEZONE","Europe/Brussels"))
def now():
    return datetime.now(TZ)
def today():
    return now().date().isoformat()

@contextmanager
def db():
    DATA.mkdir(exist_ok=True)
    c = sqlite3.connect(DATA / "radar.sqlite3",timeout=20)
    c.row_factory = sqlite3.Row
    try:
        c.executescript("""
        PRAGMA journal_mode=WAL;
        CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY, ident TEXT UNIQUE, payload TEXT NOT NULL,
          first_seen TEXT NOT NULL, last_seen TEXT NOT NULL, choice TEXT DEFAULT '', reason TEXT DEFAULT '');
        CREATE TABLE IF NOT EXISTS trips(id INTEGER PRIMARY KEY, payload TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS sources(name TEXT PRIMARY KEY, note TEXT, checked TEXT);
        CREATE TABLE IF NOT EXISTS sent(key TEXT PRIMARY KEY);
        """)
        with c:
            yield c
    finally:
        c.close()

def ingest(c, rows):
    kept=0
    for row in rows:
        if row["end"] and row["end"]<today() or row["kind"]=="deal" and row["deadline"] and row["deadline"]<today():
            continue
        norm = " ".join(re.findall(r"\w+",fold(row["title"])))
        identity = row.get("identity") or (f"{row['region']}:{norm}:{row['start']}" if row["start"] else row["url"] or norm)
        ident=hashlib.sha256(identity.encode()).hexdigest()
        c.execute("""INSERT INTO events(ident,payload,first_seen,last_seen) VALUES(?,?,?,?)
            ON CONFLICT(ident) DO UPDATE SET payload=excluded.payload,last_seen=excluded.last_seen""",
            (ident,json.dumps(row,ensure_ascii=False),today(),today()))
        kept+=1
    return kept

def trips(c):
    return [dict(json.loads(r["payload"]),id=r["id"]) for r in c.execute("SELECT * FROM trips ORDER BY id")]

def matches(e,t):
    if e["start"] and (e["start"]>t["end"] or e["end"]<t["start"]):
        return False
    if e.get("coords") and t.get("coords"):
        a,b=map(math.radians,e["coords"])
        x,y=map(math.radians,t["coords"])
        k=math.sin((x-a)/2)**2+math.cos(a)*math.cos(x)*math.sin((y-b)/2)**2
        return 12742*math.asin(math.sqrt(min(k,1)))<=t["radius"]
    return e["region"]==t["region"]

def features(e):
    words=set(re.findall(r"[^\W\d_]{4,}",fold(e["title"])))
    return words | {"tag:"+x for x in e["tags"]}

def events(c):
    likes,counts=Counter(),Counter()
    active=[]
    for r in c.execute("SELECT * FROM events"):
        e=dict(json.loads(r["payload"]),id=r["id"],choice=r["choice"],first_seen=r["first_seen"])
        if r["choice"] in ("save","pass") and not r["reason"]:
            for f in features(e):
                likes[f]+=1 if r["choice"]=="save" else -1
                counts[f]+=1
        cutoff=(now().date()-timedelta(days=14)).isoformat()
        if e["end"] and e["end"]<today() or e["kind"]=="deal" and e["deadline"] and e["deadline"]<today():
            continue
        if not e["end"] and r["first_seen"]<cutoff and not (e["deadline"]>=today() or r["choice"]=="save"):
            continue
        active.append(e)
    for e in active:
        e["score"]=sum(likes[f]/(counts[f]+2)*(2 if f.startswith("tag:") else .5) for f in features(e))/math.sqrt(max(1,len(e["tags"])))
    def priority(e):
        next_date=min((d for d in (e["onsale"],e["deadline"],e["start"]) if d>=today()),default="9999")
        return -e["score"],next_date,e["id"]
    ranked=sorted(active,key=priority)
    neutral=[e for e in ranked if abs(e["score"])<.3]
    if not neutral or len(neutral)==len(ranked):
        return ranked
    ranked=[e for e in ranked if abs(e["score"])>=.3]
    positives=sum(e["score"]>0 for e in ranked)
    for i,e in enumerate(neutral):
        ranked.insert(min(4+5*i,positives+i),e)
    return ranked

def scan(name, iterator):
    try:
        rows=list(iterator)
        with db() as c:
            kept=ingest(c,rows)
        note=f"{len(rows)} parsed · {kept} current or upcoming"
    except Exception as err:
        note=f"Collection failed ({type(err).__name__})"
    with db() as c:
        c.execute("INSERT OR REPLACE INTO sources VALUES(?,?,?)",(name,note,now().isoformat()))
    print(name,note,flush=True)

def refresh():
    config=ROOT/"config"/"sources.json"
    sources=json.loads((config if config.exists() else ROOT/"sources.json").read_text())
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(lambda s:scan(s["name"],collect(s)),sources))
    if os.getenv("RADAR_IMAP_HOST"):
        scan("Newsletter inbox",newsletters())
    if os.getenv("RADAR_TICKETMASTER_KEY"):
        with db() as c:
            selected=trips(c)
        selected.append(dict(name="Home",region=HOME,coords=[51.054,3.717],radius=50,start=today(),end=(now().date()+timedelta(days=365)).isoformat()))
        for t in selected:
            if t.get("coords") and t["end"]>=today():
                scan("Ticketmaster · "+t["name"],ticketmaster(t))

def send(subject,body):
    msg=EmailMessage()
    msg["From"]=os.environ["RADAR_SMTP_FROM"]
    msg["To"]=os.environ["RADAR_SMTP_TO"]
    msg["Subject"]=subject
    msg.set_content(body+"\n"+os.getenv("RADAR_BASE_URL",""))
    port=int(os.getenv("RADAR_SMTP_PORT","587"))
    host=os.environ["RADAR_SMTP_HOST"]
    context=ssl.create_default_context()
    smtp=smtplib.SMTP_SSL(host,port,timeout=20,context=context) if port==465 else smtplib.SMTP(host,port,timeout=20)
    with smtp:
        if port!=465:
            smtp.starttls(context=context)
        if os.getenv("RADAR_SMTP_USER"):
            smtp.login(os.environ["RADAR_SMTP_USER"],os.environ["RADAR_SMTP_PASSWORD"])
        smtp.send_message(msg)

def describe(e):
    dates=[e["start"] or "Visit date to confirm"]
    if e["end"] and e["end"]!=e["start"]:
        dates[0]+=" to "+e["end"]
    for key,label in (("onsale","On sale"),("deadline","Book by")):
        if e[key]:
            dates.append(label+" "+e[key])
    if e["limited"]:
        dates.append("Limited stock")
    return "\n".join(filter(None,[e["title"]," · ".join(dates),e["place"],e["summary"],e["url"]]))

def notify(preview=False):
    if not preview and not os.getenv("RADAR_SMTP_HOST"):
        return
    with db() as c:
        selected=trips(c)
        rows=[e for e in events(c) if e["choice"] not in ("pass","skip") and
              (e["region"] in ("belgium",HOME) or any(t["end"]>=today() and matches(e,t) for t in selected))]
        delivered={r[0] for r in c.execute("SELECT key FROM sent")}
        week=now().strftime("%G-W%V")
        def deliver(subject,body,keys):
            if preview:
                print(subject+"\n"+body)
            else:
                send(subject,body)
                c.executemany("INSERT OR IGNORE INTO sent VALUES(?)",[(key,) for key in keys])
                c.commit()
        soon=(now().date()+timedelta(days=3)).isoformat()
        urgent,keys=[],[]
        for e in rows:
            reasons=[f"{k}:{e[k]}" for k in ("onsale","deadline") if today()<=e[k]<=soon]
            if e["limited"] and e["first_seen"]>=(now().date()-timedelta(days=2)).isoformat():
                reasons.append("limited")
            fresh=[f"alert:{e['id']}:{r}" for r in reasons if f"alert:{e['id']}:{r}" not in delivered]
            if fresh and (e["choice"]=="save" or e["score"]>=.45 or e["kind"]=="deal" and e["limited"] and e["score"]>=0):
                urgent.append(describe(e))
                keys.extend(fresh)
        if urgent:
            deliver("Event Scout · booking alerts","\n\n".join(urgent),keys)
        if week in delivered and not preview:
            return
        groups={"Next seven days":[],"Coming weeks":[],"Further ahead":[],"Deals and announcements":[]}
        for e in rows:
            if f"digest:{e['id']}" in delivered and not preview:
                continue
            days=(date.fromisoformat(e["start"])-now().date()).days if e["start"] else None
            group="Deals and announcements" if e["kind"]!="event" or days is None else "Next seven days" if days<=7 else "Coming weeks" if days<=45 else "Further ahead"
            groups[group].append(e)
        picks={name:[] for name in groups}
        for i in range(15):
            for name,entries in groups.items():
                if i<len(entries) and sum(map(len,picks.values()))<15:
                    picks[name].append(entries[i])
        if any(picks.values()):
            body="\n\n".join(name.upper()+"\n\n"+"\n\n".join(map(describe,entries)) for name,entries in picks.items() if entries)
            deliver("Event Scout · weekly picks",body,[week]+[f"digest:{e['id']}" for group in picks.values() for e in group])

def datefield(body,key,required=False):
    value=body.get(key,"")
    return date.fromisoformat(value).isoformat() if value or required else ""

def action(c,path,b):
    if path=="/api/feedback":
        choice=b["choice"]
        reason=b.get("reason","")
        if choice not in ("save","pass","skip","reset") or reason not in ("","distance","date"):
            raise ValueError("Invalid choice")
        c.execute("UPDATE events SET choice=?,reason=? WHERE id=?",("" if choice=="reset" else choice,reason,int(b["id"])))
    elif path=="/api/trips":
        if b.get("remove"):
            c.execute("DELETE FROM trips WHERE id=?",(int(b["remove"]),))
            return
        start,end=datefield(b,"start",True),datefield(b,"end",True)
        if end<start or not b["name"].strip() or not b["region"].strip():
            raise ValueError("Check the trip name, region and dates")
        t=dict(name=b["name"].strip()[:100],region=b["region"].strip().lower(),start=start,end=end,coords=None,radius=None)
        if any(b.get(k) not in (None,"") for k in ("latitude","longitude","radius")):
            lat,lon,r=map(float,[b["latitude"],b["longitude"],b["radius"]])
            if not (-90<=lat<=90 and -180<=lon<=180 and 1<=r<=1000):
                raise ValueError("Invalid coordinates or radius")
            t.update(coords=[lat,lon],radius=r)
        if b.get("id"):
            c.execute("UPDATE trips SET payload=? WHERE id=?",(json.dumps(t),int(b["id"])))
        else:
            c.execute("INSERT INTO trips(payload) VALUES(?)",(json.dumps(t),))
    elif path=="/api/add":
        title=b["title"].strip()
        kind=b["kind"]
        start,end=datefield(b,"start"),datefield(b,"end")
        if not title or kind not in ("event","lead","deal") or kind=="event" and not start or end and (not start or end<start):
            raise ValueError("Check title, type and dates")
        if b.get("url") and not link(b["url"]):
            raise ValueError("Use an http or https URL")
        src=dict(id="manual",name="Added by you",region=b["region"].strip().lower(),place=b.get("place",""))
        e=item(src,title,b.get("url",""),start,end,kind=kind,deadline=datefield(b,"deadline"),onsale=datefield(b,"onsale"),summary=b.get("summary",""))
        if not ingest(c,[e]):
            raise ValueError("This find has expired")
    else:
        raise ValueError("Unknown action")

class Handler(BaseHTTPRequestHandler):
    def reply(self,data,status=200,mime="application/json"):
        if not isinstance(data,bytes):
            data=json.dumps(data,ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type",mime+"; charset=utf-8")
        self.send_header("Content-Length",str(len(data)))
        self.send_header("Cache-Control","no-store")
        self.send_header("X-Content-Type-Options","nosniff")
        self.send_header("Referrer-Policy","no-referrer")
        self.send_header("Content-Security-Policy","default-src 'self'; img-src 'self' https:; frame-ancestors 'none'; base-uri 'none'")
        self.end_headers()
        self.wfile.write(data)
    def do_GET(self):
        url=urlsplit(self.path)
        pages={"/":("index.html","text/html"),"/app.js":("app.js","text/javascript"),"/style.css":("style.css","text/css")}
        if url.path in pages:
            name,mime=pages[url.path]
            return self.reply((ROOT/"web"/name).read_bytes(),mime=mime)
        if url.path=="/health":
            return self.reply({"ok":True})
        if url.path!="/api/feed":
            return self.reply({"error":"Not found"},404)
        with db() as c:
            rows=events(c)
            ts=trips(c)
            regions=sorted({HOME,"belgium","costa-blanca"}|{e["region"] for e in rows})
            view=parse_qs(url.query).get("view",["home"])[0]
            if view=="saved":
                rows=sorted((e for e in rows if e["choice"]=="save"),key=lambda e:e["start"] or e["deadline"] or "9999")
            elif view=="reviewed":
                rows=[e for e in rows if e["choice"] in ("skip","pass")]
            else:
                rows=[e for e in rows if not e["choice"]]
                if view=="home":
                    rows=[e for e in rows if e["region"] in (HOME,"belgium")]
                if view.startswith("trip:"):
                    t=next((t for t in ts if str(t["id"])==view[5:]),None)
                    rows=[e for e in rows if t and matches(e,t)]
            self.reply(dict(events=rows,trips=ts,regions=regions,sources=[dict(r) for r in c.execute("SELECT * FROM sources ORDER BY name")]))
    def do_POST(self):
        try:
            size=int(self.headers.get("Content-Length",0))
            if self.headers.get_content_type()!="application/json" or not 0<size<=24000:
                raise ValueError("Expected a JSON object under 24 KB")
            body=json.loads(self.rfile.read(size))
            if not isinstance(body,dict):
                raise ValueError("Invalid request")
            with db() as c:
                action(c,self.path,body)
            self.reply({"ok":True})
        except (KeyError,ValueError,TypeError) as err:
            self.reply({"error":str(err)},400)

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("command",choices=["serve","refresh","worker","preview","notify"])
    args=parser.parse_args()
    if args.command=="serve":
        ThreadingHTTPServer(("0.0.0.0",8042),Handler).serve_forever()
    elif args.command=="refresh":
        refresh()
    elif args.command in ("notify","preview"):
        notify(args.command=="preview")
    else:
        while True:
            try:
                refresh()
                notify()
            except Exception as err:
                print("Job failed:",type(err).__name__,file=sys.stderr,flush=True)
            time.sleep(7200)

if __name__=="__main__":
    main()
