import { Activity, ActivityEvent, Card, ago, needsYou, shortTime, stageLabel } from "./api";
import { Score } from "./score";

function describe(event: ActivityEvent, cards: Card[]): string | null {
  const card = cards.find(c => c.application_id === event.details.application_id);
  const who = card ? `${card.label} · ${card.role}` : "A candidate";
  switch (event.type) {
    case "application.created": return `${who} applied`;
    case "autopilot.assessed": return event.details.score === null ? `${who} could not be scored` : `Scored ${who} at ${event.details.score}`;
    case "application.stage_changed": return event.details.to_status === "rejected"
      ? `${who} was declined` : event.details.to_status === "hired" ? `${who} was hired`
      : event.details.to_status === "withdrawn" ? `${who} withdrew` : `Moved ${who} to ${stageLabel(String(event.details.to_stage))}`;
    case "booking.invited": return `Invited ${who} to pick an interview time`;
    case "interview.scheduled": return `${who} booked an interview`;
    case "interview.rescheduled": return `${who} changed their interview time`;
    case "interview.feedback_recorded": return `The interviewer scored ${who}`;
    case "offer.sent": return `${who} was sent an offer`;
    case "offer.accepted": return `${who} accepted the offer`;
    case "offer.declined": return `${who} declined the offer`;
    case "communication.sent": return "Sent an email to a candidate";
    case "autopilot.updated": return event.details.enabled ? "Autopilot was turned on for a job" : "Autopilot settings were changed";
    default: return null;
  }
}

const ORDER = ["decide", "scorecard", "screen"];

export function Today({ cards, activity, busy, onOpen, onAdvance, onJobs }: {
  cards: Card[]; activity: Activity; busy: boolean;
  onOpen: (card: Card, declining?: boolean) => void; onAdvance: (card: Card) => void; onJobs: () => void;
}) {
  const waiting = cards.filter(needsYou)
    .sort((a, b) => ORDER.indexOf(a.next_action!) - ORDER.indexOf(b.next_action!) || (b.score ?? -1) - (a.score ?? -1));
  const upcoming = cards.filter(c => c.interview_at).sort((a, b) => a.interview_at!.localeCompare(b.interview_at!));
  const { week } = activity;
  return <>
    <header className="page-top"><div>
      <h1>{waiting.length ? `${waiting.length} candidate${waiting.length === 1 ? " needs" : "s need"} your decision` : cards.length ? "Nothing is waiting for you" : "Open your first job"}</h1>
      <p>{cards.length ? "Autopilot scores every application. You decide the ones it isn’t sure about, and every rejection."
        : "Publish a job and applications will be scored here as they arrive."}</p>
    </div>{!cards.length && <button className="btn primary" onClick={onJobs}>Create a job</button>}</header>

    <ol className="flow" aria-label="Last seven days">
      <li><strong>{week.applications}</strong><span>applied</span></li>
      <li className="auto"><strong>{week.assessed}</strong><span>scored for you</span></li>
      <li className="auto"><strong>{week.advanced}</strong><span>moved forward for you</span></li>
      <li><strong>{week.interviews}</strong><span>interviews booked</span></li>
      <li><strong>{week.hired}</strong><span>hired</span></li>
      <li className="flow-note">Last 7 days</li>
    </ol>

    <div className="today-grid">
      <section aria-labelledby="decide"><h2 id="decide">Your decisions</h2>
        {waiting.length === 0 && <p className="blank">You’re all caught up. New applications that need a person will appear here.</p>}
        <ul className="decisions">{waiting.map(card => <li key={card.application_id}>
          <Score value={card.score} size="large"/>
          <div className="decision-body">
            <button className="name" onClick={() => onOpen(card)}>{card.label}</button>
            <span className="sub">{card.role} · {card.years_experience ? `${card.years_experience} years` : "no dated experience"} · {ago(card.applied_at)} ago</span>
            <p className="tags">{card.skills.slice(0, 5).map(s => <span key={s}>{s}</span>)}{card.missing_skills.slice(0, 3).map(s => <span className="miss" key={s}>no {s}</span>)}</p>
            {card.score === null && <p className="sub">{card.summary}</p>}
            {card.next_action === "decide" && <p className="heard">Interviewed: rated <strong>{card.rating} of 5</strong>{card.interviewer_says && <>, interviewer says <strong>{card.interviewer_says === "yes" ? "hire" : "don’t hire"}</strong></>}</p>}
            {card.next_action === "scorecard" && <p className="heard">The interview is over and the scorecard is missing.</p>}
          </div>
          <div className="decision-actions">
            {card.next_action === "screen" ? <><span className={`suggest ${card.recommendation}`}>{card.recommendation === "decline" ? "Suggests decline" : card.recommendation === "advance" ? "Suggests invite" : "Too close to call"}</span>
            <div><button className="btn" disabled={busy} onClick={() => onOpen(card, true)}>Decline</button>
              <button className="btn primary" disabled={busy} onClick={() => onAdvance(card)}>Invite</button></div></>
            : <button className="btn primary" onClick={() => onOpen(card)}>{card.next_action === "decide" ? "Decide" : "Add scorecard"}</button>}
          </div>
        </li>)}</ul>
      </section>
      <aside>
        <section aria-labelledby="next"><h2 id="next">Next interviews</h2>
          {upcoming.length === 0 && <p className="blank">Interviews appear here when candidates pick a time.</p>}
          <ul className="upcoming">{upcoming.slice(0, 5).map(c => <li key={c.application_id}><button onClick={() => onOpen(c)}>
            <strong>{shortTime(c.interview_at!)}</strong><span>{c.label} · {c.role}</span><span>with {c.interviewer}</span></button></li>)}</ul>
        </section>
        <section aria-labelledby="log"><h2 id="log">What happened</h2>
          <ul className="log">{activity.events.map((e, i) => ({ e, i, text: describe(e, cards) })).filter(x => x.text).slice(0, 12)
            .map(({ e, i, text }) => <li key={i} className={e.automatic ? "auto" : ""}><span>{text}</span><time dateTime={e.at}>{ago(e.at)}</time></li>)}</ul>
          <p className="key"><i/> Done by autopilot</p>
        </section>
      </aside>
    </div>
  </>;
}
