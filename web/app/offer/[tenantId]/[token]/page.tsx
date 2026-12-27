"use client";

import { use, useState } from "react";
import { usePrivateLink } from "../../../private-link";

type Offer = { organization: string; role: string; status: "approved" | "accepted" | "declined"; candidate: string; terms: string; expires_at: string };

export default function OfferPage({ params }: { params: Promise<{ tenantId: string; token: string }> }) {
  const { tenantId, token } = use(params);
  const { data: offer, error, busy, send } = usePrivateLink<Offer>("offer", tenantId, token);
  const [answer, setAnswer] = useState<"accept" | "decline" | "">("");
  const first = offer?.candidate.split(" ")[0];
  return <main className="hq booking">
    {error && <p className="alert" role="alert">{error}</p>}
    {!offer && !error && <p>Loading your offer…</p>}
    {offer && <><p className="sub">{offer.organization}</p>
      <h1>{offer.status === "accepted" ? `Welcome aboard${first ? `, ${first}` : ""}.` : offer.status === "declined" ? "You declined this offer." : `${first ? `${first}, we’d` : "We’d"} like you to join us.`}</h1>
      <p>{offer.status === "accepted" ? `${offer.organization} knows you’ve accepted, and will contact you about your contract and first day.`
        : offer.status === "declined" ? `Thank you for letting ${offer.organization} know.` : `An offer for the role of ${offer.role}.`}</p>
      {offer.status !== "declined" && <section className="letter"><h2>{offer.role}</h2><pre>{offer.terms}</pre></section>}
      {offer.status === "approved" && (answer ? <div className="slot-confirm"><span>{answer === "accept" ? "Accept this offer?" : "Decline this offer? This can’t be undone here."}</span>
          <div className="buttons"><button className="btn" onClick={() => setAnswer("")}>Back</button><button className="btn primary" disabled={busy} onClick={() => void send({ accept: answer === "accept" }).then(() => setAnswer(""))}>{answer === "accept" ? "Yes, accept" : "Yes, decline"}</button></div></div>
        : <><div className="buttons"><button className="btn primary" onClick={() => setAnswer("accept")}>Accept offer</button><button className="btn" onClick={() => setAnswer("decline")}>Decline</button></div>
          <p className="sub">Please answer by {new Date(offer.expires_at).toLocaleDateString(undefined, { day: "numeric", month: "long" })}. Accepting tells {offer.organization} your decision; it does not replace a signed contract.</p></>)}
    </>}
  </main>;
}
