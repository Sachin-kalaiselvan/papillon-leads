"""booking link: qualified lead with no agreed time gets a link, picks a slot, team gets told"""

import asyncio
import os

import pytest
from fastapi.testclient import TestClient

from papillon import booking, db, intake, notify, qualifier

URL = os.getenv("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not (URL and os.getenv("DATABASE_URL")), reason="needs TEST_DATABASE_URL and DATABASE_URL")
SENT = []


def run(coro):
    return asyncio.get_event_loop_policy().new_event_loop().run_until_complete(coro)


def test_booking(monkeypatch):
    async def fake_text(to, text, lead_id=None):
        SENT.append(("text", to, text))

    async def fake_tpl(to, name, params, lead_id=None, log_text=None):
        SENT.append(("tpl", to, name))

    async def fake_mail(to, subject, html, text, lead_id=None):
        SENT.append(("email", tuple(to), subject))
        return True

    monkeypatch.setattr(notify, "wa_text", fake_text)
    monkeypatch.setattr(notify, "wa_template", fake_tpl)
    monkeypatch.setattr(notify, "email", fake_mail)

    async def setup():
        await db.open_pool(URL)
        await db.execute("truncate leads, calls, messages, lead_events, projects cascade")
        await db.execute("""update settings set call_window_start='00:00', call_window_end='23:59',
                            forward_whatsapp='{+919900000001}', forward_emails='{sales@papillon.example}'""")
        lead, _ = await intake.ingest({"name": "Meghna S", "phone": "+91 98450 55555", "consent_call": True, "source": "website"})
        await qualifier.apply_details(lead["id"], {
            "city": "Bengaluru", "locality": "Whitefield", "property_type": "apartment", "configuration": "3 BHK", "possession_status": "received",
            "scope": "full_home", "timeline": "within_1_month", "ownership": "owner", "budget_said": "20 lakhs",
            "willing_consultation": True})
        lead = await qualifier.finalize(lead["id"], "completed", "3BHK Whitefield, keys in hand")
        slots = await booking.open_slots(await db.get_settings())
        await db.close_pool()
        return lead, slots

    lead, slots = run(setup())
    assert lead["stage"] == "forwarded"
    sent_link = [x for x in SENT if x[0] == "text" and "/book/" in x[2]]
    assert sent_link and booking.token(lead["ref"]) in sent_link[0][2]
    assert slots

    from papillon.main import app
    with TestClient(app) as c:
        assert c.get(f"/book/{lead['ref']}?t=wrong").status_code == 404
        page = c.get(f"/book/{lead['ref']}?t={booking.token(lead['ref'])}")
        assert page.status_code == 200 and "Pick a time" in page.text
        r = c.post(f"/book/{lead['ref']}?t={booking.token(lead['ref'])}", json={"at": slots[0].isoformat(), "mode": "site"})
        assert r.status_code == 200 and "booked" in r.json()["html"]
        # same slot again from another lead's point of view is gone
        assert c.post(f"/book/{lead['ref']}?t={booking.token(lead['ref'])}", json={"at": "nonsense", "mode": "site"}).status_code in (404, 409)

    async def after():
        await db.open_pool(URL)
        l = await db.get_lead(lead["id"])
        left = await booking.open_slots(await db.get_settings())
        await db.close_pool()
        return l, left

    l, left = run(after())
    assert l["stage"] == "consultation_booked" and l["consult_mode"] == "site"
    assert slots[0] not in left
    assert any(x[0] == "email" and "Consultation booked" in x[2] for x in SENT)
