"use client";

import { FormEvent, useState } from "react";
import { useRouter } from "next/navigation";

export default function InvitationForm({ initialToken }: { initialToken: string }) {
  const router = useRouter();
  const [token, setToken] = useState(initialToken);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function accept(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setError("");
    try {
      const response = await fetch("/api/recruiting/organizations/invitations/accept", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ token }),
      });
      const result = await response.json().catch(() => null);
      if (!response.ok) throw new Error(typeof result?.detail === "string" ? result.detail : "The invitation could not be accepted.");

      const selection = await fetch("/api/workspace/organization", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ tenant_id: result.tenant_id }),
      });
      const selectionResult = await selection.json().catch(() => null);
      if (!selection.ok) throw new Error(typeof selectionResult?.detail === "string" ? selectionResult.detail : "The organization was joined, but could not be selected.");
      router.replace("/");
      router.refresh();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "The invitation could not be accepted.");
    } finally {
      setBusy(false);
    }
  }

  return <form className="stack" onSubmit={accept}>
    <label>Invitation token<input name="token" autoComplete="off" required minLength={40} maxLength={128} value={token} onChange={event => setToken(event.target.value)} /></label>
    {error && <p className="error" role="alert">{error}</p>}
    <button className="primary-action" disabled={busy || token.length < 40}>{busy ? "Joining…" : "Accept invitation"}</button>
  </form>;
}
