import asyncio
import os
from datetime import datetime, timezone

import pytest

from papillon import api, crawler, db

NOW = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S+00:00")
RSS = f"""<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom">
 <entry><id>t3_aaa</id><title>Got possession of our 3BHK in Whitefield - looking for interior designer recommendations</title>
  <content type="html">&lt;p&gt;Budget around 18 lakhs for full home interiors. Any good designers?&lt;/p&gt;</content>
  <link href="https://www.reddit.com/r/bangalore/comments/aaa/x/"/><published>{NOW}</published>
  <author><name>/u/someone</name></author></entry>
 <entry><id>t3_bbb</id><title>Best biryani in Indiranagar?</title><content type="html">food</content>
  <link href="https://www.reddit.com/r/bangalore/comments/bbb/y/"/><published>{NOW}</published></entry>
</feed>"""

OSM_PROJECTS = [
    {"type": "way", "id": 1, "center": {"lat": 12.98, "lon": 77.75}, "tags": {"landuse": "construction", "construction": "residential", "name": "Lakeview Grande", "addr:suburb": "Varthur"}},
    {"type": "way", "id": 2, "center": {"lat": 12.9, "lon": 77.6}, "tags": {"landuse": "construction", "construction": "residential"}},
]
OSM_PARTNERS = [
    {"type": "node", "id": 10, "lat": 12.95, "lon": 77.62, "tags": {"office": "estate_agent", "name": "Sunrise Realty", "phone": "+91 80 1234 5678"}},
    {"type": "node", "id": 11, "lat": 12.96, "lon": 77.63, "tags": {"office": "association", "name": "Cedar Heights Apartment Owners Association"}},
    {"type": "node", "id": 12, "lat": 12.97, "lon": 77.64, "tags": {"office": "company", "name": "Northstar Builders and Developers", "website": "https://example.com"}},
]


def test_parsers():
    posts = crawler.parse_reddit_rss(RSS, "bangalore")
    assert len(posts) == 1 and posts[0]["score"] >= 50 and "reddit.com" in posts[0]["url"]
    projects = crawler.parse_projects(OSM_PROJECTS)
    assert [p["name"] for p in projects] == ["Lakeview Grande"] and projects[0]["locality"] == "Varthur"
    partners = crawler.parse_partners(OSM_PARTNERS, 10)
    cats = {p["name"]: p["category"] for p in partners}
    assert cats["Sunrise Realty"] == "estate agent"
    assert cats["Cedar Heights Apartment Owners Association"] == "apartment association"
    assert cats["Northstar Builders and Developers"] == "builder / developer"
    q = crawler.partner_query(5, 10)
    assert "around:10000" in q and "around:5000" in q


URL = os.getenv("TEST_DATABASE_URL")


@pytest.mark.skipif(not URL, reason="TEST_DATABASE_URL not set")
def test_crawl_cycle(monkeypatch):
    async def fake_overpass(q):
        return OSM_PROJECTS if "construction" in q and "estate_agent" not in q else OSM_PARTNERS

    async def go():
        await db.open_pool(URL)
        await db.execute("truncate prospects, crawl_state, projects cascade")
        monkeypatch.setattr(crawler, "overpass", fake_overpass)
        assert await crawler.crawl_projects() == 1
        assert await crawler.crawl_partners_next_ring() == 3
        assert await crawler.crawl_partners_next_ring() == 0          # same places on the next ring → no duplicates
        st = await crawler.get_state("partners")
        assert st["next_ring_km"] == 15 and len(st["rings"]) == 2
        user = {"org": "agency", "email": "x"}
        res = await api.prospects(user)
        assert len(res["prospects"]) == 4 and "partners" in res["state"]
        proj = next(p for p in res["prospects"] if p["kind"] == "project")

        class Req:
            async def json(self):
                return {"possession_from": "2026-10-01", "possession_to": "2027-03-31"}
        await api.prospect_to_projects(proj["id"], Req(), user)
        assert (await db.fetchone("select count(*) n from projects"))["n"] == 1
        await db.close_pool()

    asyncio.get_event_loop_policy().new_event_loop().run_until_complete(go())


def test_handover_stages():
    y = datetime.now(timezone.utc).year
    soon = crawler.handover_stage({"landuse": "construction", "opening_date": f"{y}-{datetime.now(timezone.utc).month:02d}"})
    assert soon[0] in ("handover soon", "just handed over") and soon[2] >= 88
    assert crawler.handover_stage({"landuse": "construction"})[0] == "under construction"
    assert crawler.handover_stage({"building": "apartments", "start_date": str(y)})[0] == "just handed over"
    assert crawler.handover_stage({"building": "apartments", "start_date": "2009"})[0] == "finished"
    q = crawler.project_query()
    assert "start_date" in q and "out center tags meta" in q


def test_maps_csv():
    csv_text = ("title,phone,website,complete_address,latitude,longitude,category,review_count,cid\n"
                "Northstar Builders,+91 98450 11111,https://n.in,\"12, 4th Main, HSR Layout, Bengaluru, Karnataka 560102\",12.91,77.64,Builder,40,abc\n"
                ",,,,,,,,\n")
    rows = crawler.parse_maps_csv(csv_text)
    assert len(rows) == 1 and rows[0]["category"] == "builder / developer" and rows[0]["locality"] == "HSR Layout"
    assert rows[0]["score"] >= 80 and rows[0]["source"] == "gmaps"


@pytest.mark.skipif(not URL, reason="TEST_DATABASE_URL not set")
def test_handover_ads_and_referrals(monkeypatch):
    y = datetime.now(timezone.utc).year
    done = [{"type": "way", "id": 7, "center": {"lat": 12.93, "lon": 77.68}, "timestamp": NOW,
             "tags": {"building": "apartments", "name": "Banyan Greens", "start_date": str(y), "addr:suburb": "Bellandur"}}]

    async def fake_overpass(q):
        return done

    class Req:
        def __init__(self, b): self.b = b
        async def json(self): return self.b

    async def go():
        await db.open_pool(URL)
        await db.execute("truncate prospects, crawl_state, projects, leads cascade")
        monkeypatch.setattr(crawler, "overpass", fake_overpass)
        assert await crawler.crawl_projects() == 1
        areas = await crawler.ad_areas()
        assert areas and areas[0]["name"] == "Banyan Greens" and areas[0]["stage"] == "just handed over"
        r = await crawler.import_maps_csv("title,phone,latitude,longitude\nNorthstar Builders,+91 98450 11111,12.91,77.64\n")
        assert r == {"rows": 1, "new": 1}
        p = await db.fetchone("select id from prospects where source = 'gmaps'")
        out = await api.prospect_to_lead(str(p["id"]), Req({"name": "Asha", "phone": "9845022222"}), {"email": "t@x"})
        assert out["created"] and out["lead"]["source"] == "referral" and out["lead"]["form_answers"]["referred_by"] == "Northstar Builders"
        assert (await db.fetchone("select status from prospects where id = %s", [p["id"]]))["status"] == "partner"
        await db.close_pool()
    asyncio.run(go())
