import { useState } from "react";
import { Card, Job, Workflow, needsYou, shortTime, stageLabel } from "./api";
import { Score } from "./score";

const DEFAULT_STAGES = ["new", "screen", "interview", "offer"];

export function Pipeline({ cards, jobs, workflows, jobId, setJobId, onOpen, onMove }: {
  cards: Card[]; jobs: Job[]; workflows: Workflow[]; jobId: string; setJobId: (id: string) => void;
  onOpen: (card: Card) => void; onMove: (card: Card, stage: string) => void;
}) {
  const [over, setOver] = useState("");
  const [closed, setClosed] = useState(false);
  const shown = cards.filter(c => (!jobId || c.requisition_id === jobId) && (closed || c.status === "active"));
  const workflow = workflows.find(w => w.workflow_id === jobs.find(j => j.requisition_id === jobId)?.workflow_id);
  const stages = workflow?.stages.map(s => s.key) ?? [...new Set([...DEFAULT_STAGES, ...shown.map(c => c.stage)])];
  return <>
    <header className="page-top"><div><h1>Pipeline</h1><p>Drag a candidate to move them, or open one to see the evidence.</p></div>
      <div className="filters"><select aria-label="Job" value={jobId} onChange={e => setJobId(e.target.value)}><option value="">All jobs</option>
        {jobs.map(j => <option key={j.requisition_id} value={j.requisition_id}>{j.title}</option>)}</select>
        <label className="check"><input type="checkbox" checked={closed} onChange={e => setClosed(e.target.checked)}/>Show closed</label></div></header>
    <div className="board">{stages.map(stage => {
      const column = shown.filter(c => c.stage === stage).sort((a, b) => (b.score ?? -1) - (a.score ?? -1));
      return <section key={stage} className={over === stage ? "over" : ""} aria-label={stageLabel(stage, workflows)}
        onDragOver={e => { e.preventDefault(); setOver(stage); }} onDragLeave={e => { if (!e.currentTarget.contains(e.relatedTarget as Node)) setOver(""); }}
        onDrop={e => { e.preventDefault(); setOver(""); const card = cards.find(c => c.application_id === e.dataTransfer.getData("text/plain")); if (card && card.stage !== stage) onMove(card, stage); }}>
        <h2>{stageLabel(stage, workflows)}<span>{column.length}</span></h2>
        {column.map(c => <button key={c.application_id} className={`tile ${c.status !== "active" ? "closed" : ""}`} draggable={c.status === "active"}
          onDragStart={e => e.dataTransfer.setData("text/plain", c.application_id)} onClick={() => onOpen(c)}>
          <span className="tile-top"><strong>{c.label}</strong><Score value={c.score}/></span>
          {!jobId && <span className="sub">{c.role}</span>}
          <span className="tags">{c.skills.slice(0, 3).map(s => <span key={s}>{s}</span>)}</span>
          {c.status !== "active" ? <span className="state">{c.status}</span>
            : c.next_action === "answer" ? <span className="state">Offer sent, waiting for an answer</span>
            : c.interview_at ? <span className="state good">{shortTime(c.interview_at)}</span>
            : needsYou(c) ? <span className="state wait">Needs you</span>
            : c.outcome === "pending" ? <span className="state">Scoring</span>
            : c.outcome === "advanced" && c.stage === "screen" ? <span className="state auto">Invited by autopilot</span> : null}
        </button>)}
        {column.length === 0 && <p className="blank">No one here</p>}
      </section>; })}</div>
  </>;
}
