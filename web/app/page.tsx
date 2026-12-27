"use client";

import { useCallback, useEffect, useState } from "react";
import { useSession } from "./session";
import { Activity, Card, Job, Workflow, api, needsYou } from "./workspace/api";
import { Drawer } from "./workspace/drawer";
import { Jobs } from "./workspace/jobs";
import { Pipeline } from "./workspace/pipeline";
import { Today } from "./workspace/today";
import { Welcome } from "./workspace/welcome";

export type Organization = { tenant_id: string; display_name: string; role: string };
type View = "Today" | "Pipeline" | "Jobs";
const REFRESH_MS = 8000;

export default function Workspace() {
  const { user, loading, demo } = useSession();
  const [organization, setOrganization] = useState<Organization | null>(null);
  const [organizations, setOrganizations] = useState<Organization[]>([]);
  const [ready, setReady] = useState(false);
  const [view, setView] = useState<View>("Today");
  const [data, setData] = useState<{ cards: Card[]; truncated: boolean; jobs: Job[]; workflows: Workflow[]; activity: Activity } | null>(null);
  const [jobId, setJobId] = useState("");
  const [open, setOpen] = useState<{ id: string; declining: boolean } | null>(null);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<{ text: string; bad: boolean } | null>(null);

  useEffect(() => {
    if (loading) return;
    if (!user) { setReady(true); return; }
    void (async () => {
      try {
        const response = await fetch("/api/workspace/organization", { cache: "no-store" });
        const body = await response.json();
        if (!response.ok) throw new Error(body?.detail ?? "Your organizations could not be loaded.");
        const list = body.organizations as Organization[];
        let chosen = list.find(o => o.tenant_id === body.selectedTenantId) ?? null;
        if (!chosen && list.length === 1) {
          const selected = await fetch("/api/workspace/organization", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ tenant_id: list[0].tenant_id }) });
          if (selected.ok) chosen = list[0];
        }
        setOrganizations(list);
        setOrganization(chosen);
      } catch (e) { setMessage({ text: e instanceof Error ? e.message : "Your organizations could not be loaded.", bad: true }); }
      setReady(true);
    })();
  }, [loading, user]);

  const load = useCallback(async () => {
    const [board, jobs, workflows, activity] = await Promise.all([
      api<{ cards: Card[]; truncated: boolean }>("/pipeline"), api<Job[]>("/requisitions"), api<Workflow[]>("/workflows"), api<Activity>("/autopilot/activity")]);
    setData({ ...board, jobs, workflows, activity });
  }, []);
  useEffect(() => {
    if (!organization) return;
    const refresh = () => { if (!document.hidden) load().catch(e => setMessage({ text: e.message, bad: true })); };
    refresh();
    const timer = setInterval(refresh, REFRESH_MS);
    return () => clearInterval(timer);
  }, [organization, load]);
  useEffect(() => {
    if (!message || message.bad) return;
    const timer = setTimeout(() => setMessage(null), 4000);
    return () => clearTimeout(timer);
  }, [message]);

  const run = async (work: () => Promise<unknown>, done: string) => {
    setBusy(true); setMessage(null);
    try { await work(); await load(); setMessage({ text: done, bad: false }); return true; }
    catch (e) { setMessage({ text: e instanceof Error ? e.message : "The request failed. Try again.", bad: true }); return false; }
    finally { setBusy(false); }
  };

  if (loading || !ready) return <main className="hq gate"><p>Opening your workspace…</p></main>;
  if (!user) return <main className="hq gate"><h1>Hiring that runs itself.<br/>You make the calls.</h1>
    <p>RecruitRAG scores every applicant on evidence, invites the strong ones and books the interviews.</p>
    <div className="buttons"><a className="btn primary" href="/login">Sign in</a><a className="btn" href="/signup">Create account</a></div></main>;
  if (!organization && message?.bad) return <main className="hq gate"><h1>Your workspace didn’t open</h1><p>{message.text}</p>
    <button className="btn primary" onClick={() => location.reload()}>Try again</button></main>;
  if (!organization) return <Welcome email={user.email} organizations={organizations} onReady={(chosen, created) => { setOrganization(chosen); if (created) setView("Jobs"); }}/>;

  const cards = data?.cards ?? [];
  const waiting = cards.filter(needsYou).length;
  const card = cards.find(c => c.application_id === open?.id);
  const stagesFor = (c: Card) => data?.workflows.find(w => w.workflow_id === data.jobs.find(j => j.requisition_id === c.requisition_id)?.workflow_id)
    ?.stages.filter(s => (s.outcome ?? "active") === "active").map(s => s.key) ?? ["new", "screen", "interview", "offer"];
  const decide = (c: Card, decision: "advance" | "decline", reason = "") => run(
    () => api(`/applications/${c.application_id}/decision`, "POST", { decision, reason: reason.trim() || null }),
    decision === "advance" ? `${c.label} moved forward.` : `${c.label} was declined.`).then(ok => { if (ok) setOpen(null); });
  const move = (c: Card, stage: string) => run(() => api(`/applications/${c.application_id}/stage`, "POST", { stage_key: stage, status: "active", reason: null }), `${c.label} moved.`);

  return <div className="hq shell">
    <nav className="rail" aria-label="Main"><div className="logo"><svg viewBox="0 0 28 28" aria-hidden="true"><path d="M4 22V6h9a5.5 5.5 0 0 1 1.5 10.8L20 22" fill="none" stroke="currentColor" strokeWidth="3.2"/><circle cx="23" cy="7" r="3" fill="#c9f26c"/></svg>RecruitRAG</div>
      {(["Today", "Pipeline", "Jobs"] as View[]).map(v => <button key={v} aria-current={view === v ? "page" : undefined} onClick={() => { setView(v); setMessage(null); }}>{v}{v === "Today" && waiting > 0 && <b>{waiting}</b>}</button>)}
      <div className="rail-end"><a href="/manage">Manage</a><a href="/settings">Team</a><p><strong>{organization.display_name}</strong>{user.email}</p>
        {!demo && <form action="/logout" method="post"><button>Sign out</button></form>}</div></nav>
    <main className="stage">
      {message && <p className={message.bad ? "alert" : "toast"} role={message.bad ? "alert" : "status"}>{message.text}{message.bad && <button aria-label="Dismiss" onClick={() => setMessage(null)}>×</button>}</p>}
      {!data ? !message && <p className="blank">Loading your pipeline…</p> : <>
        {data.truncated && <p className="blank">Showing the 500 most recent applications.</p>}
        {!data.activity.email_configured && cards.length > 0 && view === "Today" && <p className="notice">Email isn’t connected, so invitations are written but not sent. Open a candidate to read them.</p>}
        {view === "Today" && <Today cards={cards} activity={data.activity} busy={busy} onOpen={(c, declining = false) => setOpen({ id: c.application_id, declining })} onAdvance={c => void decide(c, "advance")} onJobs={() => setView("Jobs")}/>}
        {view === "Pipeline" && <Pipeline cards={cards} jobs={data.jobs} workflows={data.workflows} jobId={jobId} setJobId={setJobId} onOpen={c => setOpen({ id: c.application_id, declining: false })} onMove={(c, s) => void move(c, s)}/>}
        {view === "Jobs" && <Jobs jobs={data.jobs} cards={cards} tenantId={organization.tenant_id} jobId={jobId} setJobId={setJobId} admin={organization.role === "admin"} run={run}/>}
      </>}
    </main>
    {card && open && data && <Drawer key={open.id} card={card} declining={open.declining} workflows={data.workflows} stages={stagesFor(card)} busy={busy} emailReady={data.activity.email_configured}
      onClose={() => setOpen(null)} onAdvance={() => void decide(card, "advance")} onDecline={r => void decide(card, "decline", r)} onMove={s => void move(card, s)} admin={organization.role === "admin"}
      onOffer={terms => void run(() => api(`/applications/${card.application_id}/offer`, "POST", { terms }), "Offer sent.").then(ok => { if (ok) setOpen(null); })}
      onScorecard={(id, value) => void run(() => api(`/interviews/${id}/feedback`, "POST", value), "Scorecard saved.")}/>}
  </div>;
}
