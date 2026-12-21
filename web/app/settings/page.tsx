"use client";

import { FormEvent, useEffect, useState } from "react";
import { useAuth } from "@workos-inc/authkit-nextjs/components";
import Link from "next/link";

type Organization = { tenant_id: string; display_name: string; role: string };
type Member = { membership_id: string; email: string | null; role: string; status: string };
type Invitation = { invitation_id: string; email: string; role: string; status: string; expires_at: string };
type Role = "admin" | "recruiter" | "hiring_manager" | "interviewer" | "viewer";

const roles: Role[] = ["admin", "recruiter", "hiring_manager", "interviewer", "viewer"];

async function api<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`/api/recruiting${path}`, {
    ...init,
    cache: "no-store",
    headers: { "Content-Type": "application/json", ...init?.headers },
  });
  const body: unknown = await response.json().catch(() => null);
  if (!response.ok) {
    const detail = typeof body === "object" && body !== null && "detail" in body && typeof body.detail === "string"
      ? body.detail
      : `Request failed (${response.status}).`;
    throw new Error(detail);
  }
  return body as T;
}

export default function OrganizationSettings() {
  const { user, loading } = useAuth();
  const [organization, setOrganization] = useState<Organization | null>(null);
  const [members, setMembers] = useState<Member[]>([]);
  const [invitations, setInvitations] = useState<Invitation[]>([]);
  const [inviteUrl, setInviteUrl] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);

  async function refresh() {
    const workspaceResponse = await fetch("/api/workspace/organization", { cache: "no-store" });
    const workspaceBody = await workspaceResponse.json().catch(() => null);
    if (!workspaceResponse.ok) throw new Error(workspaceBody?.detail ?? "Organization access could not be loaded.");
    const selected = (workspaceBody.organizations as Organization[]).find(
      item => item.tenant_id === workspaceBody.selectedTenantId,
    );
    setOrganization(selected ?? null);
    if (!selected) return;
    const [memberList, invitationList] = await Promise.all([
      api<Member[]>("/organization/members"),
      api<Invitation[]>("/organization/invitations"),
    ]);
    setMembers(memberList);
    setInvitations(invitationList);
  }

  useEffect(() => {
    if (loading || !user) return;
    refresh().catch(reason => setError(reason instanceof Error ? reason.message : "Organization settings could not be loaded."));
  }, [loading, user]);

  async function action(run: () => Promise<void>, success: string) {
    setBusy(true);
    setError("");
    setNotice("");
    try {
      await run();
      setNotice(success);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "The request could not be completed.");
    } finally {
      setBusy(false);
    }
  }

  function invite(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    void action(async () => {
      const created = await api<{ token: string }>("/organization/invitations", {
        method: "POST",
        body: JSON.stringify({ email: data.get("email"), role: data.get("role") }),
      });
      setInviteUrl(`${window.location.origin}/join?token=${encodeURIComponent(created.token)}`);
      await refresh();
    }, "Invitation created. Copy and share the invitation link securely.");
  }

  function updateMember(event: FormEvent<HTMLFormElement>, member: Member) {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    void action(async () => {
      await api(`/organization/members/${member.membership_id}`, {
        method: "PATCH",
        body: JSON.stringify({ role: data.get("role"), status: data.get("status") }),
      });
      await refresh();
    }, "Membership updated.");
  }

  function revoke(invitationId: string) {
    void action(async () => {
      await api(`/organization/invitations/${invitationId}`, { method: "DELETE" });
      await refresh();
    }, "Invitation revoked.");
  }

  if (loading) return <main className="auth-page"><section className="card" role="status">Loading your account…</section></main>;
  if (!user) return <main className="auth-page"><section className="card auth-card">
    <h1>Sign in required</h1><p>Sign in to manage organization members and invitations.</p><a className="primary-action" href="/login">Sign in</a>
  </section></main>;
  if (!organization) return <main className="auth-page"><section className="card auth-card">
    <h1>Select an organization</h1><p>Choose an organization before opening its settings.</p><Link className="primary-action" href="/">Choose workspace</Link>
  </section></main>;

  return <main className="settings-page">
    <header className="settings-heading"><div><div className="eyebrow">ORGANIZATION SETTINGS</div><h1>{organization.display_name}</h1>
      <p>Manage organization access. Membership roles are enforced by the API for every request.</p></div><Link className="secondary" href="/">Back to workspace</Link></header>
    {error && <p className="error" role="alert">{error}</p>}
    {notice && <p className="pill" role="status">{notice}</p>}
    {organization.role !== "admin" && <p className="error" role="alert">Your role does not allow member administration.</p>}
    <section className="card settings-card"><h2>Invite a member</h2>
      <p className="muted">Invitations expire after seven days and are bound to a verified email. Email delivery is not configured; share the generated link securely.</p>
      <form className="settings-invite" onSubmit={invite}>
        <label>Email address<input name="email" type="email" autoComplete="email" required maxLength={320}/></label>
        <label>Role<select name="role" defaultValue="recruiter">{roles.map(role => <option key={role} value={role}>{role.replace("_", " ")}</option>)}</select></label>
        <button disabled={busy || organization.role !== "admin"}>Create invitation</button>
      </form>
      {inviteUrl && <label className="invite-link">Invitation link<input readOnly value={inviteUrl} onFocus={event => event.currentTarget.select()}/></label>}
    </section>
    <section className="card settings-card"><h2>Members</h2>
      {members.length === 0 ? <p className="muted">No members are currently listed.</p> : members.map(member =>
        <form className="member-row" key={member.membership_id} onSubmit={event => updateMember(event, member)}>
          <div><strong>{member.email ?? "Email unavailable"}</strong><span>{member.status}</span></div>
          <label>Role<select name="role" defaultValue={member.role}>{roles.map(role => <option key={role} value={role}>{role.replace("_", " ")}</option>)}</select></label>
          <label>Status<select name="status" defaultValue={member.status}>{["active", "inactive"].map(status => <option key={status} value={status}>{status}</option>)}</select></label>
          <button className="secondary" disabled={busy || organization.role !== "admin"}>Save</button>
        </form>)}
    </section>
    <section className="card settings-card"><h2>Pending invitations</h2>
      {invitations.length === 0 ? <p className="muted">There are no pending invitations.</p> : invitations.map(invitation =>
        <div className="member-row" key={invitation.invitation_id}>
          <div><strong>{invitation.email}</strong><span>{invitation.role} · expires {new Date(invitation.expires_at).toLocaleDateString()}</span></div>
          <button className="secondary" disabled={busy || organization.role !== "admin"} onClick={() => revoke(invitation.invitation_id)}>Revoke</button>
        </div>)}
    </section>
  </main>;
}
