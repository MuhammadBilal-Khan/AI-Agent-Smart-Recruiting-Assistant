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
        : "Thank you. If it’s a match, you’ll be invited to pick an interview time."}</p>
      <p>Reference: <code>{reference}</code></p>
    </div>;
  }

  return <form className="careers-form" method="post" onSubmit={submit}>
    {error && <p className="error" role="alert">{error}</p>}
    <label>Name<input name="name" autoComplete="name" maxLength={200} required/></label>
    <label>Email<input name="email" type="email" autoComplete="email" maxLength={320} required/></label>
    <label>Phone (optional)<input name="phone" type="tel" autoComplete="tel" maxLength={40}/></label>
    <label>Resume (PDF, Word, or text)<input name="resume" type="file" accept=".pdf,.docx,.txt,.md" required/></label>
    <label className="careers-consent">
      <input name="consent" type="checkbox" value="true" required/>
      <span>By applying, you agree that the hiring organization may use your details and resume to assess you for this role. Software compares your resume with the job’s requirements to help them. Please leave out sensitive personal information.</span>
    </label>
    <button className="btn primary" disabled={busy}>{busy ? "Submitting…" : "Submit application"}</button>
  </form>;
}
