"""self-serve consultation booking. qualified leads get a link, pick a slot, papillon's team gets pinged.
no calendly/cal.com, no extra logins. slots that are already taken don't show up"""

from __future__ import annotations

import hashlib
import hmac
import html
import json
from datetime import datetime, time, timedelta, timezone

from . import db, notify
from .config import IST, cfg

SLOT_TIMES = [time(11, 0), time(13, 0), time(15, 0), time(17, 0)]
DAYS_AHEAD = 10
MODES = {"site": "Visit at my home / site", "studio": "Come to the Papillon studio", "video": "Video call"}
OPEN_STAGES = ("none", "forwarded", "contacted", "consultation_booked")


def token(ref: str) -> str:
    return hmac.new(cfg.signing_secret.encode(), f"book:{ref}".encode(), hashlib.sha256).hexdigest()[:16]


def link(lead: dict) -> str:
    return f"{cfg.public_base_url}/book/{lead['ref']}?t={token(lead['ref'])}"


def ok_token(ref: str, t: str) -> bool:
    return hmac.compare_digest(token(ref), t or "")


async def open_slots(s: dict, exclude_lead=None) -> list[datetime]:
    now = datetime.now(IST)
    days = s.get("call_days") or [1, 2, 3, 4, 5, 6, 7]
    taken = await db.fetchall(
        "select consult_slot from leads where consult_slot > now() and stage = 'consultation_booked' and id is distinct from %s",
        [exclude_lead])
    busy = {r["consult_slot"].astimezone(IST).replace(minute=0, second=0, microsecond=0) for r in taken}
    out = []
    for d in range(DAYS_AHEAD + 1):
        day = (now + timedelta(days=d)).date()
        if day.isoweekday() not in days:
            continue
        for t in SLOT_TIMES:
            at = datetime.combine(day, t, tzinfo=IST)
            if at < now + timedelta(hours=3) or at in busy:
                continue
            out.append(at)
    return out


def _page(title: str, inner: str) -> str:
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>{html.escape(title)}</title>
<style>
*{{box-sizing:border-box}}body{{margin:0;background:#f6f1ea;color:#1f1a24;font:15px/1.5 -apple-system,Segoe UI,Roboto,Arial}}
.wrap{{max-width:560px;margin:auto;padding:28px 18px 60px;animation:up .5s ease both}}
@keyframes up{{from{{opacity:0;transform:translateY(14px)}}to{{opacity:1;transform:none}}}}
.k{{font:600 11px Arial;letter-spacing:.18em;color:#b08442}}h1{{font:400 30px/1.15 Georgia,serif;margin:8px 0 6px}}
p{{color:#4a4048;margin:0 0 18px}}h2{{font:600 13px Arial;letter-spacing:.08em;text-transform:uppercase;color:#7a6f66;margin:26px 0 10px}}
.days{{display:flex;gap:8px;overflow-x:auto;padding-bottom:6px}}
.day{{flex:0 0 auto;border:1px solid #e2d8cb;background:#fff;border-radius:14px;padding:10px 14px;text-align:center;cursor:pointer;transition:.2s}}
.day b{{display:block;font:400 22px Georgia,serif}}.day small{{color:#7a6f66}}
.day.on,.slot.on,.mode.on{{background:#1f1a24;color:#f6f1ea;border-color:#1f1a24}}.day.on small{{color:#d9cfc2}}
.slots{{display:grid;grid-template-columns:repeat(2,1fr);gap:8px}}
.slot,.mode{{border:1px solid #e2d8cb;background:#fff;border-radius:12px;padding:12px;cursor:pointer;transition:.2s;text-align:center}}
.slot:hover,.mode:hover,.day:hover{{transform:translateY(-2px);box-shadow:0 6px 18px rgba(31,26,36,.08)}}
.modes{{display:grid;gap:8px}}.mode{{text-align:left}}
button.go{{margin-top:26px;width:100%;border:0;border-radius:999px;background:#b08442;color:#fff;font:600 16px Arial;padding:15px;cursor:pointer;transition:.2s}}
button.go:disabled{{opacity:.4;cursor:default}}.done{{text-align:center;padding-top:60px}}
.tick{{width:64px;height:64px;border-radius:50%;background:#1f1a24;color:#f6f1ea;display:grid;place-items:center;margin:0 auto 18px;font-size:30px;animation:pop .5s cubic-bezier(.2,1.6,.4,1) both}}
@keyframes pop{{from{{transform:scale(.3);opacity:0}}to{{transform:none;opacity:1}}}}
</style></head><body><div class="wrap">{inner}</div></body></html>"""


def booking_page(lead: dict, slots: list[datetime], t: str) -> str:
    first = html.escape((lead.get("name") or "").split(" ")[0] or "there")
    by_day: dict[str, list[datetime]] = {}
    for sl in slots:
        by_day.setdefault(sl.date().isoformat(), []).append(sl)
    days = "".join(
        f'<div class="day" data-d="{d}"><small>{v[0].strftime("%a")}</small><b>{v[0].day}</b><small>{v[0].strftime("%b")}</small></div>'
        for d, v in by_day.items())
    slot_js = {d: [[x.isoformat(), x.strftime("%I:%M %p").lstrip("0")] for x in v] for d, v in by_day.items()}
    modes = "".join(f'<div class="mode" data-m="{k}">{html.escape(v)}</div>' for k, v in MODES.items())
    inner = f"""<div class="k">{html.escape(cfg.brand_name.upper())}</div>
<h1>Pick a time, {first}</h1>
<p>Free design consultation with our designer. Takes about 45 minutes, no obligation.</p>
<h2>Day</h2><div class="days">{days or '<p>No open slots right now, we will message you on WhatsApp.</p>'}</div>
<h2>Time</h2><div class="slots" id="slots"><p style="grid-column:1/-1;color:#9a8f86">Pick a day first</p></div>
<h2>Where</h2><div class="modes">{modes}</div>
<button class="go" id="go" disabled>Confirm</button>
<script>
const S={json.dumps(slot_js)};let pick={{at:null,mode:null}};
const go=document.getElementById('go'),box=document.getElementById('slots');
const check=()=>go.disabled=!(pick.at&&pick.mode);
document.querySelectorAll('.day').forEach(el=>el.onclick=()=>{{
  document.querySelectorAll('.day').forEach(x=>x.classList.remove('on'));el.classList.add('on');pick.at=null;check();
  box.innerHTML=S[el.dataset.d].map(([iso,l])=>`<div class="slot" data-a="${{iso}}">${{l}}</div>`).join('');
  box.querySelectorAll('.slot').forEach(s=>s.onclick=()=>{{box.querySelectorAll('.slot').forEach(x=>x.classList.remove('on'));s.classList.add('on');pick.at=s.dataset.a;check();}});
}});
document.querySelectorAll('.mode').forEach(el=>el.onclick=()=>{{document.querySelectorAll('.mode').forEach(x=>x.classList.remove('on'));el.classList.add('on');pick.mode=el.dataset.m;check();}});
go.onclick=async()=>{{go.disabled=true;go.textContent='Booking...';
  const r=await fetch(location.pathname+'?t={t}',{{method:'POST',headers:{{'content-type':'application/json'}},body:JSON.stringify(pick)}});
  if(r.ok){{document.querySelector('.wrap').innerHTML=(await r.json()).html}}else{{go.textContent='That slot just got taken, pick another';setTimeout(()=>location.reload(),1500)}}}};
</script>"""
    return _page(f"Book your consultation · {cfg.brand_name}", inner)


def done_html(lead: dict) -> str:
    at = lead["consult_slot"].astimezone(IST).strftime("%A %d %B, %I:%M %p")
    where = MODES.get(lead.get("consult_mode") or "", "")
    return (f'<div class="done"><div class="tick">&#10003;</div><h1>You\'re booked</h1>'
            f'<p>{html.escape(at)}<br>{html.escape(where)}</p><p>Our designer will confirm on WhatsApp.</p></div>')


async def book(lead: dict, at_iso: str, mode: str, s: dict) -> dict | None:
    if mode not in MODES:
        return None
    try:
        at = datetime.fromisoformat(at_iso).astimezone(IST)
    except (TypeError, ValueError):
        return None
    if at not in await open_slots(s, exclude_lead=lead["id"]):
        return None
    now = datetime.now(timezone.utc)
    said = at.strftime("%a %d %b, %I:%M %p")
    lead = await db.update_lead(lead["id"], consult_slot=at, consult_mode=mode, consult_slot_said=said,
                                willing_consultation=True, stage="consultation_booked", stage_updated_at=now)
    await db.log_event(lead["id"], "consultation_booked", {"at": at.isoformat(), "mode": mode}, actor="lead")

    who = f"{lead['ref']} {lead.get('name') or ''}".strip()
    msg = f"Consultation booked: {who}, {said}, {MODES[mode]}. {cfg.dashboard_url}/leads/{lead['id']}"
    for num in s.get("forward_whatsapp") or []:
        await notify.wa_text(num, msg)
    await notify.email(s.get("forward_emails") or [], f"Consultation booked: {who}, {said}",
                       f"<p>{html.escape(msg)}</p>", msg, lead["id"])
    await notify.wa_text(lead["phone"], f"Done, you're booked for {said} ({MODES[mode].lower()}). "
                                        f"Our designer will message you before the visit.", lead["id"])
    return lead
