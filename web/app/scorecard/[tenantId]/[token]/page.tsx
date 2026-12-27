"use client";

import { use } from "react";
import { usePrivateLink } from "../../../private-link";
import { ScorecardForm } from "../../../workspace/scorecard-form";

type Card = {
  organization: string; role: string; interviewer: string; candidate: string; starts_at: string;
  criteria: string[]; questions: string[]; submitted: boolean;
};

export default function ScorecardPage({ params }: { params: Promise<{ tenantId: string; token: string }> }) {
  const { tenantId, token } = use(params);
  const { data: card, error, busy, send } = usePrivateLink<Card>("scorecard", tenantId, token);
  return <main className="hq booking">
    {error && <p className="alert" role="alert">{error}</p>}
    {!card && !error && <p>Loading your scorecard…</p>}
    {card && (card.submitted ? <><p className="sub">{card.organization}</p><h1>Thank you, {card.interviewer.split(" ")[0]}.</h1><p>Your scorecard for {card.candidate} has been sent to the hiring team.</p></>
    : <><p className="sub">{card.organization} · {card.role}</p><h1>{card.candidate}</h1>
      <p>{new Date(card.starts_at).toLocaleString(undefined, { weekday: "long", day: "numeric", month: "long", hour: "numeric", minute: "2-digit" })}</p>
      {card.questions.length > 0 && <section className="kit"><h2>Worth asking</h2><ul>{card.questions.map((q, i) => <li key={i}>{q}</li>)}</ul></section>}
      <section><h2>After the interview</h2><p className="sub">Rate what you heard in the interview. Leave out anything about age, family, health, or background.</p>
        <ScorecardForm criteria={card.criteria} busy={busy} onSubmit={value => void send(value)}/></section></>)}
  </main>;
}
