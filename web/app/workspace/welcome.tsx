import { FormEvent, useState } from "react";
import type { Organization } from "../page";

/** The address part of a company name. The suffix keeps two companies with the same name apart. */
function slugFor(name: string) {
  const base = name.toLowerCase().normalize("NFKD").replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 50).replace(/-+$/, "");
  const suffix = Array.from(crypto.getRandomValues(new Uint8Array(4)), b => (b % 36).toString(36)).join("");
  return `${base || "company"}-${suffix}`;
}

async function post<T>(path: string, body: unknown): Promise<T> {
  const response = await fetch(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  const result = await response.json().catch(() => null);
  if (!response.ok) throw new Error(typeof result?.detail === "string" ? result.detail : "Something went wrong. Try again.");
  return result as T;
}

/** A new person's first screen: name the company, or pick one they already belong to. */
export function Welcome({ email, organizations, onReady }: {
  email: string; organizations: Organization[]; onReady: (chosen: Organization, created: boolean) => void;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const open = async (find: () => Promise<Organization>, created: boolean) => {
    setBusy(true); setError("");
    try {
      const chosen = await find();
      await post("/api/workspace/organization", { tenant_id: chosen.tenant_id });
      onReady(chosen, created);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Something went wrong. Try again.");
      setBusy(false);
    }
  };
  const create = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const name = String(new FormData(event.currentTarget).get("name")).trim();
    void open(() => post<Organization>("/api/recruiting/organizations", { display_name: name, slug: slugFor(name) }), true);
  };
  return <main className="hq gate">
    <h1>{organizations.length ? "Where are you hiring today?" : "What’s your company called?"}</h1>
    <p>{organizations.length ? "Pick a company, or add another one." : "Applicants see this name on your job pages and in emails."}</p>
    {error && <p className="alert" role="alert">{error}</p>}
    {organizations.length > 0 && <div className="buttons">{organizations.map(o =>
      <button key={o.tenant_id} className="btn" disabled={busy} onClick={() => void open(async () => o, false)}>{o.display_name}</button>)}</div>}
    <form className="new-company" onSubmit={create}>
      <label>Company name<input name="name" required minLength={2} maxLength={200} autoComplete="organization" autoFocus={!organizations.length}/></label>
      <button className="btn primary" disabled={busy}>{busy ? "Setting up…" : "Create workspace"}</button>
    </form>
    <p className="sub">Signed in as {email}. Joining a team that already uses RecruitRAG? Open the invitation link they sent you.</p>
    <form action="/logout" method="post"><button className="btn">Sign out</button></form>
  </main>;
}
