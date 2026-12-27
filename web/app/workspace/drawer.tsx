import { useEffect, useRef, useState } from "react";
import { Assessment, Card, Feedback, Interview, Message, Workflow, api, shortTime, stageLabel } from "./api";
import { Score } from "./score";
import { ScorecardForm, ScorecardValue } from "./scorecard-form";

export function Drawer({ card, declining, workflows, stages, busy, emailReady, admin, onClose, onAdvance, onDecline, onMove, onOffer, onScorecard }: {
  card: Card; declining: boolean; workflows: Workflow[]; stages: string[]; busy: boolean; emailReady: boolean; admin: boolean;
  onOffer: (terms: string) => void; onScorecard: (interviewId: string, value: ScorecardValue) => void;
  onClose: () => void; onAdvance: () => void; onDecline: (reason: string) => void; onMove: (stage: string) => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [assessment, setAssessment] = useState<Assessment | null>(null);
  const [messages, setMessages] = useState<Message[]>([]);
  const [body, setBody] = useState<Record<string, string>>({});
  const [identity, setIdentity] = useState<{ name: string; email: string; phone?: string | null } | null>(null);
  const [confirming, setConfirming] = useState(declining);
  const [reason, setReason] = useState("");
  const [offering, setOffering] = useState(false);
  const [terms, setTerms] = useState("");
  const [interview, setInterview] = useState<Interview | null>(null);
  const [feedback, setFeedback] = useState<Feedback | null>(null);
  const [error, setError] = useState("");
  const id = card.application_id;
  useEffect(() => { if (!dialog.current?.open) dialog.current?.showModal(); }, []);
  useEffect(() => {
    let live = true;
    const fail = (e: Error) => { if (live) setError(e.message); };
    if (card.outcome !== "pending") api<Assessment>(`/applications/${id}/assessment`).then(v => { if (live) setAssessment(v); }).catch(fail);
    api<Message[]>(`/applications/${id}/communications`).then(v => { if (live) setMessages(v); }).catch(fail);
    if (card.interview_id) {
      api<Interview[]>(`/applications/${id}/interviews`).then(v => { if (live) setInterview(v.find(i => i.interview_id === card.interview_id) ?? null); }).catch(fail);
      if (card.rating !== null) api<Feedback>(`/interviews/${card.interview_id}/feedback`).then(v => { if (live) setFeedback(v); }).catch(fail);
    }
    return () => { live = false; };
  }, [id, card.stage, card.status, card.outcome, card.interview_id, card.rating, card.interview_at]);
  const attempt = (work: Promise<unknown>) => { setError(""); work.catch((e: Error) => setError(e.message)); };
  const active = card.status === "active";
  return <dialog ref={dialog} className="drawer" aria-labelledby="drawer-title" onClose={onClose} onClick={e => { if (e.target === dialog.current) dialog.current?.close(); }}>
    <div className="drawer-inner">
      <header><div><h2 id="drawer-title">{identity?.name ?? card.label}</h2><p className="sub">{card.role} · {active ? stageLabel(card.stage, workflows) : card.status}</p></div>
        <button className="close" aria-label="Close" onClick={() => dialog.current?.close()}>×</button></header>
      {error && <p className="alert" role="alert">{error}</p>}
      <div className="identity">{identity ? <span>{identity.email}{identity.phone ? ` · ${identity.phone}` : ""}</span>
        : <><span>Name and contact details are hidden so you judge the evidence.</span>
          <button className="link" onClick={() => attempt(api<NonNullable<typeof identity>>(`/applications/${id}/identity`).then(setIdentity))}>Reveal (recorded)</button></>}</div>

      {active && <section className="act">
        {confirming ? <div className="confirm"><label>Reason for declining (kept in your records)<textarea rows={2} maxLength={1000} value={reason} onChange={e => setReason(e.target.value)}/></label>
          <p className="sub">{emailReady ? "The candidate will be emailed a polite decline." : "A polite decline message will be prepared. Email isn’t connected, so it won’t be sent."}</p>
          <div className="buttons"><button className="btn" onClick={() => setConfirming(false)}>Back</button><button className="btn danger" disabled={busy} onClick={() => onDecline(reason)}>Decline candidate</button></div></div>
        : offering ? <div className="confirm"><label>Offer terms<textarea rows={6} maxLength={10000} value={terms} placeholder={"Salary:\nStart date:\nLocation:\nBenefits:"} onChange={e => setTerms(e.target.value)}/></label>
          <p className="sub">{emailReady ? "The candidate will be emailed a private link to accept or decline." : "Email isn’t connected, so copy the offer link from Messages and send it yourself."}</p>
          <div className="buttons"><button className="btn" onClick={() => setOffering(false)}>Back</button><button className="btn primary" disabled={busy || !terms.trim()} onClick={() => onOffer(terms)}>Send offer</button></div></div>
        : <div className="buttons">{card.next_action === "decide" && admin && <button className="btn primary" disabled={busy} onClick={() => setOffering(true)}>Make an offer</button>}
          {card.next_action === "screen" && <button className="btn primary" disabled={busy} onClick={onAdvance}>Invite to interview</button>}
          <button className="btn" disabled={busy} onClick={() => setConfirming(true)}>Decline</button>
          <label className="move">Move to<select value={card.stage} disabled={busy} onChange={e => onMove(e.target.value)}>{stages.map(s => <option key={s} value={s}>{stageLabel(s, workflows)}</option>)}</select></label></div>}
        {card.interview_at && <p className="booked">Interview {shortTime(card.interview_at)} with {card.interviewer}</p>}
        {card.next_action === "answer" && <p className="booked">Offer sent. Waiting for the candidate’s answer.</p>}
        {card.next_action === "decide" && !admin && <p className="sub">An administrator can make the offer.</p>}
      </section>}

      {feedback && <section className="heard-panel"><h3>What the interviewer said</h3>
        <p>{feedback.recommendation && <strong>{feedback.recommendation === "yes" ? "Hire. " : "Don’t hire. "}</strong>}{feedback.notes}</p>
        <ul>{Object.entries(feedback.ratings).map(([name, value]) => <li key={name}><span>{name}</span><b aria-label={`${value} of 5`}>{[1, 2, 3, 4, 5].map(n => <i key={n} className={n <= value ? "on" : ""}/>)}</b></li>)}</ul></section>}
      {card.next_action === "scorecard" && interview && <section><h3>Interview scorecard</h3>
        <p className="sub">{interview.interviewer} hasn’t sent this yet. You can fill it in for them.</p>
        <ScorecardForm criteria={interview.criteria} busy={busy} onSubmit={value => onScorecard(interview.interview_id, value)}/></section>}

      <section><div className="verdict"><Score value={card.score} size="large"/><p>{assessment?.summary ?? (card.outcome === "pending" ? "Scoring this application…" : card.summary)}</p></div>
        <h3>Evidence for each requirement</h3>
        <ul className="evidence">{assessment?.matches?.map((m, i) => <li key={i}><Score value={m.score}/><div><strong>{m.requirement}</strong>{m.kind === "nice" && <em>nice to have</em>}
          {m.evidence ? <blockquote>{m.evidence}</blockquote> : <p className="sub">Nothing in the resume supports this.</p>}
          {m.missing.length > 0 && <p className="miss">Not mentioned: {m.missing.join(", ")}</p>}</div></li>)}</ul>
        {!!assessment?.gaps?.length && <><h3>Ask about</h3><ul className="gaps">{assessment.gaps.map((g, i) => <li key={i}>{g}</li>)}</ul></>}
      </section>

      <section><h3>Messages</h3>{messages.length === 0 && <p className="blank">No messages yet.</p>}
        <ul className="messages">{messages.map(m => <li key={m.communication_id}><div><strong>{m.subject}</strong><span className={`state ${m.status === "sent" ? "good" : ""}`}>{m.status === "draft" ? "not sent" : m.status}</span></div>
          {body[m.communication_id] ? <pre>{body[m.communication_id]}</pre>
            : <button className="link" onClick={() => attempt(api<{ body: string }>(`/communications/${m.communication_id}/body`).then(v => setBody(b => ({ ...b, [m.communication_id]: v.body }))))}>Read message</button>}
        </li>)}</ul></section>
    </div>
  </dialog>;
}
