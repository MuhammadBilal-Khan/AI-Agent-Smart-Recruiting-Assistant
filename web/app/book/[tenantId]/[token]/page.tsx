"use client";

import { use, useState } from "react";
import { usePrivateLink } from "../../../private-link";

type Booking = {
  organization: string; role: string; duration_minutes: number; booked_at: string | null;
  can_change: boolean; meeting_link: string; slots: string[];
};

const day = (iso: string) => new Date(iso).toLocaleDateString(undefined, { weekday: "long", day: "numeric", month: "long" });
const time = (iso: string) => new Date(iso).toLocaleTimeString(undefined, { hour: "numeric", minute: "2-digit" });

export default function BookingPage({ params }: { params: Promise<{ tenantId: string; token: string }> }) {
  const { tenantId, token } = use(params);
  const { data: booking, error, busy, send, load } = usePrivateLink<Booking>("booking", tenantId, token);
  const [picked, setPicked] = useState("");
  const [changing, setChanging] = useState(false);
  const confirm = async () => {
    const booked = await send({ starts_at: picked });
    setPicked("");
    if (booked) setChanging(false); else await load().catch(() => undefined);
  };
  const days = new Map<string, string[]>();
  for (const slot of booking?.slots ?? []) days.set(day(slot), [...(days.get(day(slot)) ?? []), slot]);
  return <main className="hq booking">
    {error && <p className="alert" role="alert">{error}</p>}
    {!booking && !error && <p>Loading times…</p>}
    {booking && (booking.booked_at && !changing ? <><p className="sub">{booking.organization}</p><h1>You’re booked in.</h1>
      <p className="when">{day(booking.booked_at)} at {time(booking.booked_at)}</p>
      <p>Your {booking.duration_minutes}-minute interview for {booking.role}. {booking.meeting_link ? "Join from the link below when it’s time." : `${booking.organization} will contact you with how to join.`}</p>
      <div className="buttons">{booking.meeting_link && <a className="btn primary" href={booking.meeting_link} rel="noreferrer">Meeting link</a>}
        {booking.can_change && <button className="btn" onClick={() => setChanging(true)}>Change the time</button>}</div></>
    : <><p className="sub">{booking.organization}</p><h1>{changing ? "Pick a new time" : `Pick a time to talk about ${booking.role}`}</h1>
      <p>{booking.duration_minutes} minutes. Times are shown in your time zone ({Intl.DateTimeFormat().resolvedOptions().timeZone}).</p>
      {changing && booking.booked_at && <p>You keep {day(booking.booked_at)} at {time(booking.booked_at)} until you confirm another. <button className="link" onClick={() => { setChanging(false); setPicked(""); }}>Keep it</button></p>}
      {days.size === 0 && <p className="blank">No times are free right now. Please check back tomorrow.</p>}
      <div className="slot-days">{[...days].map(([name, slots]) => <section key={name}><h2>{name}</h2><div>{slots.map(s => <button key={s} aria-pressed={picked === s} onClick={() => setPicked(s)}>{time(s)}</button>)}</div></section>)}</div>
      {picked && <div className="slot-confirm"><span>{day(picked)}, {time(picked)}</span><button className="btn primary" disabled={busy} onClick={() => void confirm()}>Confirm interview</button></div>}
    </>)}
  </main>;
}
