# papillon-leads

lead pipeline for papillon interiors. ads + forms bring enquiries in → each one gets a whatsapp within minutes → an assistant chats with them and collects the requirement → it gets tagged hot / warm / cold → only qualified ones go to papillon's team (whatsapp + email) → team drags them through consultation, site visit, quote, won/lost on the dashboard → daily + weekly reports go out on their own.

```
papillon-leads/
├── database/schema.sql          PostgreSQL tables (runs on your VPS — no Supabase)
├── backend/                     runs on the VPS (Python)
│   ├── papillon/
│   │   ├── main.py              web endpoints (forms, Meta, Google, WhatsApp, admin)
│   │   ├── api.py, auth.py      dashboard API + logins
│   │   ├── users.py             add / remove dashboard logins
│   │   ├── intake.py            every enquiry enters here: clean, dedupe, queue the call
│   │   ├── crawler.py           Prospects: projects being built, people asking, referral partners
│   │   ├── followup.py          opens the WhatsApp chat, reminders, contact window
│   │   ├── whatsapp.py          the WhatsApp assistant (Groq free tier)
│   │   ├── qualifier.py         the script, what gets saved, what happens after a conversation
│   │   ├── scoring.py           Papillon's rules → Hot / Warm / Cold / not a fit
│   │   ├── forward.py           sends qualified leads to Papillon only
│   │   ├── booking.py           self-serve consultation booking link (/book/<ref>)
│   │   ├── reports.py           daily 8 pm + Monday 9 am reports
│   │   ├── sources.py, parsing.py, notify.py, db.py, config.py
│   ├── tests/                   rules + full end-to-end journey
│   ├── deploy/                  systemd service + nginx config
│   ├── requirements.txt, .env.example
├── dashboard/                   React app for you and Papillon (Vercel)
└── website/
    ├── EnquiryForm.tsx          form for Papillon's own site
    └── CostEstimator.tsx        4-tap price estimator, leads land with home/scope/budget filled
```

## brief → where it lives

| brief | handled in |
|---|---|
| 1-2 homeowners, new purchases / handovers first | ad audiences below + **rules → projects in handover** bumps those leads up |
| 3 full home + turnkey first, then kitchen / wardrobes / partial | score weights in `scoring.py`, each scope has its own min budget |
| 4 ₹15 L+ full home budget | `min_budget_full_home` = ₹15 L, "reasonably aligned" = within 85% (editable) |
| 5 location, config, area, possession, budget, timeline | the whatsapp assistant asks, saved field by field |
| 6 owner or authorised decision maker | asked politely in every chat, tenants + brokers get held back |
| 7 contact + pre-qualify every prospect | whatsapp within ~1 min (10:00-19:30 IST), reminder every 24h, marked unreachable after 4 unanswered |
| 8 hot / warm / cold | hot: starts within a month + possession in hand or ≤3 months + full budget. warm: starts within 3 months. cold: 3-6 months out, budget short or not ready to meet, kept and re-called after 30 days |
| 9 forward only verified, relevant leads | only hot + warm get forwarded (editable). papillon's logins can't see anything else |
| 10 exclusive to papillon | ads run under papillon's brand, leads in one db, forwarding only to papillon's numbers/emails, every forward logged with "exclusive_to" |
| 11 daily + weekly reports | emailed automatically + on the **reports** page |
| 12 consultations, site visits, quotes, conversions | pipeline board + stage function, weekly report breaks it down by campaign with cost per qualified lead |

"don't limit to karnataka" works like this: **the buyer can be anywhere** (dubai, US, pune, hyderabad), whatsapp's the same for overseas numbers. what gets checked is where the **property** is. defaults to bengaluru areas. if papillon takes outstation jobs, turn on **rules → accept projects outside these areas** (own min budget, default ₹25 L) or add cities to the service area list.

---

## setup

### 1. database (postgres on the VPS, free)
```bash
sudo apt update && sudo apt install -y postgresql
sudo -u postgres psql -c "create user papillon with password 'CHOOSE-A-PASSWORD';"
sudo -u postgres psql -c "create database papillon owner papillon;"
sudo -u postgres psql -d papillon -c "create extension if not exists pgcrypto;"
```
`DATABASE_URL=postgresql://papillon:CHOOSE-A-PASSWORD@localhost:5432/papillon`
tables get created in step 2 once the code is on the server.

### 2. backend on the VPS
```bash
cd /home/sachin && git clone https://github.com/Sachin-kalaiselvan/papillon-leads.git
cd /home/sachin/papillon-leads/backend
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
cp .env.example .env && nano .env            # fill in keys
psql "postgresql://papillon:CHOOSE-A-PASSWORD@localhost:5432/papillon" -f ../database/schema.sql
.venv/bin/python -m papillon.users add sachin@theingredientlist.co "Sachin" agency
.venv/bin/python -m papillon.users add <papillon email> "Papillon Sales" papillon
sudo cp deploy/papillon-leads.service /etc/systemd/system/
sudo systemctl enable --now papillon-leads
sudo cp deploy/nginx-leads.conf /etc/nginx/sites-available/leads
sudo ln -s /etc/nginx/sites-available/leads /etc/nginx/sites-enabled/
sudo certbot --nginx -d leadsapi.papilloninteriors.in && sudo systemctl reload nginx
curl https://leadsapi.papilloninteriors.in/health      # → {"ok":true}
```
godaddy (papilloninteriors.in → DNS): A record `leadsapi` → VPS IP. dashboard goes on `leads.papilloninteriors.in` (step 6).

### 3. the assistant's brain (free)
console.groq.com → API keys → make one → `.env` as `LLM_API_KEY`. free tier, no card.

### 4. whatsapp (meta cloud API)
use a number branded papillon interiors. make three templates (utility category), put their names in `.env`:

- `papillon_enquiry_intro` - *Hi {{1}}, this is Papillon Interiors about your home interiors enquiry. Could you reply here so we can understand your requirement? Reply STOP to opt out.*
- `papillon_enquiry_reminder` - *Hi {{1}}, following up from Papillon Interiors on your interiors enquiry. Reply here whenever it suits you and we'll take it from there.*
- `papillon_new_lead` (to the studio) - *New {{1}} lead {{2}}: {{3}}. {{4}} Open: {{5}}*

webhook: `https://leadsapi.papilloninteriors.in/webhooks/whatsapp`, verify token = `WA_VERIFY_TOKEN`, subscribe to `messages`.

### 5. lead sources
- **meta lead ads** - form type *Higher intent*. Questions: full name, phone, email, plus custom questions *Project / society name*, *Locality*, *BHK*, *Possession status*, *Interior budget* (multiple choice: under 10 L / 10-15 L / 15-25 L / 25-40 L / 40 L+), *What do you need?*. Custom disclaimer: *"Papillon Interiors may WhatsApp me (including an automated assistant) and call me about my enquiry."* Webhook: `…/webhooks/meta` (field `leadgen`), page token in `.env`.
- **google ads lead form** - webhook `…/webhooks/google`, key = `GOOGLE_LEAD_KEY`.
- **website** - `website/EnquiryForm.tsx` → in the Papillon site repo put it at `src/components/EnquiryForm.tsx`, render `<EnquiryForm />` on the contact/consultation section, add `VITE_LEADS_API=https://leadsapi.papilloninteriors.in` in that project's Vercel env vars, and add the site URL to `ALLOWED_ORIGINS`.
- **CSV** (builder handover lists, referrals) - `POST /admin/import` with the admin token. Rows need a `consent` column = yes, otherwise they're stored but never auto-called.

### 6. dashboard (vercel)
vercel → add new → project → papillon-leads → **root directory: `dashboard`** (hit "import single project" next to dashboard, the backend doesn't go on vercel) → env `VITE_API_URL=https://leadsapi.papilloninteriors.in` → deploy. without that var it runs in demo mode on sample data. then project → settings → domains → add `leads.papilloninteriors.in`, put the CNAME it shows into godaddy (name `leads`).

### 7. nightly db backup
```bash
mkdir -p /home/sachin/backups
(crontab -l; echo '30 2 * * * pg_dump "postgresql://papillon:CHOOSE-A-PASSWORD@localhost:5432/papillon" | gzip > /home/sachin/backups/papillon-$(date +\%a).sql.gz') | crontab -
```
keeps the last 7 days, one file per weekday.

---

## prospects crawler (runs by itself)
three feeds on the dashboard's **prospects** page (my login only), never auto-messaged:
- **projects being built** - residential construction sites around bengaluru from openstreetmap, daily. "Add to handover list" puts one into Rules → Projects in handover.
- **people asking** - public reddit posts asking for interior designers in bengaluru, every 3 hours. reply on the post.
- **referral partners** - builders, estate agents, property managers, apartment associations, searched in 5 km rings out to 60 km from central bengaluru (one ring every 2 hours, then a fresh pass). add `GOOGLE_MAPS_KEY` to also hit google maps (more phone numbers).

- **handover timing** - every project gets a stage: handover soon, just handed over, under construction. those first two are where owners are picking a designer, so they sort to the top and show up in **where to point the ads**: copy the map pins into a click-to-whatsapp ad (2 km around each).
- **posts get a second check** - if `LLM_API_KEY` is set, each new reddit post is read by the same model the whatsapp assistant uses and dropped if the writer isn't actually a bengaluru homeowner needing interiors soon.
- **google maps lists** - run [gosom/google-maps-scraper](https://github.com/gosom/google-maps-scraper) for "builders and developers bengaluru" etc and drop the csv on **import google maps list**. way more phone numbers than openstreetmap. (scraping google maps is against their terms, your call.)
- **partners into leads** - "whatsapp referral offer" opens a ready message offering a referral fee. when a partner sends a homeowner, or someone from a post shares their number, hit **they sent someone / got their number** and it becomes a real lead in Leads and Overview.
- overpass has three servers now (main, private.coffee, kumi) so one being down doesn't kill the crawl.

after pulling new code, re-run `database/schema.sql` once, it only adds new tables.

## where the right homeowners are (beyond karnataka)

| Audience | Channel | Targeting |
|---|---|---|
| Buyers in projects being handed over | Meta | Pin-radius (1-2 km) around each project in **Rules → Projects in handover**; age 28-55; interests home buying / interior design |
| NRIs who bought in Bengaluru | Meta | UAE, Qatar, Saudi, Oman, Kuwait, Singapore, US, UK, Australia; language English/Kannada/Tamil/Telugu/Malayalam; creatives that say "Video consultation · we manage the site while you're abroad" |
| People moving to Bengaluru | Meta | Hyderabad, Chennai, Pune, Mumbai, NCR + "recently moved"/"relocating" behaviours; creatives naming Bengaluru localities |
| High-intent search | Google | "home interiors bangalore", "3bhk interior cost bangalore", "villa interior designers bangalore", "<project name> interiors" - location: people *searching for* Bengaluru, anywhere in the world (Presence or interest) |

ad copy should name papillon and say a designer will call. never "get 3 free quotes", that pulls shared, low-intent leads and kills exclusivity.

## day to day
- **me:** watch *overview*, log ad spend in *campaigns* (needed for cost per qualified lead), tune *rules*
- **papillon:** open forwarded leads (whatsapp/email link), read the summary + chat, call the customer, drag the card along the *pipeline*. quotation + won ask for the value, lost asks why
- admin stuff (with `Authorization: Bearer <ADMIN_TOKEN>`): `POST /admin/leads/{id}/contact-now`, `/rescore`, `/erase` (data-deletion request), `/admin/reports/daily?start=2026-11-18`.

## tests
```bash
cd backend
pytest tests/test_rules.py                                   # rules only
TEST_DATABASE_URL=postgresql://… pytest tests/              # + full journey on a scratch db with database/schema.sql loaded
```
