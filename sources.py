"""Public calendars, organizer pages and dedicated newsletter inbox."""
import hashlib
import imaplib
import json
import os
import re
import ssl
import unicodedata
import xml.etree.ElementTree as ET
from datetime import date, timedelta
from email import policy, message_from_bytes
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit, urlencode
from urllib.request import Request, urlopen

def clean(text):
    return " ".join(str(text or "").replace("\xad", "").split())

def fold(text):
    return "".join(c for c in unicodedata.normalize("NFKD", clean(text).lower()) if not unicodedata.combining(c))

def link(url, base=""):
    if not isinstance(url, str) or not url.strip():
        return ""
    try:
        u = urlsplit(urljoin(base, url))
        return u._replace(fragment="").geturl() if u.scheme in ("https", "http") and u.hostname and not u.username and not u.password else ""
    except ValueError:
        return ""

def fetch(url):
    with urlopen(Request(url, headers={"User-Agent": "PersonalEventScout/2"}), timeout=12) as r:
        raw = r.read(3_000_001)
        if len(raw) > 3_000_000:
            raise ValueError("Source exceeds 3 MB")
        return raw.decode(r.headers.get_content_charset() or "utf-8", "replace")

months = {word: n for n, names in enumerate([
    "januari january enero janvier jan ene", "februari february febrero fevrier feb",
    "maart march marzo mars mar", "april abril avril apr abr", "mei may mayo mai",
    "juni june junio juin jun", "juli july julio juillet jul", "augustus august agosto aout aug ago",
    "september septiembre septembre sep", "oktober october octubre octobre oct okt",
    "november noviembre novembre nov", "december diciembre decembre dec dic"], 1) for word in names.split()}
month = "(?:" + "|".join(sorted(months, key=len, reverse=True)) + ")"
day = r"(\d{1,2})"
sep = r"\s*(?:tot en met|tot|au|al|hasta|en|and|y|to|[-–—])\s*"
span = re.compile(r"\b(?:" + day + r"(?:\s+(?:de\s+)?(" + month + r")(?:\s+(?:de\s+)?(20\d{2}))?)?"
                  + r"(?:\s+\d{1,2}:\d{2}(?:\s*hrs?)?)?" + sep + ")?" + day
                  + r"\s+(?:de\s+)?(" + month + r")\s+(?:de\s+)?(20\d{2})\b")
def dates(text):
    text = re.sub(r"\b(?:vrijdag|zondag)\s+", "", fold(text))
    m = span.search(text)
    try:
        if m:
            a, b, c, d, e, f = m.groups()
            last = date(int(f), months[e], int(d))
            first = date(int(c or last.year - (months[b or e] > last.month)), months[b or e], int(a or d))
            return first.isoformat(), last.isoformat()
        short = re.findall(r"\b(" + month + r")\s+(\d{1,2}),?\s+(20\d{2})\b", text)
        if short:
            values = [date(int(y), months[m], int(d)).isoformat() for m,d,y in short[:2]]
            return values[0], values[-1]
        iso = re.search(r"\b20\d{2}-\d\d-\d\d", text)
        if iso:
            return (date.fromisoformat(iso[0]).isoformat(),) * 2
    except ValueError:
        pass
    return "", ""

class Page(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.parts, self.links, self.schema, self.paragraphs, self.images = [], [], [], [], []
        self.meta = {}
        self.anchor = self.capture = None
        self.hidden = self.title = ""
        self.script = []
        self.feed(html)
        self.close()
        self.text = clean(" ".join(self.parts))

    def handle_starttag(self, tag, attributes):
        a = dict(attributes)
        if tag in ("script", "style", "template"):
            self.hidden = tag
            self.script = [] if a.get("type") == "application/ld+json" else None
        elif tag == "meta":
            self.meta[a.get("property") or a.get("name")] = a.get("content") or ""
        elif tag == "a":
            self.anchor = [a.get("href"), []]
        elif tag in ("p", "h1"):
            self.capture = [tag, []]
        elif tag == "img":
            self.images.append(a.get("data-src") or a.get("src") or "")

    def handle_data(self, text):
        if self.hidden:
            if self.script is not None:
                self.script.append(text)
            return
        self.parts.append(text)
        for group in (self.anchor, self.capture):
            if group:
                group[1].append(text)

    def handle_endtag(self, tag):
        if tag == self.hidden:
            if self.script:
                try:
                    self.schema.append(json.loads("".join(self.script)))
                except ValueError:
                    pass
            self.hidden = ""
        elif self.anchor and tag == "a":
            self.links.append((self.anchor[0], clean(" ".join(self.anchor[1]))))
            self.anchor = None
        elif self.capture and self.capture[0] == tag:
            value = clean(" ".join(self.capture[1]))
            if tag == "h1" and not self.title:
                self.title = value
            elif tag == "p":
                self.paragraphs.append(value)
            self.capture = None

def nodes(data):
    if isinstance(data, list):
        for child in data:
            yield from nodes(child)
    elif isinstance(data, dict):
        yield data
        for key in ("@graph", "item", "itemListElement", "mainEntity"):
            yield from nodes(data.get(key))

def photo(value, base):
    if isinstance(value, list):
        return next((u for v in value if (u := photo(v, base))), "")
    if isinstance(value, dict):
        value = value.get("url") or value.get("contentUrl")
    url = link(value, base)
    return url if url.startswith("https:") and not re.search(r"logo|spacer|favicon|/icons/", url, re.I) else ""

patterns = {"techno": "techno|rave|psytrance|hardstyle", "live music": "concert|concierto|optreden|music",
            "festival": "festival|feesten|fiesta", "theme park": "walibi|pairi daiza|bellewaerde|pretpark",
            "halloween": "halloween|ibilaw|nocturne", "food & drink": "foodtruck|proeverij|tasting",
            "outdoors": "hike|hiking|wandeling|senderismo", "exhibition": "museum|tentoonstelling|exposicion",
            "fireworks": "fireworks|fuegos artificiales|vuurwerk", "sport": "sport|marathon|wielrennen"}
stock = re.compile("laatste tickets|zolang de voorraad|epuisement du stock|limited stock|hasta agotar existencias")
def item(s, title, url, start="", end="", **fields):
    description = clean(fields.get("summary", ""))[:420]
    text = fold(f"{title} {description}")
    tags = sorted(set(s.get("tags", [])) | {k for k,v in patterns.items() if re.search(v, text)})
    return dict(title=clean(title)[:220], url=link(url), start=start, end=end or start,
                source=s["name"], source_id=s["id"], place=s.get("place",""), region=s["region"],
                coords=s.get("coords"), kind=fields.get("kind","event"), summary=description, tags=tags,
                image=photo(fields.get("image"), url), deadline=fields.get("deadline",""),
                onsale=fields.get("onsale",""), limited=bool(fields.get("limited") or stock.search(text)))

def enrich(row, p):
    candidates = [p.meta.get("og:description"), p.meta.get("description"), *p.paragraphs]
    desc = next((clean(x) for x in candidates if len(clean(x)) > 30 and not re.search("cookie|javascript|privacy policy", x, re.I)), "")
    row["summary"] = row["summary"] or desc[:420]
    row["image"] = row["image"] or photo([p.meta.get("og:image"), p.meta.get("twitter:image"), *p.images], row["url"])
    return row

def collect(s):
    raw = fetch(s["url"])
    mode = s["kind"]
    if mode == "rss":
        root = ET.fromstring(raw)
        for entry in root.findall(".//item") + root.findall(".//{*}entry"):
            a = entry.find("{*}link")
            url = link(a.get("href") or a.text if a is not None else "")
            title = entry.findtext("{*}title") or ""
            desc = Page(entry.findtext("{*}description") or entry.findtext("{*}summary") or "").text
            start, end = dates(title + " " + desc)
            if title and url:
                yield item(s, title, url, start, end, kind="event" if start else "lead", summary=desc)
        return
    p = Page(raw)
    if mode == "schema":
        for n in nodes(p.schema):
            types = n.get("@type", "")
            if not any(t.endswith("Event") for t in (types if isinstance(types,list) else [types])):
                continue
            if str(n.get("eventStatus","")).endswith(("EventCancelled","EventPostponed")):
                continue
            url = link(n.get("url"),s["url"])
            start, _ = dates(n.get("startDate",""))
            end, _ = dates(n.get("endDate",""))
            if not url or not start:
                continue
            row = item(s,n["name"],url,start,end,summary=Page(n.get("description") or "").text,image=n.get("image"))
            if not row["image"] or not row["summary"]:
                try:
                    enrich(row, Page(fetch(url)))
                except (OSError,ValueError):
                    pass
            yield row
        return
    if mode == "watch":
        body = p.text.partition(p.title)[2] if p.title else p.text
        start, end = dates(body[:3000])
        if start:
            yield enrich(item(s,s["name"],s["url"],start,end),p)
        elif (m := re.search(month + r"\s+20\d{2}", fold(body[:2000]))):
            yield enrich(item(s,s["name"]+" "+m[0][-4:],s["url"],kind="lead",summary="Organizer announcement · "+m[0]),p)
        return
    path_pattern = {"gent":r"^/nl/agenda/[^/]+/?$", "altea":r"^/es/events/[^/]+/?$",
                    "benidorm":r"^/es/agenda/[^/]+/?$", "gent-news":r"^/nl/nieuws/noteer-alvast-.*gentse-feesten"}.get(mode,s.get("path"))
    seen = set()
    for href,title in p.links:
        url = link(href,s["url"])
        u = urlsplit(url)
        if not title or not path_pattern or u.hostname != urlsplit(s["url"]).hostname or not re.search(path_pattern,u.path):
            continue
        if url in seen or fold(title).startswith(("ver detalle","meer evenementen","alle evenementen")):
            continue
        seen.add(url)
        if len(seen) > 40:
            break
        pos = p.text.find(title)
        start = end = ""
        if mode == "gent":
            window = p.text[pos+len(title):][:180].split("Voeg toe aan Mijn Trip")[0]
            start,end = dates(window)
        elif mode == "altea":
            start,end = dates(p.text[max(0,pos-62):pos].split("Ver detalle")[-1])
        if mode in ("gent","altea") and (not start or end < date.today().isoformat()):
            continue
        try:
            detail = Page(fetch(url))
        except (OSError,ValueError):
            if start:
                yield item(s,title,url,start,end)
            continue
        if not start:
            text = detail.text.partition(detail.title)[2] if detail.title else detail.text
            if mode == "gent-news":
                text = text.partition("gaat door van")[2] or text.partition("vindt plaats van")[2]
            start,end = dates(text[:1600])
        if start:
            yield enrich(item(s,"Gentse Feesten" if mode=="gent-news" else detail.title or title,url,start,end),detail)

def newsletters():
    with imaplib.IMAP4_SSL(os.environ["RADAR_IMAP_HOST"],timeout=20,ssl_context=ssl.create_default_context()) as client:
        client.login(os.environ["RADAR_IMAP_USER"],os.environ["RADAR_IMAP_PASSWORD"])
        if client.select(os.getenv("RADAR_IMAP_FOLDER","INBOX"),readonly=True)[0] != "OK":
            raise ValueError("Cannot read inbox")
        since = (date.today()-timedelta(days=7)).strftime("%d-%b-%Y")
        status, result = client.uid("SEARCH",None,"SINCE",since)
        if status != "OK":
            raise ValueError("IMAP search failed")
        for uid in result[0].split()[-60:]:
            status,parts = client.uid("FETCH",uid,"(BODY.PEEK[]<0.1000000>)")
            if status != "OK":
                continue
            for part in parts:
                if not isinstance(part,tuple):
                    continue
                msg = message_from_bytes(part[1],policy=policy.default)
                subject = re.sub(r"^(?:(?:fw|fwd|tr):\s*)+","",str(msg["Subject"] or "Announcement"),flags=re.I)
                body = msg.get_body(preferencelist=("html","plain"))
                p = Page(str(body.get_content()) if body else "")
                hay = fold(subject+" "+str(msg["From"])+" "+p.text[:1500])
                cera = bool(re.search(r"\bcera\b",hay))
                source = dict(id="mail",name="Cera newsletter" if cera else "Newsletter",
                              region="belgium" if cera or "walibi" in hay else os.getenv("RADAR_MAIL_REGION","belgium"),
                              tags=["member deal"] if cera else [])
                links = list(dict.fromkeys(link(h) for h,_ in p.links))
                if cera:
                    direct = [url for url in links if urlsplit(url).hostname in ("voordelen.cera.coop","avantages.cera.coop")
                              and re.fullmatch(r"/[\w-]+/?",urlsplit(url).path)]
                    for url in direct[:6]:
                        url = urlsplit(url)._replace(query="").geturl()
                        try:
                            offer = Page(fetch(url))
                        except (OSError,ValueError):
                            continue
                        if not offer.title:
                            continue
                        match = re.search(r"(?:aanbod geldig|offre valable|geldig van|geldig tot)[^.]{0,160}",fold(offer.text))
                        deadline = dates(match[0])[1] if match else ""
                        yield enrich(item(source,offer.title,url,kind="deal",deadline=deadline,
                                          limited=bool(stock.search(fold(offer.text)))),offer)
                row = item(source,subject,"",kind="deal" if cera else "lead",
                           summary="Open the original newsletter in your dedicated inbox.")
                row["identity"] = hashlib.sha256(str(msg["Message-ID"] or uid.decode()).encode()).hexdigest()
                yield row

def geohash(lat, lon):
    bounds = [[-180.,180.],[-90.,90.]]
    result = ""
    bits = 0
    for i in range(40):
        axis = i % 2
        lo,hi = bounds[axis]
        mid = (lo+hi)/2
        above = (lon,lat)[axis] >= mid
        bounds[axis][0 if above else 1] = mid
        bits = bits*2 + above
        if i%5 == 4:
            result += "0123456789bcdefghjkmnpqrstuvwxyz"[bits]
            bits = 0
    return result

def ticketmaster(trip):
    first = max(trip["start"],date.today().isoformat())
    params = dict(apikey=os.environ["RADAR_TICKETMASTER_KEY"],geoPoint=geohash(*trip["coords"]),
                  radius=trip["radius"],unit="km",size=100,sort="date,asc",
                  startDateTime=first+"T00:00:00Z",endDateTime=trip["end"]+"T23:59:59Z")
    for page in range(3):
        params["page"] = page
        data = json.loads(fetch("https://app.ticketmaster.com/discovery/v2/events.json?"+urlencode(params)))
        for n in data.get("_embedded",{}).get("events",[]):
            times = n.get("dates",{})
            start = times.get("start",{}).get("localDate","")
            if not start or times.get("status",{}).get("code") in ("cancelled","postponed"):
                continue
            v = next(iter(n.get("_embedded",{}).get("venues",[])),{})
            loc = v.get("location",{})
            coords = [float(loc["latitude"]),float(loc["longitude"])] if loc.get("latitude") and loc.get("longitude") else None
            s = dict(id="ticketmaster",name="Ticketmaster",region=trip["region"],place=v.get("name",""),coords=coords)
            sales=n.get("sales",{})
            public=sales.get("public",{})
            onsales=[v.get("startDateTime","")[:10] for v in [public,*sales.get("presales",[])]]
            yield item(s,n["name"],n["url"],start,times.get("end",{}).get("localDate",""),
                       onsale=min((d for d in onsales if d>=date.today().isoformat()),default=""),
                       deadline=public.get("endDateTime","")[:10],summary=n.get("info") or "",
                       image=[pic.get("url") for pic in n.get("images",[])])
        if page+1 >= data.get("page",{}).get("totalPages",0):
            break
