import { FormEvent, useState } from "react";

export type ScorecardValue = { ratings: Record<string, number>; notes: string; recommendation: "yes" | "no" };
const MEANING = ["", "Poor", "Weak", "Solid", "Strong", "Outstanding"];

export function ScorecardForm({ criteria, busy, onSubmit }: { criteria: string[]; busy: boolean; onSubmit: (value: ScorecardValue) => void }) {
  const [ratings, setRatings] = useState<Record<string, number>>({});
  const [verdict, setVerdict] = useState<"yes" | "no" | "">("");
  const [missing, setMissing] = useState(false);
  const submit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const notes = String(new FormData(event.currentTarget).get("notes") ?? "").trim();
    if (!verdict || !notes || criteria.some(c => !ratings[c])) { setMissing(true); return; }
    onSubmit({ ratings, notes, recommendation: verdict });
  };
  return <form className="scorecard" onSubmit={submit}>
    {criteria.map(name => <fieldset key={name}><legend>{name}</legend><div className="rate">{[1, 2, 3, 4, 5].map(n =>
      <button type="button" key={n} aria-pressed={ratings[name] === n} aria-label={`${n}, ${MEANING[n]}`} onClick={() => setRatings({ ...ratings, [name]: n })}>{n}</button>)}
      <span className="sub">{MEANING[ratings[name] ?? 0]}</span></div></fieldset>)}
    <label>What did you see or hear that supports this?<textarea name="notes" rows={4} maxLength={5000}/></label>
    <fieldset><legend>Should we hire them?</legend><div className="rate wide"><button type="button" aria-pressed={verdict === "yes"} onClick={() => setVerdict("yes")}>Yes</button>
      <button type="button" aria-pressed={verdict === "no"} onClick={() => setVerdict("no")}>No</button></div></fieldset>
    {missing && <p className="alert" role="alert">Rate every item, add a note, and choose yes or no.</p>}
    <button className="btn primary" disabled={busy}>Submit scorecard</button>
  </form>;
}
