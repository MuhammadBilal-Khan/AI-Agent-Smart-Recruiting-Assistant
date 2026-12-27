import { FormEvent, useEffect, useState } from "react";
import { Autopilot, Card, Job, api } from "./api";

const DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
const TEMPLATE = "What you will do, in two or three sentences.\n\nRequirements:\n- The first thing they must be able to do\n- The second\n- 2+ years of experience\n\nNice to have:\n- Something helpful but not essential";
const hour = (h: number) => `${String(h).padStart(2, "0")}:00`;

function Settings({ job, cards, run, admin }: { job: Job; cards: Card[]; admin: boolean; run: (fn: () => Promise<unknown>, done: string) => Promise<boolean> }) {
  const [value, setValue] = useState<Autopilot | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    let live = true;
    setValue(null);
    api<Autopilot>(`/requisitions/${job.requisition_id}/autopilot`).then(v => {
      if (live) setValue(v.interviewer || v.timezone !== "UTC" ? v : { ...v, timezone: Intl.DateTimeFormat().resolvedOptions().timeZone });
    }).catch(e => { if (live) setError(e.message); });
    return () => { live = false; };
  }, [job.requisition_id]);
  if (error) return <p className="alert" role="alert">{error}</p>;
  if (!value) return <p className="blank">Loading autopilot…</p>;
  const set = (change: Partial<Autopilot>) => setValue({ ...value, ...change });
  const scores = cards.filter(c => c.requisition_id === job.requisition_id && c.score !== null).map(c => c.score!);
  const invited = scores.filter(s => s >= value.advance_score).length;
  const weak = scores.filter(s => s < value.decline_score).length;
  const save = (enabled: boolean) => run(async () => setValue(await api<Autopilot>(`/requisitions/${job.requisition_id}/autopilot`, "PUT", { ...value, enabled })),
    enabled ? "Autopilot is on for this job." : "Settings saved. Autopilot is off.");
  return <form className="pilot" onSubmit={e => { e.preventDefault(); void save(value.enabled); }}>
    <div className="pilot-head"><div><h2>Autopilot</h2><p>{value.enabled ? "On. New applicants are handled as they arrive." : "Off. Applicants are scored, and wait for you."}</p></div>
      <button type="button" role="switch" aria-checked={value.enabled} aria-label="Autopilot" className="switch" disabled={!admin} onClick={() => void save(!value.enabled)}><i/></button></div>
    <fieldset disabled={!admin}>
      <div className="strip" aria-hidden="true">
        <i className="zone low" style={{ width: `${value.decline_score}%` }}/><i className="zone high" style={{ left: `${value.advance_score}%` }}/>
        {scores.map((s, i) => <b key={i} style={{ left: `${s}%`, bottom: `${8 + (scores.slice(0, i).filter(x => Math.abs(x - s) < 2).length % 4) * 11}px` }}/>)}
      </div>
      <div className="ranges">
        <label>Suggest decline below <output>{value.decline_score}</output><input type="range" min="0" max="99" value={value.decline_score}
          onChange={e => { const v = Number(e.target.value); set({ decline_score: v, advance_score: Math.max(value.advance_score, v + 1) }); }}/></label>
        <label>Invite automatically from <output>{value.advance_score}</output><input type="range" min="1" max="100" value={value.advance_score}
          onChange={e => { const v = Number(e.target.value); set({ advance_score: v, decline_score: Math.min(value.decline_score, v - 1) }); }}/></label>
      </div>
      <p className="effect">{scores.length ? <>Of {scores.length} scored applicant{scores.length === 1 ? "" : "s"}: <strong>{invited}</strong> would be invited, <strong>{scores.length - invited - weak}</strong> would come to you, and <strong>{weak}</strong> would be suggested for decline. </> : "Each dot will be an applicant once people apply. "}Nobody is declined until you confirm.</p>
      <div className="fields">
        <label>Interviewer<input value={value.interviewer} maxLength={200} placeholder="Who runs the interview" onChange={e => set({ interviewer: e.target.value })}/></label>
        <label>Interviewer’s email<input type="email" value={value.interviewer_email} maxLength={320} placeholder="For invitations and the scorecard" onChange={e => set({ interviewer_email: e.target.value })}/></label>
        <label>Meeting link<input type="url" value={value.meeting_link} maxLength={500} placeholder="https://" onChange={e => set({ meeting_link: e.target.value })}/></label>
        <label>Length<select value={value.duration_minutes} onChange={e => set({ duration_minutes: Number(e.target.value) })}>{[...new Set([30, 45, 60, 90, value.duration_minutes])].sort((a, b) => a - b).map(m => <option key={m} value={m}>{m} minutes</option>)}</select></label>
        <label>From<select value={value.start_hour} onChange={e => set({ start_hour: Number(e.target.value) })}>{[...Array(24).keys()].map(h => <option key={h} value={h}>{hour(h)}</option>)}</select></label>
        <label>Until<select value={value.end_hour} onChange={e => set({ end_hour: Number(e.target.value) })}>{[...Array(24).keys()].map(h => <option key={h} value={h + 1}>{hour(h + 1)}</option>)}</select></label>
        <label>Time zone<input value={value.timezone} maxLength={64} onChange={e => set({ timezone: e.target.value })}/></label>
      </div>
      <div className="days" role="group" aria-label="Interview days">{DAYS.map((day, i) => <button type="button" key={day} aria-pressed={value.weekdays.includes(i)}
        onClick={() => set({ weekdays: value.weekdays.includes(i) ? value.weekdays.filter(d => d !== i) : [...value.weekdays, i].sort() })}>{day}</button>)}</div>
      <button className="btn primary">Save settings</button>
    </fieldset>
    {!admin && <p className="blank">Only an administrator can change autopilot.</p>}
  </form>;
}

export function Jobs({ jobs, cards, tenantId, jobId, setJobId, admin, run }: {
  jobs: Job[]; cards: Card[]; tenantId: string; jobId: string; setJobId: (id: string) => void; admin: boolean;
  run: (fn: () => Promise<unknown>, done: string) => Promise<boolean>;
}) {
  const [creating, setCreating] = useState(false);
  const job = jobs.find(j => j.requisition_id === jobId) ?? jobs[0];
  const create = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    if (await run(async () => {
      const made = await api<Job>("/requisitions", "POST", { title: data.get("title"), description: data.get("description"),
        department: data.get("department") || null, location: data.get("location") || null });
      setJobId(made.requisition_id);
    }, "Job saved as a draft.")) setCreating(false);
  };
  // The server still refuses when another administrator is available to approve.
  const approve = (target: Job) => run(async () => {
    if (target.status === "draft") await api(`/requisitions/${target.requisition_id}/submit`, "POST", {});
    const waiting = (await api<{ approval_id: string; status: string }[]>(`/requisitions/${target.requisition_id}/approvals`)).find(a => a.status === "pending");
    if (waiting) await api(`/requisitions/${target.requisition_id}/approvals/${waiting.approval_id}/decision`, "POST", { decision: "approved", reason: null });
    await api(`/requisitions/${target.requisition_id}/publish`, "POST", {});
  }, "Job published. Share the link to start receiving applications.");
  const link = job?.public_slug && job.published_at ? `/careers/${tenantId}/${job.public_slug}` : "";
  return <>
    <header className="page-top"><div><h1>Jobs</h1><p>Set how each job handles its applicants.</p></div>
      <button className="btn primary" onClick={() => setCreating(!creating)}>{creating ? "Close" : "New job"}</button></header>
    {creating && <form className="panel new-job" onSubmit={e => void create(e)}>
      <label>Job title<input name="title" required maxLength={300}/></label>
      <div className="fields"><label>Department<input name="department" maxLength={200}/></label><label>Location<input name="location" maxLength={200}/></label></div>
      <label>Description<textarea name="description" required minLength={20} maxLength={20000} rows={10} defaultValue={TEMPLATE}/></label>
      <p className="sub">Applicants are scored against the bullet points under Requirements, so keep each one specific.</p>
      <button className="btn primary">Save draft</button>
    </form>}
    {!job && !creating && <p className="blank">No jobs yet. Create one to start receiving applications.</p>}
    {job && <div className="jobs-grid">
      <ul className="job-list">{jobs.map(j => { const own = cards.filter(c => c.requisition_id === j.requisition_id && c.status === "active");
        return <li key={j.requisition_id}><button aria-current={j === job} onClick={() => setJobId(j.requisition_id)}>
          <strong>{j.title}</strong><span>{[j.department, j.location].filter(Boolean).join(" · ") || "No location set"}</span>
          <span>{j.published_at ? `${own.length} active` : j.status.replace(/_/g, " ")}</span></button></li>; })}</ul>
      <div className="panel" key={job.requisition_id}>
        <div className="job-state"><div><h2>{job.title}</h2><p className="sub">{job.published_at ? "Published and accepting applications" : job.status === "approved" ? "Approved, not published yet" : job.status === "pending_approval" ? "Waiting for another administrator to approve it" : `Status: ${job.status.replace(/_/g, " ")}`}</p></div>
          <div>{admin && ["draft", "pending_approval"].includes(job.status) && <button className="btn primary" onClick={() => void approve(job)}>{job.status === "draft" ? "Approve and publish" : "Approve"}</button>}
            {job.status === "draft" && <button className="btn" onClick={() => void run(() => api(`/requisitions/${job.requisition_id}/submit`, "POST", {}), "Sent for approval.")}>Submit for approval</button>}
            {job.status === "approved" && !job.published_at && <button className="btn primary" onClick={() => void run(() => api(`/requisitions/${job.requisition_id}/publish`, "POST", {}), "Job published.")}>Publish</button>}
            {link && <><a className="btn" href={link} target="_blank" rel="noreferrer">View job page</a>
              <button className="btn" onClick={() => void run(() => navigator.clipboard.writeText(location.origin + link), "Link copied.")}>Copy link</button></>}</div></div>
        <Settings job={job} cards={cards} run={run} admin={admin}/>
      </div>
    </div>}
  </>;
}
