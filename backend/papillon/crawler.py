"""Finds prospects for Papillon. Three feeds, all from public sources that allow it:

  projects - residential projects under construction around Bengaluru (OpenStreetMap)
  posts    - people publicly asking for an interior designer (Reddit RSS feeds)
  partners - businesses that can refer homeowners: builders, estate agents, property managers,
              apartment associations (OpenStreetMap, plus Google Places if a key is set),
              searched in rings outward from central Bengaluru

Results go to the `prospects` table and the dashboard's Prospects page - never straight into
messages. Individuals' phone numbers are not collected.
"""

from __future__ import annotations

import asyncio
import html
import math
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone

import httpx
from loguru import logger

from . import db
from .config import cfg

CENTER = (12.9716, 77.5946)          # central Bengaluru
RING_STEP_KM = 5
MAX_RING_KM = 60
UA = "PapillonLeads/1.0 (+https://leads.papilloninteriors.in)"
# if the main server is busy the next one answers. private.coffee is free and allows commercial use
OVERPASS = ["https://overpass-api.de/api/interpreter", "https://overpass.private.coffee/api/interpreter",
            "https://overpass.kumi.systems/api/interpreter"]

# shared

async def get_state(key: str) -> dict:
    row = await db.fetchone("select value from crawl_state where key = %s", [key])
    return row["value"] if row else {}


async def set_state(key: str, value: dict) -> None:
    await db.execute(
        """insert into crawl_state (key, value, updated_at) values (%s, %s, now())
           on conflict (key) do update set value = excluded.value, updated_at = now()""", [key, value])


async def save(p: dict) -> bool:
    """Insert a prospect; returns True if it's new. Existing rows get fresh details but keep their status/notes."""
    row = await db.fetchone(
        """insert into prospects (kind, source, external_id, name, category, locality, city, lat, lon, phone,
                                  website, email, url, body, posted_at, score, ring_km, data)
           values (%(kind)s, %(source)s, %(external_id)s, %(name)s, %(category)s, %(locality)s, %(city)s, %(lat)s,
                   %(lon)s, %(phone)s, %(website)s, %(email)s, %(url)s, %(body)s, %(posted_at)s, %(score)s, %(ring_km)s, %(data)s)
           on conflict (source, external_id) do update set
             name = excluded.name, category = excluded.category, phone = coalesce(excluded.phone, prospects.phone),
             website = coalesce(excluded.website, prospects.website), score = excluded.score,
             data = prospects.data || excluded.data, updated_at = now()
           returning (xmax = 0) as inserted""",
        {k: p.get(k) for k in ("kind", "source", "external_id", "name", "category", "locality", "city", "lat", "lon",
                               "phone", "website", "email", "url", "body", "posted_at", "score", "ring_km")}
        | {"data": p.get("data") or {}},
    )
    return bool(row and row["inserted"])


def km_between(a: tuple[float, float], b: tuple[float, float]) -> float:
    la1, lo1, la2, lo2 = map(math.radians, (*a, *b))
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 6371 * 2 * math.asin(math.sqrt(h))


async def overpass(query: str) -> list[dict]:
    last = None
    for url in OVERPASS:
        try:
            async with httpx.AsyncClient(timeout=120, headers={"User-Agent": UA}) as http:
                r = await http.post(url, data={"data": query})
                r.raise_for_status()
                return r.json().get("elements", [])
        except Exception as e:  # noqa: BLE001
            last = e
    raise RuntimeError(f"Overpass unavailable: {last}")


def _tags_locality(t: dict) -> str | None:
    return t.get("addr:suburb") or t.get("addr:neighbourhood") or t.get("addr:district") or t.get("addr:street")


def _phone(t: dict) -> str | None:
    p = t.get("phone") or t.get("contact:phone") or t.get("contact:mobile") or t.get("mobile")
    return p.split(";")[0].strip() if p else None


# feed 1: projects being built

def project_query(radius_km: int = 45) -> str:
    lat, lon = CENTER
    r = radius_km * 1000
    y = datetime.now(timezone.utc).year
    recent = f"^({y - 1}|{y}|{y + 1})"
    # under construction, plus named apartment blocks finished last year or this year: those owners are doing interiors now
    return f"""[out:json][timeout:110];
(
  nwr["landuse"="construction"]["construction"~"residential|apartments|house"](around:{r},{lat},{lon});
  nwr["building"="construction"]["name"](around:{r},{lat},{lon});
  nwr["building"="construction"]["construction"~"apartments|residential"](around:{r},{lat},{lon});
  nwr["construction"="apartments"](around:{r},{lat},{lon});
  nwr["building"="apartments"]["name"]["start_date"~"{recent}"](around:{r},{lat},{lon});
  nwr["landuse"="residential"]["name"]["start_date"~"{recent}"](around:{r},{lat},{lon});
  nwr["building"="apartments"]["name"]["opening_date"](around:{r},{lat},{lon});
);
out center tags meta;"""


def _when(v: str | None):
    """'2026', '2026-03', '2026-03-15', 'mid 2026' -> a date, or None"""
    m = re.search(r"(20\d\d)(?:-(\d\d))?(?:-(\d\d))?", v or "")
    if not m:
        return None
    try:
        return datetime(int(m.group(1)), int(m.group(2) or 6), int(m.group(3) or 15), tzinfo=timezone.utc)
    except ValueError:
        return None


def handover_stage(t: dict, edited: str | None = None) -> tuple[str, str | None, int]:
    """(stage, date, score). handover soon and just handed over are the ones worth ads and partner calls"""
    now = datetime.now(timezone.utc)
    building = t.get("landuse") == "construction" or t.get("building") == "construction" or "construction" in t and t.get("building") != "apartments"
    done = _when(t.get("opening_date") or t.get("completion_date") or t.get("end_date"))
    started = _when(t.get("start_date"))
    if building:
        if done and done - now <= timedelta(days=270):
            return ("handover soon" if done >= now - timedelta(days=60) else "just handed over"), done.date().isoformat(), 90
        if done:
            return "under construction", done.date().isoformat(), 55
        # nobody has touched it on the map for over two years: the site has likely moved on
        e = _when(edited)
        if e and now - e > timedelta(days=730):
            return "under construction", None, 40
        return "under construction", None, 50
    if done and abs((done - now).days) <= 270:
        return ("handover soon" if done >= now else "just handed over"), done.date().isoformat(), 88
    if started and now - started <= timedelta(days=550):
        return "just handed over", started.date().isoformat(), 80
    return "finished", (started or done).date().isoformat() if (started or done) else None, 35


def parse_projects(elements: list[dict]) -> list[dict]:
    out = []
    for e in elements:
        t = e.get("tags", {})
        name = t.get("name") or t.get("name:en")
        if not name:
            continue
        lat = e.get("lat") or e.get("center", {}).get("lat")
        lon = e.get("lon") or e.get("center", {}).get("lon")
        stage, when, sc = handover_stage(t, e.get("timestamp"))
        if stage == "finished":
            continue
        out.append({
            "kind": "project", "source": "osm", "external_id": f"{e['type']}/{e['id']}", "name": name,
            "category": stage,
            "locality": _tags_locality(t), "city": t.get("addr:city") or "Bengaluru", "lat": lat, "lon": lon,
            "website": t.get("website") or t.get("contact:website"), "phone": _phone(t),
            "url": f"https://www.openstreetmap.org/{e['type']}/{e['id']}",
            "score": min(100, sc + (5 if t.get("building:levels") else 0)),
            "ring_km": int(km_between(CENTER, (lat, lon))) if lat and lon else None,
            "data": {**{k: v for k, v in t.items() if k in ("operator", "developer", "building:levels", "start_date", "opening_date")},
                     "stage": stage, "handover": when},
        })
    return out


async def crawl_projects() -> int:
    items = parse_projects(await overpass(project_query()))
    new = sum([await save(p) for p in items])
    await set_state("projects", {"last_run": datetime.now(timezone.utc).isoformat(), "found": len(items), "new": new})
    return new


# feed 2: people asking for an interior designer

SUBREDDIT_QUERIES = [
    ("bangalore", "interior designer"), ("bangalore", "interiors"), ("bangalore", "modular kitchen"),
    ("bangalore", "possession flat"), ("IndianHomeImprovement", "bangalore interior"),
    ("IndianHomeImprovement", "bengaluru interior"), ("indianrealestate", "bangalore interiors"),
    ("NRI", "bangalore flat interiors"), ("bangalore", "handover"), ("bangalore", "wardrobe"),
    ("IndianHomeImprovement", "possession bangalore"), ("indianrealestate", "possession bengaluru"),
    ("personalfinanceindia", "interiors bangalore"), ("NRI", "possession bengaluru"),
]
INTEREST = re.compile(r"interior|designer|modular kitchen|wardrobe|false ceiling|woodwork|carpenter|furnish", re.I)
INTENT = [(r"looking for|recommend|suggest|any (good|reliable)|need (an? )?(interior|designer)", 25),
          (r"possession|handover|hand over|got (the )?keys|new (flat|apartment|home|villa)|just bought", 25),
          (r"budget|quote|quotation|lakh|lakhs|\bL\b|cost", 15), (r"3 ?bhk|4 ?bhk|villa|duplex", 10),
          (r"full home|complete home|turnkey|entire (flat|house|home)", 15)]
CITY = re.compile(r"bangalore|bengaluru|blr|whitefield|sarjapur|hebbal|electronic city|devanahalli|koramangala|hsr", re.I)
ATOM = "{http://www.w3.org/2005/Atom}"


def score_post(text: str) -> int:
    return min(100, sum(pts for pat, pts in INTENT if re.search(pat, text, re.I)))


def parse_reddit_rss(xml_text: str, subreddit: str) -> list[dict]:
    out = []
    root = ET.fromstring(xml_text)
    for e in root.findall(f"{ATOM}entry"):
        title = (e.findtext(f"{ATOM}title") or "").strip()
        body = re.sub(r"<[^>]+>", " ", html.unescape(e.findtext(f"{ATOM}content") or ""))
        body = re.sub(r"\s+", " ", body).strip()
        text = f"{title} {body}"
        if not INTEREST.search(text):
            continue
        if subreddit.lower() != "bangalore" and not CITY.search(text):
            continue
        link = e.find(f"{ATOM}link")
        posted = e.findtext(f"{ATOM}published") or e.findtext(f"{ATOM}updated")
        posted_at = datetime.fromisoformat(posted.replace("Z", "+00:00")) if posted else None
        if posted_at and posted_at < datetime.now(timezone.utc) - timedelta(days=90):
            continue
        out.append({
            "kind": "post", "source": "reddit", "external_id": e.findtext(f"{ATOM}id") or (link.get("href") if link is not None else title),
            "name": title[:300], "category": f"r/{subreddit}", "city": "Bengaluru",
            "url": link.get("href") if link is not None else None, "body": body[:2000],
            "posted_at": posted_at, "score": score_post(text),
            "data": {"author": (e.findtext(f"{ATOM}author/{ATOM}name") or "").strip()},
        })
    return out


async def llm_check(p: dict) -> dict | None:
    """second opinion from the same model the WhatsApp assistant uses. skipped when there's no key"""
    if not cfg.llm_api_key:
        return None
    ask = ("Papillon Interiors does complete home interiors in Bengaluru, usually budgets of 15 lakh and up.\n\n"
           f"Post: {p['name']}\n{(p.get('body') or '')[:1500]}\n\n"
           "Is the writer a homeowner (or about to be) in or around Bengaluru who will need interior work in the next "
           'six months? Reply as JSON only: {"fit": true|false, "why": "one short line"}')
    try:
        async with httpx.AsyncClient(timeout=30) as http:
            r = await http.post(cfg.llm_api_url, headers={"Authorization": f"Bearer {cfg.llm_api_key}"},
                                json={"model": cfg.llm_model, "temperature": 0, "response_format": {"type": "json_object"},
                                      "messages": [{"role": "user", "content": ask}]})
            r.raise_for_status()
            import json
            return json.loads(r.json()["choices"][0]["message"]["content"])
    except Exception as e:  # noqa: BLE001
        logger.warning("llm check failed: {}", e)
        return None


async def crawl_posts() -> int:
    new = found = 0
    errors = []
    async with httpx.AsyncClient(timeout=30, headers={"User-Agent": UA}, follow_redirects=True) as http:
        for sub, q in SUBREDDIT_QUERIES:
            try:
                r = await http.get(f"https://www.reddit.com/r/{sub}/search.rss",
                                   params={"q": q, "restrict_sr": "1", "sort": "new", "t": "month"})
                r.raise_for_status()
                items = parse_reddit_rss(r.text, sub)
                found += len(items)
                for p in items:
                    if await db.fetchone("select 1 from prospects where source = 'reddit' and external_id = %s", [p["external_id"]]):
                        continue
                    v = await llm_check(p)
                    if v is not None:
                        if not v.get("fit"):
                            continue
                        p["score"] = min(100, p["score"] + 20)
                        p["data"] = {**(p.get("data") or {}), "why": str(v.get("why", ""))[:200]}
                    new += await save(p)
            except Exception as e:  # noqa: BLE001
                errors.append(f"r/{sub} '{q}': {str(e)[:120]}")
            await asyncio.sleep(4)   # be polite
    await set_state("posts", {"last_run": datetime.now(timezone.utc).isoformat(), "found": found, "new": new, "errors": errors})
    return new


# feed 3: referral partners, ring by ring

PARTNER_NAME = r"[Bb]uilders|[Dd]evelopers|[Rr]ealty|[Rr]eal [Ee]state|[Pp]roperties|[Cc]onstructions|[Ee]states|[Hh]omes|[Ii]nfra|[Pp]roperty [Mm]anagement|[Ff]acility|[Oo]wners.? [Aa]ssociation|[Aa]partment [Oo]wners|[Rr]esidents.? [Ww]elfare|RWA"


def partner_query(inner_km: int, outer_km: int) -> str:
    lat, lon = CENTER
    o, i = outer_km * 1000, inner_km * 1000
    return f"""[out:json][timeout:110];
(
  nwr["office"~"estate_agent|property_management|association|construction_company"](around:{o},{lat},{lon});
  nwr["shop"="estate_agent"](around:{o},{lat},{lon});
  nwr["office"="company"]["name"~"{PARTNER_NAME}"](around:{o},{lat},{lon});
  nwr["name"~"{PARTNER_NAME}"]["office"](around:{o},{lat},{lon});
)->.all;
(
  nwr.all(around:{i},{lat},{lon});
)->.inner;
(.all; - .inner;);
out center tags;"""


def partner_category(t: dict) -> str:
    name = (t.get("name") or "").lower()
    office = t.get("office") or t.get("shop") or ""
    if re.search(r"owners.? association|apartment owners|residents.? welfare|rwa", name) or office == "association":
        return "apartment association"
    if office == "property_management" or re.search(r"property management|facility", name):
        return "property manager"
    if re.search(r"builders|developers|constructions|infra", name) or office == "construction_company":
        return "builder / developer"
    if office == "estate_agent" or re.search(r"realty|real estate|properties|estates", name):
        return "estate agent"
    return "real estate business"


def parse_partners(elements: list[dict], ring_km: int) -> list[dict]:
    out = []
    for e in elements:
        t = e.get("tags", {})
        if not t.get("name"):
            continue
        lat = e.get("lat") or e.get("center", {}).get("lat")
        lon = e.get("lon") or e.get("center", {}).get("lon")
        phone, site = _phone(t), t.get("website") or t.get("contact:website")
        out.append({
            "kind": "partner", "source": "osm", "external_id": f"{e['type']}/{e['id']}", "name": t["name"],
            "category": partner_category(t), "locality": _tags_locality(t), "city": t.get("addr:city") or "Bengaluru",
            "lat": lat, "lon": lon, "phone": phone, "website": site, "email": t.get("email") or t.get("contact:email"),
            "url": f"https://www.openstreetmap.org/{e['type']}/{e['id']}",
            "score": 40 + (25 if phone else 0) + (15 if site else 0) + (20 if partner_category(t) in ("builder / developer", "property manager", "apartment association") else 0),
            "ring_km": ring_km,
        })
    return out


GOOGLE_QUERIES = ["builders and developers", "property management company", "real estate agent",
                  "apartment owners association", "NRI property management"]


async def google_places(ring_km: int) -> list[dict]:
    """Optional: Google Places Text Search (needs GOOGLE_MAPS_KEY). Searches near a point on the current ring."""
    key = cfg.google_maps_key
    if not key:
        return []
    out = []
    bearing = (ring_km * 37) % 360
    dlat = (ring_km / 111) * math.cos(math.radians(bearing))
    dlon = (ring_km / (111 * math.cos(math.radians(CENTER[0])))) * math.sin(math.radians(bearing))
    lat, lon = CENTER[0] + dlat, CENTER[1] + dlon
    async with httpx.AsyncClient(timeout=30) as http:
        for q in GOOGLE_QUERIES:
            r = await http.post(
                "https://places.googleapis.com/v1/places:searchText",
                headers={"X-Goog-Api-Key": key, "X-Goog-FieldMask":
                         "places.id,places.displayName,places.formattedAddress,places.location,places.nationalPhoneNumber,places.websiteUri,places.googleMapsUri,places.rating,places.userRatingCount"},
                json={"textQuery": q, "locationBias": {"circle": {"center": {"latitude": lat, "longitude": lon}, "radius": 5000.0}},
                      "maxResultCount": 20})
            if r.status_code >= 300:
                logger.warning("Places {}: {}", r.status_code, r.text[:200])
                continue
            for p in r.json().get("places", []):
                name = p.get("displayName", {}).get("text", "")
                out.append({
                    "kind": "partner", "source": "google", "external_id": p["id"], "name": name,
                    "category": partner_category({"name": name}) if partner_category({"name": name}) != "real estate business" else q,
                    "locality": (p.get("formattedAddress") or "").split(",")[-4:-3][0].strip() if p.get("formattedAddress", "").count(",") >= 3 else None,
                    "city": "Bengaluru", "lat": p.get("location", {}).get("latitude"), "lon": p.get("location", {}).get("longitude"),
                    "phone": p.get("nationalPhoneNumber"), "website": p.get("websiteUri"), "url": p.get("googleMapsUri"),
                    "score": 45 + (25 if p.get("nationalPhoneNumber") else 0) + min(20, (p.get("userRatingCount") or 0) // 5),
                    "ring_km": ring_km, "data": {"address": p.get("formattedAddress"), "rating": p.get("rating")},
                })
            await asyncio.sleep(1)
    return out


async def crawl_partners_next_ring() -> int:
    st = await get_state("partners")
    ring = int(st.get("next_ring_km", RING_STEP_KM))
    inner = max(0, ring - RING_STEP_KM)
    items = parse_partners(await overpass(partner_query(inner, ring)), ring) + await google_places(ring)
    new = sum([await save(p) for p in items])
    rings = st.get("rings", [])
    rings.append({"km": ring, "found": len(items), "new": new, "at": datetime.now(timezone.utc).isoformat()})
    nxt = ring + RING_STEP_KM
    cycle = int(st.get("cycle", 1))
    if nxt > MAX_RING_KM:          # finished the area: start a fresh pass to catch new businesses
        nxt, cycle = RING_STEP_KM, cycle + 1
    await set_state("partners", {"next_ring_km": nxt, "max_ring_km": MAX_RING_KM, "cycle": cycle, "rings": rings[-40:],
                                 "last_run": datetime.now(timezone.utc).isoformat()})
    return new


# google maps scraper csv (gosom/google-maps-scraper). far richer partner data than the map

ALIASES = {"name": ["title", "name"], "phone": ["phone", "phone_number"], "website": ["website", "web_site"],
           "address": ["complete_address", "address", "full_address"], "lat": ["latitude", "lat"], "lon": ["longitude", "lng", "lon"],
           "category": ["category", "categories", "main_category"], "email": ["emails", "email"],
           "id": ["cid", "data_id", "place_id", "link"], "rating": ["review_rating", "rating"], "reviews": ["review_count", "reviews_count"]}


def _locality(bits: list[str]) -> str | None:
    """the part just before the city in a google address"""
    i = next((i for i, b in enumerate(bits) if re.search(r"(?i)bengaluru|bangalore", b)), None)
    if i:
        return bits[i - 1]
    return bits[-3] if len(bits) >= 3 else None


def parse_maps_csv(text: str) -> list[dict]:
    import csv
    import io
    out = []
    for row in csv.DictReader(io.StringIO(text)):
        low = {k.lower().strip(): (v or "").strip() for k, v in row.items() if k}
        g = lambda key: next((low[a] for a in ALIASES[key] if low.get(a)), "")
        name = g("name")
        if not name:
            continue
        try:
            lat, lon = float(g("lat")), float(g("lon"))
        except ValueError:
            lat = lon = None
        cat = partner_category({"name": name})
        if cat == "real estate business" and g("category"):
            cat = g("category").split(",")[0][:60]
        try:
            reviews = int(float(g("reviews") or 0))
        except ValueError:
            reviews = 0
        addr = g("address")
        bits = [b.strip() for b in addr.split(",") if b.strip()]
        phone = g("phone") or None
        out.append({
            "kind": "partner", "source": "gmaps", "external_id": g("id") or f"{name}|{lat}|{lon}", "name": name, "category": cat,
            "locality": _locality(bits), "city": "Bengaluru", "lat": lat, "lon": lon, "phone": phone,
            "website": g("website") or None, "email": (g("email").split(",")[0].strip() or None), "url": low.get("link") or None,
            "score": 45 + (25 if phone else 0) + (10 if g("website") else 0) + min(20, reviews // 5),
            "ring_km": int(km_between(CENTER, (lat, lon))) if lat and lon else None,
            "data": {"address": addr, "rating": g("rating"), "reviews": reviews},
        })
    return out


async def import_maps_csv(text: str) -> dict:
    items = parse_maps_csv(text)
    new = sum([await save(p) for p in items])
    return {"rows": len(items), "new": new}


async def ad_areas() -> list[dict]:
    """projects at handover: the circles a click-to-whatsapp ad should target"""
    rows = await db.fetchall(
        """select name, locality, lat, lon, data->>'stage' as stage, data->>'handover' as handover, score from prospects
           where kind = 'project' and status <> 'not_relevant' and lat is not null
             and data->>'stage' in ('handover soon', 'just handed over')
           order by score desc, name limit 60""")
    return [dict(r) | {"radius_km": 2} for r in rows]


# schedule

SCHEDULE = {"projects": (crawl_projects, timedelta(hours=24)),
            "posts": (crawl_posts, timedelta(hours=3)),
            "partners": (crawl_partners_next_ring, timedelta(hours=2))}


async def run_feed(name: str) -> int:
    fn, _ = SCHEDULE[name]
    try:
        n = await fn()
        logger.info("crawler {}: {} new", name, n)
        return n
    except Exception as e:  # noqa: BLE001
        logger.warning("crawler {} failed: {}", name, e)
        st = await get_state(name)
        await set_state(name, {**st, "last_error": str(e)[:300], "last_run": datetime.now(timezone.utc).isoformat()})
        return 0


async def run_forever() -> None:
    await asyncio.sleep(20)
    while True:
        if cfg.crawler_enabled:
            for name, (_, every) in SCHEDULE.items():
                st = await get_state(name)
                last = st.get("last_run")
                if not last or datetime.fromisoformat(last) < datetime.now(timezone.utc) - every:
                    await run_feed(name)
        await asyncio.sleep(300)
