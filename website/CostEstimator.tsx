// interiors cost estimator for the papillon site. 4 taps -> a price range -> "send me the room-wise estimate"
// the lead lands in the pipeline with home, scope and budget already filled, so the whatsapp chat is shorter
// render <CostEstimator /> on the home page above the fold or on /cost-estimator. uses the same VITE_LEADS_API as EnquiryForm
import { useEffect, useMemo, useState, type FormEvent } from "react";

const API = (import.meta as any).env?.VITE_LEADS_API ?? "https://leadsapi.papilloninteriors.in";
const CONSENT =
  "I agree that Papillon Interiors may message me on WhatsApp (including an automated assistant) and call me about my interiors enquiry.";

// papillon's ballpark ranges in lakhs [low, high]. CHANGE THESE to papillon's real numbers before going live
const RATES: Record<string, Record<string, Record<string, [number, number]>>> = {
  "2 BHK": { full: { essential: [8, 11], premium: [12, 17], luxe: [18, 25] },
             kw: { essential: [4, 6], premium: [6, 9], luxe: [9, 13] },
             kitchen: { essential: [2, 3], premium: [3.5, 5], luxe: [5.5, 8] } },
  "3 BHK": { full: { essential: [11, 15], premium: [15, 22], luxe: [23, 32] },
             kw: { essential: [5, 7], premium: [7.5, 11], luxe: [11, 16] },
             kitchen: { essential: [2.5, 3.5], premium: [4, 5.5], luxe: [6, 9] } },
  "4 BHK": { full: { essential: [16, 21], premium: [22, 30], luxe: [31, 45] },
             kw: { essential: [6.5, 9], premium: [9.5, 14], luxe: [14, 20] },
             kitchen: { essential: [3, 4], premium: [4.5, 6.5], luxe: [7, 10] } },
  Villa: { full: { essential: [22, 30], premium: [30, 45], luxe: [45, 70] },
           kw: { essential: [9, 12], premium: [12, 18], luxe: [18, 28] },
           kitchen: { essential: [3.5, 5], premium: [5.5, 8], luxe: [8, 12] } },
};
const HOMES = Object.keys(RATES);
const SCOPES = [
  { k: "full", label: "Complete home", sub: "kitchen, wardrobes, living, ceilings, lights", form: "Complete home interiors" },
  { k: "kw", label: "Kitchen + wardrobes", sub: "the big storage pieces", form: "A few rooms" },
  { k: "kitchen", label: "Just the kitchen", sub: "modular kitchen with appliances fitted", form: "Modular kitchen" },
];
const FINISH = [
  { k: "essential", label: "Essential", sub: "laminates, clean and practical" },
  { k: "premium", label: "Premium", sub: "acrylic / PU, soft-close everything" },
  { k: "luxe", label: "Luxe", sub: "veneer, custom pieces, statement lighting" },
];
const POSSESSION = ["Already have keys", "Within 3 months", "3–6 months", "Later than that"];
const POSS_VALUE: Record<string, string> = {
  "Already have keys": "Already received", "Within 3 months": "Within 3 months",
  "3–6 months": "3–6 months", "Later than that": "6–12 months",
};

const lakh = (n: number) => (n >= 100 ? `₹${(n / 100).toFixed(1)} Cr` : `₹${n % 1 ? n.toFixed(1) : n} L`);

function useCount(target: number) {
  const [v, setV] = useState(target);
  useEffect(() => {
    const from = v, start = performance.now();
    let raf = 0;
    const tick = (t: number) => {
      const p = Math.min(1, (t - start) / 600);
      setV(from + (target - from) * (1 - Math.pow(1 - p, 3)));
      if (p < 1) raf = requestAnimationFrame(tick);
    };
    raf = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(raf);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [target]);
  return v;
}

export default function CostEstimator() {
  const [step, setStep] = useState(0);
  const [home, setHome] = useState("");
  const [scope, setScope] = useState("");
  const [finish, setFinish] = useState("");
  const [poss, setPoss] = useState("");
  const [f, setF] = useState({ name: "", phone: "", locality: "", project: "", company_website: "" });
  const [consent, setConsent] = useState(false);
  const [state, setState] = useState<"idle" | "sending" | "done" | "error">("idle");
  const [msg, setMsg] = useState("");

  const range = useMemo<[number, number]>(() => {
    if (!home || !scope || !finish) return [0, 0];
    return RATES[home][scope][finish];
  }, [home, scope, finish]);
  const lo = useCount(range[0]), hi = useCount(range[1]);

  const pick = (fn: (v: string) => void, v: string) => { fn(v); setTimeout(() => setStep((s) => s + 1), 180); };

  async function submit(e: FormEvent) {
    e.preventDefault();
    if (!f.name || !f.phone) { setMsg("Name and mobile please."); return; }
    if (!consent) { setMsg("Tick the box so we can send it on WhatsApp."); return; }
    setState("sending"); setMsg("");
    const q = new URLSearchParams(location.search);
    const utm: Record<string, string> = { utm_content: "cost-estimator" };
    ["utm_source", "utm_medium", "utm_campaign", "gclid", "fbclid"].forEach((k) => { const v = q.get(k); if (v) utm[k] = v; });
    const sc = SCOPES.find((x) => x.k === scope)!;
    try {
      const r = await fetch(`${API}/intake/web`, {
        method: "POST", headers: { "content-type": "application/json" },
        body: JSON.stringify({
          ...f, country: "IN", city: "Bengaluru", configuration: home === "Villa" ? "Villa" : home, scope: sc.form,
          budget: `${range[0]}-${range[1]} lakhs`, possession: POSS_VALUE[poss] ?? "",
          message: `Cost estimator: ${home}, ${sc.label}, ${finish} finish, showed ${lakh(range[0])} to ${lakh(range[1])}`,
          consent: true, consent_text: CONSENT, utm, page: location.pathname,
        }),
      });
      if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || "x");
      setState("done");
    } catch (err) {
      setState("error");
      setMsg((err as Error).message === "invalid phone number" ? "Check the mobile number?" : "Didn't go through, try again.");
    }
  }

  const steps = [
    { t: "What's the home?", body: (
      <div className="pe-opts pe-4">{HOMES.map((h) => (
        <button type="button" key={h} className={home === h ? "on" : ""} onClick={() => pick(setHome, h)}><b>{h}</b></button>
      ))}</div>) },
    { t: "What are we doing?", body: (
      <div className="pe-opts">{SCOPES.map((s) => (
        <button type="button" key={s.k} className={scope === s.k ? "on" : ""} onClick={() => pick(setScope, s.k)}>
          <b>{s.label}</b><small>{s.sub}</small></button>
      ))}</div>) },
    { t: "Pick a finish", body: (
      <div className="pe-opts">{FINISH.map((s) => (
        <button type="button" key={s.k} className={finish === s.k ? "on" : ""} onClick={() => pick(setFinish, s.k)}>
          <b>{s.label}</b><small>{s.sub}</small></button>
      ))}</div>) },
    { t: "When do you get the keys?", body: (
      <div className="pe-opts pe-2">{POSSESSION.map((p) => (
        <button type="button" key={p} className={poss === p ? "on" : ""} onClick={() => pick(setPoss, p)}><b>{p}</b></button>
      ))}</div>) },
  ];

  return (
    <section className="pe">
      <div className="pe-top">
        <span className="pe-k">Interiors cost estimator</span>
        <div className="pe-bar"><i style={{ width: `${Math.min(step, 4) * 25}%` }} /></div>
      </div>

      {step < 4 && (
        <div className="pe-step" key={step}>
          <h3>{steps[step].t}</h3>
          {steps[step].body}
          {step > 0 && <button type="button" className="pe-back" onClick={() => setStep(step - 1)}>← back</button>}
        </div>
      )}

      {step >= 4 && state !== "done" && (
        <div className="pe-step" key="result">
          <p className="pe-for">{home} · {SCOPES.find((s) => s.k === scope)?.label} · {FINISH.find((s) => s.k === finish)?.label}</p>
          <div className="pe-range">{lakh(Math.round(lo * 2) / 2)} <span>to</span> {lakh(Math.round(hi * 2) / 2)}</div>
          <p className="pe-note">Ballpark for Bengaluru, incl. materials, fitting and GST. Your actual quote depends on the floor plan.</p>
          <form onSubmit={submit} noValidate>
            <h4>Get the room-wise breakdown on WhatsApp</h4>
            <div className="pe-grid">
              <input placeholder="Your name" value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} autoComplete="name" />
              <input placeholder="Mobile number" inputMode="tel" value={f.phone} onChange={(e) => setF({ ...f, phone: e.target.value })} autoComplete="tel-national" />
              <input placeholder="Apartment / project (optional)" value={f.project} onChange={(e) => setF({ ...f, project: e.target.value })} />
              <input placeholder="Locality, e.g. Whitefield" value={f.locality} onChange={(e) => setF({ ...f, locality: e.target.value })} />
              <input className="pe-hp" tabIndex={-1} autoComplete="off" value={f.company_website}
                     onChange={(e) => setF({ ...f, company_website: e.target.value })} aria-hidden />
            </div>
            <label className="pe-consent">
              <input type="checkbox" checked={consent} onChange={(e) => setConsent(e.target.checked)} /><span>{CONSENT}</span>
            </label>
            {msg && <p className="pe-msg">{msg}</p>}
            <button className="pe-go" disabled={state === "sending"}>{state === "sending" ? "Sending…" : "Send it to my WhatsApp"}</button>
            <button type="button" className="pe-back" onClick={() => setStep(0)}>start over</button>
          </form>
        </div>
      )}

      {state === "done" && (
        <div className="pe-step pe-done" key="done">
          <div className="pe-tick">✓</div>
          <h3>On its way, {f.name.split(" ")[0]}</h3>
          <p>Check WhatsApp in a minute. If it looks right, you can book a free consultation from there.</p>
        </div>
      )}

      <style>{`
        .pe{max-width:640px;background:#f6f1ea;color:#1f1a24;border-radius:22px;padding:28px;box-shadow:0 20px 60px rgba(31,26,36,.08);font-family:inherit;overflow:hidden}
        .pe-top{display:flex;align-items:center;gap:14px;margin-bottom:22px}
        .pe-k{font-size:11px;font-weight:700;letter-spacing:.16em;text-transform:uppercase;color:#b08442;white-space:nowrap}
        .pe-bar{flex:1;height:3px;background:#e6dccf;border-radius:3px;overflow:hidden}
        .pe-bar i{display:block;height:100%;background:#b08442;transition:width .45s cubic-bezier(.2,.8,.2,1)}
        .pe-step{animation:pe-in .4s cubic-bezier(.2,.8,.2,1) both}
        @keyframes pe-in{from{opacity:0;transform:translateX(24px)}to{opacity:1;transform:none}}
        .pe h3{font:400 28px/1.15 Georgia,serif;margin:0 0 18px}
        .pe-opts{display:grid;gap:10px}.pe-4{grid-template-columns:repeat(2,1fr)}.pe-2{grid-template-columns:repeat(2,1fr)}
        .pe-opts button{display:flex;flex-direction:column;gap:3px;text-align:left;border:1px solid #e2d8cb;background:#fff;border-radius:14px;
          padding:16px 18px;cursor:pointer;font:inherit;color:inherit;transition:transform .2s,box-shadow .2s,background .2s}
        .pe-opts button:hover{transform:translateY(-2px);box-shadow:0 8px 22px rgba(31,26,36,.08)}
        .pe-opts button.on{background:#1f1a24;color:#f6f1ea;border-color:#1f1a24}
        .pe-opts b{font-size:16px}.pe-opts small{color:#7a6f66;font-size:13px}.pe-opts .on small{color:#d9cfc2}
        .pe-back{margin-top:16px;background:none;border:0;color:#7a6f66;cursor:pointer;font:inherit;font-size:13px;padding:0}
        .pe-for{margin:0;color:#7a6f66;font-size:14px}
        .pe-range{font:400 44px/1.1 Georgia,serif;margin:6px 0 8px;font-variant-numeric:tabular-nums}
        .pe-range span{font-size:20px;color:#7a6f66}
        .pe-note{font-size:12px;color:#7a6f66;margin:0 0 22px}
        .pe h4{margin:0 0 12px;font-size:15px}
        .pe-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:10px}
        .pe-grid input{padding:13px 14px;border:1px solid #d9cfc1;border-radius:10px;font:inherit;background:#fff}
        .pe-hp{position:absolute;left:-9999px;opacity:0;height:0;width:0}
        .pe-consent{display:flex;gap:10px;align-items:flex-start;font-size:12px;line-height:1.5;margin:14px 0;color:#4a4048}
        .pe-consent input{margin-top:3px}
        .pe-msg{color:#b3402c;font-size:13px;margin:0 0 10px}
        .pe-go{display:block;width:100%;padding:15px;border:0;border-radius:999px;background:#b08442;color:#fff;font-weight:700;font-size:15px;cursor:pointer;transition:transform .2s}
        .pe-go:hover{transform:translateY(-1px)}.pe-go:disabled{opacity:.6}
        .pe-done{text-align:center;padding:20px 0}
        .pe-tick{width:60px;height:60px;border-radius:50%;background:#1f1a24;color:#f6f1ea;display:grid;place-items:center;margin:0 auto 16px;font-size:28px;
          animation:pe-pop .5s cubic-bezier(.2,1.6,.4,1) both}
        @keyframes pe-pop{from{transform:scale(.3);opacity:0}to{transform:none;opacity:1}}
        @media (max-width:520px){.pe{padding:20px}.pe-range{font-size:34px}.pe h3{font-size:24px}}
      `}</style>
    </section>
  );
}
