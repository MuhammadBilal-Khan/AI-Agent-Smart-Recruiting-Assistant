"use client";

import { FormEvent, useState } from "react";

type ApplicationFormProps = { tenantId: string; jobSlug: string };

export default function ApplicationForm({ tenantId, jobSlug }: ApplicationFormProps) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [reference, setReference] = useState("");
  const [duplicate, setDuplicate] = useState(false);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    setBusy(true);
    setError("");
    try {
      const response = await fetch(
        `/api/careers/${encodeURIComponent(tenantId)}/jobs/${encodeURIComponent(jobSlug)}/applications`,
        { method: "POST", body: new FormData(form) },
      );
      const result = await response.json().catch(() => null);
      if (!response.ok) {
        throw new Error(typeof result?.detail === "string" ? result.detail : "Your application could not be submitted.");
      }
      if (typeof result?.application_id !== "string") {
        throw new Error("The application service returned an invalid confirmation.");
      }
      setReference(result.application_id);
      setDuplicate(result?.duplicate === true);
      form.reset();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Your application could not be submitted.");
    } finally {
      setBusy(false);
    }
  }

  if (reference) {
    return <div className="careers-confirmation" role="status">
      <h3>{duplicate ? "Application already received" : "Application received"}</h3>
      <p>{duplicate
        ? "This email already has an application for this role. Your existing application remains unchanged."
        : "Thank you. Your application has been recorded."}</p>
      <p>Reference: <code>{reference}</code></p>
      <p>This confirmation is shown here; email delivery is not configured.</p>
    </div>;
  }

  return <form className="stack careers-form" method="post" onSubmit={submit}>
    {error && <p className="error" role="alert">{error}</p>}
    <label>Name<input name="name" autoComplete="name" maxLength={200} required/></label>
    <label>Email<input name="email" type="email" autoComplete="email" maxLength={320} required/></label>
    <label>Phone (optional)<input name="phone" type="tel" autoComplete="tel" maxLength={40}/></label>
    <label>Resume<input name="resume" type="file" accept=".pdf,.docx,.txt,.md" required/></label>
    <label className="careers-consent">
      <input name="consent" type="checkbox" value="true" required/>
      <span>By applying, you agree that the hiring organization may use your contact details and resume to assess this application. Do not include sensitive personal information unrelated to the role. This basic notice is not a jurisdiction-specific privacy assessment.</span>
    </label>
    <button disabled={busy}>{busy ? "Submitting…" : "Submit application"}</button>
  </form>;
}
