"use client";

import { FormEvent, useCallback, useEffect, useState } from "react";
import { useSession } from "../session";

type Requisition = {
  requisition_id: string;
  title: string;
  description: string;
  department?: string | null;
  location?: string | null;
  employment_type: string;
  status: string;
  workflow_id?: string;
  public_slug?: string | null;
  published_at?: string | null;
};
type Application = { application_id: string; candidate_id: string; stage_key: string; status: string; created_at: string };
type Candidate = { candidate_id: string; created_at: string; application_count: number; last_applied_at: string | null };
type CandidateProfile = {
  candidate_id: string;
  created_at: string;
  identity: { name: string; email: string; phone?: string | null };
  applications: (Application & { requisition_title: string })[];
};
type Interview = { interview_id: string; interviewer: string; starts_at: string; status: string; criteria: string[] };
type Document = {
  document_id: string;
  filename: string;
  created_at: string;
  structured?: {
    skills: string[];
    years_experience: number;
    education: { line: number; excerpt: string }[];
    experience: { line: number; excerpt: string }[];
    skills_evidence: { line: number; excerpt: string }[];
    review_status: "needs_review" | "reviewed";
    quality: { text_characters: number; evidence_count: number; warnings: string[] };
    fairness: { identity_fields_excluded: boolean; protected_attributes_used: boolean; advisory_only: boolean };
  };
};
type Workflow = {
  workflow_id: string;
  key: string;
  version: number;
  stages: { key: string; label: string; outcome?: "active" | "hired" | "rejected" | "withdrawn" }[];
  transitions?: { from_key: string; to_key: string }[];
};
type Approval = { approval_id: string; status: string };
type Task = { task_id: string; title: string; due_at: string; status: string; reminded_at?: string };
type Offer = { offer_id: string; status: string };
type Communication = { communication_id: string; channel: "email" | "in_app"; subject: string; status: string; created_at: string };
type Job = { job_id: string; kind: string; status: string; attempts: number; last_error?: string };
type AutomationRule = {
  rule_id: string;
  key: string;
  version: number;
  event: string;
  condition: { to_stage: string };
  action: { type: string; title: string; due_in_hours: number };
};
type PilotFeedback = { feedback_id: string; category: string; priority: string; description: string; status: string };
type Connector = { connector_id: string; provider: string; kind: "ats" | "calendar"; external_account: string; status: string; last_sync_at?: string | null; last_error?: string | null };
type BillingPlan = { plan_id: string; name: string; price_id: string };
type BillingInvoice = { invoice_id: string; status: string; amount_due: number; amount_paid: number; currency: string; hosted_invoice_url?: string | null; invoice_pdf?: string | null; created_at: string; paid_at?: string | null };
type BillingSummary = {
  subscription: { stripe_customer_id?: string | null; stripe_subscription_id?: string | null; stripe_price_id?: string | null; status?: string | null; current_period_end?: string | null; cancel_at_period_end: boolean } | null;
  invoices: BillingInvoice[];
};
type OperationsSummary = {
  month: string;
  usage: Record<string, number>;
  analytics: {
    requisitions: Record<string, number>;
    applications: { status: Record<string, number>; stages: Record<string, number> };
    interviews: Record<string, number>;
    offers: Record<string, number>;
    jobs: Record<string, number>;
    open_feedback: number;
    audit_events: number;
  };
};
type DocumentMatch = { document_id: string; filename: string; excerpt: string };
type Scorecard = { ratings: Record<string, number>; notes: string };
type Section = "Overview" | "Requisitions" | "Candidates" | "Applications" | "Operations" | "Billing" | "Pilot feedback";
type Organization = { tenant_id: string; slug: string; display_name: string; role: string };

const iconPaths: Record<string, React.ReactNode> = {
  Overview: <><rect x="3" y="3" width="8" height="8" rx="2"/><rect x="13" y="3" width="8" height="8" rx="2"/><rect x="3" y="13" width="8" height="8" rx="2"/><rect x="13" y="13" width="8" height="8" rx="2"/></>,
  Requisitions: <><rect x="3" y="7" width="18" height="14" rx="2"/><path d="M8 7V5a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2M3 12h18"/></>,
  Applications: <><circle cx="9" cy="8" r="4"/><path d="M2.5 21v-2a6.5 6.5 0 0 1 13 0v2M16 4a4 4 0 0 1 0 8m2 3a5 5 0 0 1 3.5 5"/></>,
  Candidates: <><circle cx="9" cy="8" r="4"/><path d="M2 21v-2a7 7 0 0 1 14 0v2M16 5a4 4 0 0 1 0 7m2 3a5 5 0 0 1 4 5v1"/></>,
  Operations: <><path d="M3 18h18M6 15V9m6 6V4m6 11v-5"/></>,
  Billing: <><rect x="3" y="5" width="18" height="14" rx="2"/><path d="M3 10h18M7 15h3"/></>,
  "Pilot feedback": <><path d="M21 11a8 8 0 0 1-8 8H8l-5 3V6a3 3 0 0 1 3-3h7a8 8 0 0 1 8 8Z"/><path d="M7 9h9M7 13h6"/></>,
  Search: <><circle cx="10.5" cy="10.5" r="6.5"/><path d="m16 16 5 5"/></>,
  Arrow: <><path d="M4 12h15m-6-6 6 6-6 6"/></>,
  Check: <><circle cx="12" cy="12" r="9"/><path d="m8 12 3 3 5-6"/></>,
  Clock: <><circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/></>,
  Layers: <><path d="m12 3 9 5-9 5-9-5 9-5Zm-9 9 9 5 9-5M3 16l9 5 9-5"/></>,
};

function Icon({ name, size = 20 }: { name: string; size?: number }) {
  return <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">{iconPaths[name]}</svg>;
}

const sections: Section[] = ["Overview", "Requisitions", "Candidates", "Applications", "Operations", "Billing", "Pilot feedback"];

async function api<T>(path: string, options?: RequestInit): Promise<T> {
  const response = await fetch(`/api/recruiting${path}`, { ...options, cache: "no-store",
    headers: options?.body instanceof FormData ? options.headers : { "Content-Type": "application/json", ...options?.headers } });
  if (!response.ok) {
    const data = await response.json().catch(() => null);
    throw new Error(typeof data?.detail === "string" ? data.detail : `Request failed (${response.status})`);
  }
  if (response.status === 204) return undefined as T;
  return response.json() as Promise<T>;
}

const post = <T,>(path: string, body: unknown) => api<T>(path, { method: "POST", body: JSON.stringify(body) });

export default function Workspace() {
  const { user, loading: authLoading } = useSession();
  const [section, setSection] = useState<Section>("Overview");
  const [organizations, setOrganizations] = useState<Organization[]>([]);
  const [selectedTenantId, setSelectedTenantId] = useState("");
  const [authReady, setAuthReady] = useState(false);
  const [organizationBusy, setOrganizationBusy] = useState(false);
  const [search, setSearch] = useState("");
  const [roles, setRoles] = useState<Requisition[]>([]);
  const [workflows, setWorkflows] = useState<Workflow[]>([]);
  const [roleId, setRoleId] = useState("");
  const [applications, setApplications] = useState<Application[]>([]);
  const [candidates, setCandidates] = useState<Candidate[] | null>(null);
  const [candidateProfile, setCandidateProfile] = useState<CandidateProfile | null>(null);
  const [applicationId, setApplicationId] = useState("");
  const [interviews, setInterviews] = useState<Interview[]>([]);
  const [documents, setDocuments] = useState<Document[]>([]);
  const [approvals, setApprovals] = useState<Approval[]>([]);
  const [tasks, setTasks] = useState<Task[]>([]);
  const [offers, setOffers] = useState<Offer[]>([]);
  const [communications, setCommunications] = useState<Communication[]>([]);
  const [jobs, setJobs] = useState<Job[] | null>(null);
  const [automationRules, setAutomationRules] = useState<AutomationRule[] | null>(null);
  const [connectors, setConnectors] = useState<Connector[] | null>(null);
  const [billing, setBilling] = useState<BillingSummary | null>(null);
  const [billingPlans, setBillingPlans] = useState<BillingPlan[]>([]);
  const [usage, setUsage] = useState<Record<string, number> | null>(null);
  const [operationsSummary, setOperationsSummary] = useState<OperationsSummary | null>(null);
  const [pilotFeedback, setPilotFeedback] = useState<PilotFeedback[] | null>(null);
  const [matches, setMatches] = useState<DocumentMatch[] | null>(null);
  const [identity, setIdentity] = useState<{ name: string; email: string; phone?: string } | null>(null);
  const [scorecards, setScorecards] = useState<Record<string, Scorecard>>({});
  const [offerTerms, setOfferTerms] = useState<Record<string, string>>({});
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  const selected = applications.find(a => a.application_id === applicationId);
  const selectedRole = roles.find(r => r.requisition_id === roleId);
  const selectedWorkflow = workflows.find(w => w.workflow_id === selectedRole?.workflow_id);
  const stages = selectedWorkflow?.stages ??
    ["new", "screen", "interview", "offer"].map(key => ({ key, label: key, outcome: "active" as const }));
  const configuredTransitions = selectedWorkflow?.transitions ?? [];
  const allowedStages = selected && configuredTransitions.length
    ? stages.filter(stage => stage.key === selected.stage_key || configuredTransitions.some(
        transition => transition.from_key === selected.stage_key && transition.to_key === stage.key,
      ))
    : stages;

  const selectOrganization = async (tenantId: string) => {
    setOrganizationBusy(true);
    setError("");
    try {
      const response = await fetch("/api/workspace/organization", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ tenant_id: tenantId }),
      });
      const body = await response.json().catch(() => null);
      if (!response.ok) throw new Error(typeof body?.detail === "string" ? body.detail : "Organization selection failed.");
      setRoleId("");
      setRoles([]);
      setWorkflows([]);
      setApplications([]);
      setCandidates(null);
      setCandidateProfile(null);
      setApplicationId("");
      setInterviews([]);
      setDocuments([]);
      setApprovals([]);
      setTasks([]);
      setOffers([]);
      setCommunications([]);
      setJobs(null);
      setConnectors(null);
      setBilling(null);
      setBillingPlans([]);
      setUsage(null);
      setOperationsSummary(null);
      setPilotFeedback(null);
      setMatches(null);
      setIdentity(null);
      setScorecards({});
      setOfferTerms({});
      setSelectedTenantId(tenantId);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Organization selection failed.");
    } finally {
      setOrganizationBusy(false);
    }
  };

  const createOrganization = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    setOrganizationBusy(true);
    setError("");
    void (async () => {
      try {
        const response = await fetch("/api/recruiting/organizations", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ slug: data.get("slug"), display_name: data.get("display_name") }),
        });
        const result = await response.json().catch(() => null);
        if (!response.ok) throw new Error(typeof result?.detail === "string" ? result.detail : "Organization creation failed.");
        if (typeof result?.tenant_id !== "string" || typeof result?.display_name !== "string" || typeof result?.role !== "string") {
          throw new Error("The organization response was invalid.");
        }
        setOrganizations(current => [...current, result as Organization]);
        const selection = await fetch("/api/workspace/organization", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ tenant_id: result.tenant_id }),
        });
        const selectionResult = await selection.json().catch(() => null);
        if (!selection.ok) throw new Error(typeof selectionResult?.detail === "string" ? selectionResult.detail : "The organization was created, but could not be selected.");
        setSelectedTenantId(result.tenant_id);
      } catch (reason) {
        setError(reason instanceof Error ? reason.message : "Organization creation failed.");
      } finally {
        setOrganizationBusy(false);
      }
    })();
  };

  useEffect(() => {
    if (authLoading) return;
    if (!user) {
      setAuthReady(true);
      return;
    }
    let live = true;
    setAuthReady(false);
    fetch("/api/workspace/organization", { cache: "no-store" })
      .then(async response => {
        const body = await response.json().catch(() => null);
        if (!response.ok) throw new Error(typeof body?.detail === "string" ? body.detail : "Organization access could not be loaded.");
        if (!live) return;
        const available = body.organizations as Organization[];
        setOrganizations(available);
        if (body.selectedTenantId) setSelectedTenantId(body.selectedTenantId);
        else if (available.length === 1) await selectOrganization(available[0].tenant_id);
      })
      .catch(e => { if (live) setError(e instanceof Error ? e.message : "Organization access could not be loaded."); })
      .finally(() => { if (live) setAuthReady(true); });
    return () => { live = false; };
  }, [authLoading, user]);

  const refresh = useCallback(async () => {
    const [r, w] = await Promise.all([api<Requisition[]>("/requisitions"), api<Workflow[]>("/workflows")]);
    setRoles(r); setWorkflows(w);
  }, []);
  useEffect(() => { if (selectedTenantId) refresh().catch(e => setError(e.message)); }, [refresh, selectedTenantId]);
  useEffect(() => {
    if (!selectedTenantId || section !== "Candidates") return;
    let live = true;
    setCandidates(null);
    setCandidateProfile(null);
    api<Candidate[]>("/candidates?limit=100")
      .then(result => { if (live) setCandidates(result); })
      .catch(e => { if (live) setError(e.message); });
    return () => { live = false; };
  }, [selectedTenantId, section]);
  useEffect(() => {
    setApplications([]); setApprovals([]); setApplicationId("");
    if (roleId) { let live = true;
      Promise.all([api<Application[]>(`/requisitions/${roleId}/applications`), api<Approval[]>(`/requisitions/${roleId}/approvals`)]).then(([a, p]) => { if (live) { setApplications(a); setApprovals(p); } }).catch(e => { if (live) setError(e.message); }); return () => { live = false; }; }
  }, [roleId]);
  const loadApplications = async () => { if (roleId) setApplications(await api<Application[]>(`/requisitions/${roleId}/applications`)); };
  const loadBilling = useCallback(async () => {
    const [summary, plans] = await Promise.all([
      api<BillingSummary>("/billing"),
      api<BillingPlan[]>("/billing/plans"),
    ]);
    setBilling(summary);
    setBillingPlans(plans);
  }, []);
  useEffect(() => {
    if (!selectedTenantId || section !== "Billing") return;
    loadBilling().catch(e => setError(e.message));
  }, [selectedTenantId, section, loadBilling]);
  const loadDetails = useCallback(async () => {
    if (!applicationId || !selected) return;
    const [i, d, t, o, c] = await Promise.all([api<Interview[]>(`/applications/${applicationId}/interviews`), api<Document[]>(`/candidates/${selected.candidate_id}/documents`), api<Task[]>(`/applications/${applicationId}/tasks`), api<Offer[]>(`/applications/${applicationId}/offers`), api<Communication[]>(`/applications/${applicationId}/communications`)]);
    setInterviews(i); setDocuments(d); setTasks(t); setOffers(o); setCommunications(c);
  }, [applicationId, selected?.candidate_id]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { setInterviews([]); setDocuments([]); setTasks([]); setOffers([]); setCommunications([]); setMatches(null); setIdentity(null); setScorecards({}); setOfferTerms({}); loadDetails().catch(e => setError(e.message)); }, [loadDetails]);

  async function action(fn: () => Promise<void>, message: string) {
    setBusy(true); setError(""); setNotice("");
    try { await fn(); setNotice(message); } catch (e) { setError(e instanceof Error ? e.message : "Request failed"); }
    finally { setBusy(false); }
  }
  const form = (e: FormEvent<HTMLFormElement>) => { e.preventDefault(); return new FormData(e.currentTarget); };
  const descriptions: Record<Section, string> = {
    Overview: "A clear view of your recruiting activity.", Requisitions: "Create and manage hiring requests and pipelines.",
    Candidates: "Review candidate profiles and their application history.",
    Applications: "Review applicants, documents and interview activity.", Operations: "Monitor background jobs and workspace usage.",
    Billing: "Manage your subscription and view invoices.",
    "Pilot feedback": "Collect and review feedback from your recruiting team.",
  };
  const openRole = (id: string) => { setRoleId(id); setSection("Applications"); };
  const filteredRoles = roles.filter(r => `${r.title} ${r.department ?? ""} ${r.status}`.toLowerCase().includes(search.toLowerCase()));
  const metrics = [
    { label: "Requisitions", value: roles.length, icon: "Requisitions", tone: "indigo", note: "In this workspace" },
    { label: "Approved roles", value: roles.filter(r => r.status === "approved").length, icon: "Check", tone: "teal", note: "Ready for applications" },
    { label: "Pending approval", value: roles.filter(r => r.status === "pending_approval").length, icon: "Clock", tone: "amber", note: "Awaiting a decision" },
    { label: "Pipeline versions", value: workflows.length, icon: "Layers", tone: "violet", note: "Published workflows" },
  ];
  if (authLoading || !authReady) {
    return <main className="auth-page"><section className="card" role="status">Loading your organization access…</section></main>;
  }
  if (!user) {
    return <main className="auth-page"><section className="card auth-card">
      <div className="eyebrow">RECRUITRAG WORKSPACE</div><h1>Sign in to continue</h1>
      <p>Your recruiting workspace is available to authorized organization members.</p>
      <div className="auth-actions"><a className="primary-action" href="/login">Sign in</a><a className="secondary" href="/signup">Create account</a></div>
    </section></main>;
  }
  if (!selectedTenantId) {
    return <main className="auth-page"><section className="card auth-card">
      <div className="eyebrow">ORGANIZATION ACCESS</div>
      <h1>{organizations.length ? "Choose a workspace" : "No workspace access yet"}</h1>
      <p>{organizations.length
        ? "Choose an organization to open its recruiting workspace."
        : "Ask an organization administrator for an invitation, then open the invitation link to join."}</p>
      {error && <p className="error" role="alert">{error}</p>}
      {organizations.length > 0 && <label>Organization<select disabled={organizationBusy} defaultValue="" onChange={event => {
        if (event.target.value) void selectOrganization(event.target.value);
      }}><option value="" disabled>Select an organization</option>{organizations.map(organization =>
        <option key={organization.tenant_id} value={organization.tenant_id}>{organization.display_name} · {organization.role}</option>)}</select></label>}
      <h2>Create a workspace</h2><form className="stack" onSubmit={createOrganization}>
        <label>Organization name<input name="display_name" required minLength={2} maxLength={200}/></label>
        <label>Workspace URL slug<input name="slug" required minLength={2} maxLength={63} pattern="[a-z0-9]+(-[a-z0-9]+)*" autoComplete="off"/></label>
        <p className="muted">The verified account creating the workspace becomes its first administrator.</p>
        <button className="primary-action" disabled={organizationBusy}>Create organization</button>
      </form>
      <div className="auth-actions"><a className="secondary" href="/join">Open an invitation</a><form action="/logout" method="post"><button className="secondary">Sign out</button></form></div>
    </section></main>;
  }
  const selectedOrganization = organizations.find(organization => organization.tenant_id === selectedTenantId);
  const visibleSections = sections.filter(item => item !== "Billing" || selectedOrganization?.role === "admin");
  return <div className="app-shell">
    <aside className="sidebar"><div className="brand"><div className="brand-mark"><svg viewBox="0 0 32 32" aria-hidden="true"><path d="M5 23V9l8-4v14z" fill="#a7b8ff"/><path d="M14 27V13l8-4v14z" fill="#fff"/><path d="M23 22V8l5-3v14z" fill="#79dfc9"/></svg></div><div><strong>RecruitRAG</strong><span>Talent workspace</span></div></div>
      <a className="nav-item" href="/">← Back to hiring</a><div className="nav-label">MANAGE</div><nav aria-label="Workspace navigation">{visibleSections.map(item => <button key={item} className={`nav-item ${section === item ? "active" : ""}`} aria-current={section === item ? "page" : undefined} onClick={() => { setSection(item); setError(""); setNotice(""); }}><Icon name={item}/><span>{item}</span>{section === item && <i/>}</button>)}</nav>
     <div className="sidebar-bottom"><div className="workspace-avatar">{(selectedOrganization?.display_name ?? "RW").slice(0, 2).toUpperCase()}</div><div><strong>{selectedOrganization?.display_name ?? "Recruiting workspace"}</strong><span>{user.email}</span></div></div>
    </aside>
    <div className="app-main"><header className="topbar"><div className="breadcrumb"><span>Workspace</span><b>/</b><strong>{section}</strong></div>
      <form className="global-search" onSubmit={e => { e.preventDefault(); setSection("Requisitions"); }}><Icon name="Search" size={17}/><input aria-label="Search requisitions" placeholder="Search requisitions" value={search} onChange={e => setSearch(e.target.value)}/><button type="submit" aria-label="Search requisitions"><Icon name="Arrow" size={15}/></button></form>
      <div className="workspace-controls"><select aria-label="Current organization" value={selectedTenantId} disabled={organizationBusy} onChange={event => void selectOrganization(event.target.value)}>{organizations.map(organization => <option key={organization.tenant_id} value={organization.tenant_id}>{organization.display_name}</option>)}</select><a className="secondary" href="/settings">Settings</a><form action="/logout" method="post"><button className="secondary">Sign out</button></form></div>
    </header><main className="content">
    <div className="page-heading"><div><div className="eyebrow">RECRUITING WORKSPACE</div><h1>{section}</h1><p>{descriptions[section]}</p></div>
      {section === "Overview" && <button className="primary-action" onClick={() => setSection("Requisitions")}>Manage requisitions <Icon name="Arrow" size={17}/></button>}
    </div>
    {error && <p className="error" role="alert">{error}</p>}{notice && <p className="pill" role="status">{notice}</p>}
    {section === "Overview" && <>
      <section className="hero"><div className="hero-copy"><div className="hero-kicker"><span/> WORKSPACE OVERVIEW</div><h2>Hiring, in focus.</h2><p>Keep requisitions, applications and interview work moving from one workspace.</p><button onClick={() => setSection("Applications")}>Explore applications <Icon name="Arrow" size={17}/></button></div>
        <div className="hero-art" aria-hidden="true"><div className="orbit orbit-one"/><div className="orbit orbit-two"/><div className="orbit orbit-three"/><div className="orbit-core"><Icon name="Layers" size={32}/></div><i className="node node-one"/><i className="node node-two"/><i className="node node-three"/></div>
      </section>
      <div className="metrics">{metrics.map(m => <div className="metric" key={m.label}><div className={`metric-icon ${m.tone}`}><Icon name={m.icon}/></div><div className="metric-label">{m.label}</div><strong>{m.value}</strong><small>{m.note}</small></div>)}</div>
      <section className="card recent"><div className="card-heading"><div><h2>Recent requisitions</h2><p>Latest hiring requests in this workspace.</p></div><button className="secondary" onClick={() => setSection("Requisitions")}>View all <Icon name="Arrow" size={16}/></button></div>
        {roles.length ? <div className="table-wrap"><table><thead><tr><th>Role</th><th>Department</th><th>Status</th><th></th></tr></thead><tbody>{roles.slice(0, 6).map(r => <tr key={r.requisition_id}><td><strong>{r.title}</strong></td><td>{r.department || "—"}</td><td><span className={`status status-${r.status}`}>{r.status.replace(/_/g, " ")}</span></td><td><button className="table-link" onClick={() => openRole(r.requisition_id)}>Open <Icon name="Arrow" size={15}/></button></td></tr>)}</tbody></table></div> :
        <div className="empty-state"><div className="empty-icon"><Icon name="Requisitions" size={25}/></div><strong>No requisitions yet</strong><p>Create your first hiring request to start building your pipeline.</p><button className="secondary" onClick={() => setSection("Requisitions")}>Create requisition</button></div>}
      </section>
    </>}
    {section === "Operations" && <section className="card"><div className="row"><h2>Operations</h2><button className="secondary" disabled={busy} onClick={() => void action(async () => {
      const [j, u, r, c] = await Promise.all([
        api<Job[]>("/jobs"),
        api<{ counts: Record<string, number> }>("/usage"),
        api<AutomationRule[]>("/automation/rules"),
        api<Connector[]>("/integrations/connectors"),
      ]);
      const summary = await api<OperationsSummary>("/operations/summary");
      setJobs(j); setUsage(u.counts); setAutomationRules(r); setConnectors(c); setOperationsSummary(summary);
    }, "Operations updated.")}>Load admin overview</button></div>
      {operationsSummary && <div className="grid">
        <div className="item">
          <strong>Reporting period</strong>
          <p className="muted">{operationsSummary.month}</p>
          <p>{Object.entries(operationsSummary.usage).map(([key, value]) => `${key}: ${value}`).join(" · ")}</p>
        </div>
        <div className="item">
          <strong>Hiring funnel</strong>
          <p>{Object.entries(operationsSummary.analytics.applications.status).map(([key, value]) => `${key}: ${value}`).join(" · ") || "No applications"}</p>
          <p className="muted">Stages: {Object.entries(operationsSummary.analytics.applications.stages).map(([key, value]) => `${key}: ${value}`).join(" · ") || "None"}</p>
        </div>
        <div className="item">
          <strong>Operational health</strong>
          <p>{operationsSummary.analytics.audit_events} audit events · {operationsSummary.analytics.open_feedback} open feedback items</p>
          <p className="muted">Jobs: {Object.entries(operationsSummary.analytics.jobs).map(([key, value]) => `${key}: ${value}`).join(" · ") || "None"}</p>
          <a className="secondary" href="/api/recruiting/analytics/export" target="_blank" rel="noreferrer">Export CSV</a>
        </div>
      </div>}
      {usage && <p className="muted">This month · {Object.entries(usage).map(([k, v]) => `${k} ${v}`).join(" · ")}</p>}
      <h3>Workflow automation rules</h3>
      {automationRules?.map(rule => <div className="item row" key={rule.rule_id}>
        <strong>{rule.key} v{rule.version}</strong>
        <span className="pill">{rule.event} → {rule.condition.to_stage}</span>
        <span className="muted">{rule.action.title} · {rule.action.due_in_hours}h</span>
      </div>)}
      <form className="stack" onSubmit={e => { const f = form(e); void action(async () => {
        await post("/automation/rules", {
          key: f.get("key"),
          event: "application.stage_changed",
          to_stage: f.get("to_stage"),
          action: "create_task",
          title: f.get("title"),
          due_in_hours: Number(f.get("hours")),
        });
        setAutomationRules(await api<AutomationRule[]>("/automation/rules"));
      }, "Automation rule published."); }}>
        <label>Rule key<input name="key" required pattern="[a-z][a-z0-9_]*" /></label>
        <label>Trigger stage key<input name="to_stage" required pattern="[a-z][a-z0-9_]*" /></label>
        <label>Task title<input name="title" required maxLength={200} /></label>
        <label>Due in hours<input name="hours" type="number" min="0" max="8760" defaultValue="24" /></label>
        <button disabled={busy}>Publish rule</button>
      </form>
      <h3>Integration connectors</h3>
      {connectors?.map(connector => <div className="item row" key={connector.connector_id}>
        <strong>{connector.provider}</strong>
        <span className="pill">{connector.kind} · {connector.status}</span>
        <span className="muted">{connector.external_account}{connector.last_sync_at ? ` · synced ${new Date(connector.last_sync_at).toLocaleString()}` : ""}</span>
        {connector.status === "active" && <><button className="secondary" disabled={busy} onClick={() => void action(async () => { await post(`/integrations/connectors/${connector.connector_id}/sync`, {}); setConnectors(await api<Connector[]>("/integrations/connectors")); }, "Connector sync completed.")}>Sync</button>
        <button className="secondary" disabled={busy} onClick={() => void action(async () => { await post(`/integrations/connectors/${connector.connector_id}/disable`, {}); setConnectors(await api<Connector[]>("/integrations/connectors")); }, "Connector disabled.")}>Disable</button></>}
      </div>)}
      <form className="stack" onSubmit={e => { const f = form(e); void action(async () => {
        await post("/integrations/connectors", { provider: f.get("provider"), kind: f.get("kind"), external_account: f.get("account") });
        setConnectors(await api<Connector[]>("/integrations/connectors"));
      }, "Connector created."); }}>
        <label>Provider<input name="provider" required pattern="[a-z0-9_-]+" maxLength={100}/></label>
        <label>Kind<select name="kind"><option value="ats">ATS</option><option value="calendar">Calendar</option></select></label>
        <label>External account<input name="account" required maxLength={200}/></label>
        <button disabled={busy}>Add connector</button>
      </form>
      {jobs?.map(j => <div className="item row" key={j.job_id}><span>{j.kind}</span><span className="pill">{j.status} · {j.attempts} attempts</span>
        {j.last_error && <span className="muted">{j.last_error}</span>}
        {j.status === "failed" && <button disabled={busy} onClick={() => void action(async () => { await post(`/jobs/${j.job_id}/retry`, {}); setJobs(await api<Job[]>("/jobs")); }, "Job queued.")}>Retry</button>}</div>)}
    </section>}
    {section === "Billing" && <section className="card"><div className="row"><div><h2>Subscription</h2><p className="muted">Payments and invoices are securely managed by Stripe.</p></div><button className="secondary" disabled={busy} onClick={() => void action(loadBilling, "Billing information refreshed.")}>Refresh</button></div>
      {billing?.subscription ? <div className="item">
        <strong>{billingPlans.find(plan => plan.price_id === billing.subscription?.stripe_price_id)?.name ?? "Subscription"}</strong>
        <span className="pill">{billing.subscription.status ?? "pending"}</span>
        {billing.subscription.current_period_end && <p className="muted">Current period ends {new Date(billing.subscription.current_period_end).toLocaleDateString()}</p>}
        {billing.subscription.cancel_at_period_end && <p className="muted">Cancellation is scheduled at the end of the current period.</p>}
        {billing.subscription.stripe_customer_id && <button className="secondary" disabled={busy} onClick={() => void action(async () => {
          const portal = await post<{ portal_url: string }>("/billing/portal", {});
          window.location.assign(portal.portal_url);
        }, "Opening billing portal.")}>Manage billing</button>}
      </div> : <p className="muted">No subscription is connected to this workspace yet.</p>}
      {billingPlans.length > 0 && (!billing?.subscription?.stripe_subscription_id || ["canceled", "incomplete_expired"].includes(billing.subscription.status ?? "")) ? <form className="stack" onSubmit={e => { const f = form(e); void action(async () => {
        const session = await post<{ checkout_url: string }>("/billing/checkout", {
          price_id: f.get("price_id"),
          idempotency_key: window.crypto.randomUUID(),
        });
        window.location.assign(session.checkout_url);
      }, "Opening secure checkout."); }}>
        <label>Plan<select name="price_id" required defaultValue=""><option value="" disabled>Select a plan</option>{billingPlans.map(plan =>
          <option key={plan.price_id} value={plan.price_id}>{plan.name}</option>)}</select></label>
        <button className="primary-action" disabled={busy}>Subscribe</button>
      </form> : <p className="muted">No billing plans are configured. An administrator must configure Stripe price IDs.</p>}
      <h3>Invoices</h3>{billing?.invoices.length ? billing.invoices.map(invoice => <div className="item row" key={invoice.invoice_id}>
        <span>{new Date(invoice.created_at).toLocaleDateString()}</span>
        <span className="pill">{invoice.status}</span>
        <strong>{new Intl.NumberFormat(undefined, { style: "currency", currency: invoice.currency.toUpperCase() }).format(invoice.amount_paid / 100)}</strong>
        {invoice.hosted_invoice_url && <a className="secondary" href={invoice.hosted_invoice_url} target="_blank" rel="noreferrer">View invoice</a>}
      </div>) : <p className="muted">Invoices will appear here after Stripe sends billing updates.</p>}
    </section>}
    {section === "Pilot feedback" && <section className="card"><h2>Pilot feedback</h2><div className="grid">
      <form className="stack" onSubmit={e => { const f = form(e); void action(async () => {
        await post("/pilot/feedback", { category: f.get("category"), priority: f.get("priority"), description: f.get("description") });
        if (pilotFeedback !== null) setPilotFeedback(await api<PilotFeedback[]>("/pilot/feedback"));
      }, "Feedback submitted."); }}>
        <label>Category<select name="category"><option value="bug">Bug</option><option value="usability">Usability</option><option value="suggestion">Suggestion</option></select></label>
        <label>Priority<select name="priority"><option value="normal">Normal</option><option value="high">High</option><option value="blocker">Blocker</option></select></label>
        <label>Description<textarea name="description" maxLength={3000} required placeholder="Describe the issue without applicant details"/></label>
        <button disabled={busy}>Submit feedback</button>
      </form><div><button className="secondary" disabled={busy} onClick={() => void action(async () => {
        setPilotFeedback(await api<PilotFeedback[]>("/pilot/feedback"));
      }, "Feedback loaded.")}>Load admin review</button>
      {pilotFeedback?.map(f => <div className="item" key={f.feedback_id}><span className="pill">{f.category} · {f.priority} · {f.status}</span>
        <p>{f.description}</p>{f.status !== "resolved" && <div className="row">{["reviewed", "resolved"].map(status => <button className="secondary" key={status} disabled={busy} onClick={() => void action(async () => {
          await post(`/pilot/feedback/${f.feedback_id}/status`, { status }); setPilotFeedback(await api<PilotFeedback[]>("/pilot/feedback"));
        }, "Feedback updated.")}>{status}</button>)}</div>}</div>)}
      </div></div></section>}
    <div className="workflow-layout">{section === "Requisitions" && <><section className="card"><div className="card-heading"><div><h2>Requisitions</h2><p>Prepare, approve and publish job openings.</p></div><a className="secondary careers-link" href={`/careers/${encodeURIComponent(selectedTenantId)}`} target="_blank" rel="noreferrer">Open careers page</a></div>
      {roles.length === 0 && <p className="muted">No requisitions yet.</p>}
      {filteredRoles.map(r => <div className="item" key={r.requisition_id}><div className="row">
        <button className="secondary" onClick={() => openRole(r.requisition_id)}>{r.title}</button><span className="pill">{r.status}</span>
        {r.status === "approved" && !r.published_at && <button className="secondary" disabled={busy} onClick={() => void action(async () => {
          await post<Requisition>(`/requisitions/${r.requisition_id}/publish`, {}); await refresh();
        }, "Job published to the careers page.")}>Publish job</button>}
        {r.published_at && r.public_slug && <><a href={`/careers/${encodeURIComponent(selectedTenantId)}/${encodeURIComponent(r.public_slug)}`} target="_blank" rel="noreferrer">View public listing</a>
          <button className="secondary" disabled={busy} onClick={() => void action(async () => {
            await post<Requisition>(`/requisitions/${r.requisition_id}/unpublish`, {}); await refresh();
          }, "Job removed from the careers page.")}>Unpublish</button></>}
      </div>{r.location && <p className="muted">{r.location} · {r.employment_type?.replace(/_/g, " ")}</p>}</div>)}
      <h3>Create requisition</h3><form className="stack" onSubmit={e => { const f = form(e); void action(async () => {
        const r = await post<Requisition>("/requisitions", {
          title: f.get("title"), description: f.get("description"),
          department: f.get("department") || null, location: f.get("location") || null,
          employment_type: f.get("employment_type"), workflow_id: f.get("workflow") || null,
        });
        await refresh(); setRoleId(r.requisition_id);
      }, "Requisition created."); }}>
        <label>Title<input name="title" required maxLength={300}/></label>
        <label>Job description<textarea name="description" required minLength={20} maxLength={20000}/></label>
        <label>Department<input name="department" maxLength={200}/></label>
        <label>Location<input name="location" maxLength={200}/></label>
        <label>Employment type<select name="employment_type"><option value="full_time">Full-time</option><option value="part_time">Part-time</option><option value="contract">Contract</option><option value="temporary">Temporary</option><option value="internship">Internship</option></select></label>
        <label>Pipeline<select name="workflow"><option value="">Default</option>{workflows.map(w => <option key={w.workflow_id} value={w.workflow_id}>{w.key} v{w.version}</option>)}</select></label>
        <button disabled={busy}>Create draft</button></form>
    </section><section className="card"><h3>Publish pipeline</h3><form className="stack" onSubmit={e => { const f = form(e); void action(async () => {
        const rawStages = String(f.get("stages")).split(",").map(s => s.trim()).filter(Boolean);
        const stages = rawStages.map((raw, index) => {
          const label = raw.replace(/:(active|hired|rejected|withdrawn)$/i, "").trim();
          const explicitOutcome = raw.match(/:(active|hired|rejected|withdrawn)$/i)?.[1]?.toLowerCase();
          const normalized = label.toLowerCase();
          const outcome = explicitOutcome ?? (index === rawStages.length - 1
            ? "hired"
            : /reject|declin|withdraw/.test(normalized) ? "rejected" : "active");
          return { key: label.toLowerCase().replace(/\s+/g, "_"), label, outcome };
        });
        const transitions = stages.slice(0, -1).map((stage, index) => ({ from_key: stage.key, to_key: stages[index + 1].key }));
        await post("/workflows", { key: f.get("key"), stages, transitions }); await refresh();
      }, "Pipeline published."); }}><label>Pipeline key<input name="key" required pattern="[a-z][a-z0-9_]*"/></label><label>Stage names, comma separated<input name="stages" required/></label><small>Stages publish in order. Recruiters can move only to the next published stage.</small><button disabled={busy}>Publish version</button></form>
    </section></>}{section === "Applications" && <section className="card"><h2>Applications</h2>
      <label>Requisition<select value={roleId} onChange={e => setRoleId(e.target.value)}><option value="">Select a role</option>{roles.map(r => <option key={r.requisition_id} value={r.requisition_id}>{r.title} · {r.status}</option>)}</select></label>
      {roles.find(r => r.requisition_id === roleId)?.status === "draft" && <button disabled={busy} onClick={() => void action(async () => { await post(`/requisitions/${roleId}/submit`, {}); await refresh(); setApprovals(await api<Approval[]>(`/requisitions/${roleId}/approvals`)); }, "Submitted for approval.")}>Submit for approval</button>}
      {approvals.filter(p => p.status === "pending").map(p => <form className="stack item" key={p.approval_id} onSubmit={e => { const f = form(e); void action(async () => {
        await post(`/requisitions/${roleId}/approvals/${p.approval_id}/decision`, { decision: f.get("decision"), reason: f.get("reason") || null });
        setApprovals(await api<Approval[]>(`/requisitions/${roleId}/approvals`)); await refresh();
      }, "Approval decision recorded."); }}><label>Decision<select name="decision"><option value="approved">Approve</option><option value="rejected">Reject</option></select></label><label>Reason<input name="reason"/></label><button disabled={busy}>Record decision</button></form>)}
      {applications.map(a => <div className="item row" key={a.application_id}><button className="secondary" onClick={() => setApplicationId(a.application_id)}>{a.candidate_id.slice(0, 8)}</button><span className="pill">{a.stage_key} · {a.status}</span></div>)}
      {roles.find(r => r.requisition_id === roleId)?.status === "approved" && <><h3>Add applicant</h3><form className="stack" onSubmit={e => { const f = form(e); void action(async () => {
        await post(`/requisitions/${roleId}/applications`, { name: f.get("name"), email: f.get("email"), source: f.get("source") || null }); await loadApplications();
      }, "Application added."); }}><label>Name<input name="name" required/></label><label>Email<input name="email" type="email" required/></label><label>Source<input name="source"/></label><button disabled={busy}>Add application</button></form></>}
    </section>}{section === "Candidates" && <section className="card">
      <div className="card-heading"><div><h2>Candidates</h2><p>Profiles are deduplicated by organization and normalized email.</p></div></div>
      {candidates === null ? <p role="status">Loading candidates…</p> : candidates.length === 0
        ? <div className="empty-state"><strong>No candidates yet</strong><p>Public applications and recruiter-entered applicants will appear here.</p></div>
        : candidates.map(candidate => <div className="item row" key={candidate.candidate_id}>
          <strong>{candidate.candidate_id.slice(0, 8)}</strong>
          <span className="muted">{candidate.application_count} application{candidate.application_count === 1 ? "" : "s"}</span>
          <span className="muted">Last applied {candidate.last_applied_at ? new Date(candidate.last_applied_at).toLocaleDateString() : "—"}</span>
          <button className="secondary" disabled={busy} onClick={() => void action(async () => {
            setCandidateProfile(await api<CandidateProfile>(`/candidates/${candidate.candidate_id}`));
          }, "Candidate profile loaded.")}>View profile</button>
        </div>)}
      {candidateProfile && <div className="candidate-profile">
        <div className="card-heading"><div><h3>Candidate profile</h3><p className="muted">Contact details revealed and audited.</p></div>
          <button className="secondary" onClick={() => setCandidateProfile(null)}>Hide profile</button></div>
        <p><strong>{candidateProfile.identity.name}</strong></p>
        <p>{candidateProfile.identity.email}</p>
        {candidateProfile.identity.phone && <p>{candidateProfile.identity.phone}</p>}
        {selectedOrganization?.role === "admin" && <div className="row">
          <button className="secondary" disabled={busy} onClick={() => void action(async () => {
            const exported = await api<Record<string, unknown>>(`/candidates/${candidateProfile.candidate_id}/export`);
            const url = URL.createObjectURL(new Blob([JSON.stringify(exported, null, 2)], { type: "application/json" }));
            const link = document.createElement("a");
            link.href = url;
            link.download = `candidate-${candidateProfile.candidate_id}.json`;
            link.click();
            URL.revokeObjectURL(url);
          }, "Candidate data export downloaded.")}>Export candidate data</button>
          <button className="danger" disabled={busy} onClick={() => {
            if (!window.confirm("Permanently delete this candidate's identity, documents, interviews, feedback, messages, offers, tasks and saved screening results with the same email or phone? Active applications will be withdrawn. This cannot be undone.")) return;
            void action(async () => {
              const path = `/candidates/${candidateProfile.candidate_id}`;
              const { name_only_runs: sameName } = await api<{ name_only_runs: number }>(`${path}/screening-matches`);
              const choice = sameName && window.confirm(`${sameName} saved screening result(s) contain someone with the same name but different or missing contact details. OK deletes those resumes too. Cancel keeps them, and still deletes everything else.`) ? "erase" : "keep";
              await api<void>(`${path}${sameName ? `?name_matches=${choice}` : ""}`, { method: "DELETE" });
              setCandidateProfile(null);
              setCandidates(await api<Candidate[]>("/candidates?limit=100"));
            }, "Candidate data deleted.");
          }}>Delete candidate data</button>
        </div>}
        <h3>Application history</h3>
        {candidateProfile.applications.map(application => <div className="item row" key={application.application_id}>
          <strong>{application.requisition_title}</strong>
          <span className="pill">{application.stage_key} · {application.status}</span>
          <span className="muted">{new Date(application.created_at).toLocaleDateString()}</span>
        </div>)}
      </div>}
    </section>}</div>
    {section === "Applications" && selected && <section className="card"><h2>Application {selected.application_id.slice(0, 8)}</h2><div className="grid">
      <div><h3>Candidate contact</h3>{identity ? <><p>{identity.name}</p><p>{identity.email}</p>{identity.phone && <p>{identity.phone}</p>}
        <button className="secondary" onClick={() => setIdentity(null)}>Hide contact</button></> : <button className="secondary" disabled={busy} onClick={() => void action(async () => {
          setIdentity(await api(`/applications/${applicationId}/identity`));
        }, "Contact loaded.")}>Show contact</button>}</div>
      <div><h3>Offers</h3>{offers.map(o => <div className="item" key={o.offer_id}><span className="pill">{o.status}</span>
        <button className="secondary" disabled={busy} onClick={() => void action(async () => {
          const result = await api<{ terms: string }>(`/offers/${o.offer_id}/terms`); setOfferTerms(old => ({ ...old, [o.offer_id]: result.terms }));
        }, "Offer terms loaded.")}>View terms</button>{offerTerms[o.offer_id] && <p>{offerTerms[o.offer_id]}</p>}
        {o.status === "draft" && <button disabled={busy} onClick={() => void action(async () => { await post(`/offers/${o.offer_id}/approve`, {}); await loadDetails(); }, "Offer approved.")}>Approve</button>}
        {o.status === "approved" && ["accepted", "declined", "withdrawn"].map(status => <button key={status} className="secondary" disabled={busy} onClick={() => void action(async () => { await post(`/offers/${o.offer_id}/outcome`, { status }); await loadDetails(); }, "Outcome recorded.")}>{status}</button>)}</div>)}
        <form className="stack" onSubmit={e => { const f = form(e); void action(async () => { await post(`/applications/${applicationId}/offers`, { terms: f.get("terms") }); await loadDetails(); }, "Offer draft created."); }}><label>Offer terms<textarea name="terms" required/></label><button disabled={busy}>Draft offer</button></form></div>
      <div><h3>Candidate communications</h3>{communications.map(c => <div className="item" key={c.communication_id}><strong>{c.subject}</strong><p className="muted">{c.channel} · {c.status}</p><button className="secondary" disabled={busy} onClick={() => void action(async () => {
        const result = await api<{ body: string }>(`/communications/${c.communication_id}/body`);
        setNotice(result.body);
      }, "Communication loaded.")}>View draft</button></div>)}
        <form className="stack" onSubmit={e => { const f = form(e); void action(async () => { await post(`/applications/${applicationId}/communications`, { channel: f.get("channel"), subject: f.get("subject"), body: f.get("body") }); await loadDetails(); }, "Communication draft created."); }}>
          <label>Channel<select name="channel"><option value="email">Email</option><option value="in_app">In-app</option></select></label><label>Subject<input name="subject" required maxLength={200}/></label><label>Body<textarea name="body" required maxLength={10000}/></label><button disabled={busy}>Create draft</button>
        </form></div>
      <div><h3>Recruiter tasks</h3>{tasks.map(t => <div className="item" key={t.task_id}><strong>{t.title}</strong><p className="muted">{new Date(t.due_at).toLocaleString()} · {t.status}</p>{t.status === "open" && <button className="secondary" disabled={busy} onClick={() => void action(async () => { await post(`/tasks/${t.task_id}/status`, { status: "completed" }); await loadDetails(); }, "Task completed.")}>Complete</button>}</div>)}
      <form className="stack" onSubmit={e => { const f = form(e); void action(async () => { await post(`/applications/${applicationId}/tasks`, { title: f.get("title"), due_at: new Date(String(f.get("due"))).toISOString() }); await loadDetails(); }, "Task created."); }}><label>Task title<input name="title" required/></label><label>Due time<input name="due" type="datetime-local" required/></label><button disabled={busy}>Add task</button></form></div>
      <div><h3>Pipeline stage</h3><form className="stack" onSubmit={e => { const f = form(e); void action(async () => {
        await post(`/applications/${applicationId}/stage`, { stage_key: f.get("stage"), status: f.get("status"), reason: f.get("reason") || null }); await loadApplications();
      }, "Application updated."); }}><label>Stage<select name="stage" key={selected.application_id + selected.stage_key} defaultValue={selected.stage_key}>{allowedStages.map(s => <option key={s.key} value={s.key}>{s.label}</option>)}</select></label><label>Status<select name="status" defaultValue={selected.status}>{["active", "withdrawn", "hired", "rejected"].map(s => <option key={s}>{s}</option>)}</select></label><label>Reason<input name="reason"/></label><button disabled={busy}>Update stage</button></form></div>
      <div><h3>Documents</h3>{documents.map(d => <div className="item" key={d.document_id}>
        <a href={`/api/recruiting/documents/${d.document_id}/download`}>{d.filename}</a>
        {d.structured && <div>
          <span className="pill">{d.structured.review_status.replace("_", " ")}</span>
          <p><strong>Skills:</strong> {d.structured.skills.join(", ") || "None detected"}</p>
          <p><strong>Experience:</strong> {d.structured.years_experience} years</p>
          {d.structured.skills_evidence.slice(0, 3).map((item, index) => <p className="muted" key={index}>Line {item.line}: {item.excerpt}</p>)}
          {d.structured.quality.warnings.map(warning => <p className="muted" key={warning}>{warning}</p>)}
          <form className="stack" onSubmit={e => { const f = form(e); void action(async () => {
            await post(`/documents/${d.document_id}/extraction/review`, {
              skills: String(f.get("skills")).split(",").map(skill => skill.trim()).filter(Boolean),
              years_experience: Number(f.get("years")),
              education: d.structured?.education ?? [],
              experience: d.structured?.experience ?? [],
              note: f.get("note") || null,
            }); await loadDetails();
          }, "Extraction reviewed."); }}>
            <label>Corrected skills<input name="skills" defaultValue={d.structured.skills.join(", ")} /></label>
            <label>Corrected years<input name="years" type="number" min="0" max="80" step="0.1" defaultValue={d.structured.years_experience} /></label>
            <label>Review note<input name="note" maxLength={2000} /></label>
            <button disabled={busy} className="secondary">Mark reviewed</button>
          </form>
        </div>}
      </div>)}
      <form className="stack" onSubmit={e => { const f = form(e); void action(async () => {
        setMatches(await api<DocumentMatch[]>(`/candidates/${selected.candidate_id}/documents/search?q=${encodeURIComponent(String(f.get("query")))}`));
      }, "Search completed."); }}><label>Search saved text<input name="query" required maxLength={200}/></label><button disabled={busy}>Search documents</button></form>
      {matches?.map(m => <div className="item" key={m.document_id}><strong>{m.filename}</strong><p>{m.excerpt}</p></div>)}
      <form className="stack" onSubmit={e => { const f = form(e); void action(async () => { await api(`/candidates/${selected.candidate_id}/documents`, { method: "POST", body: f }); await loadDetails(); }, "Document uploaded."); }}>
        <label>Upload document<input name="document" type="file" accept=".pdf,.docx,.txt,.md" required/></label><button disabled={busy}>Upload</button></form></div>
      <div><h3>Interviews</h3>{interviews.map(i => <div className="item" key={i.interview_id}><strong>{i.interviewer}</strong><p className="muted">{new Date(i.starts_at).toLocaleString()} · {i.status}</p><a href={`/api/recruiting/interviews/${i.interview_id}/calendar`}>Download calendar event</a>
        {i.status === "completed" && <><button className="secondary" disabled={busy} onClick={() => void action(async () => {
          const result = await api<Scorecard>(`/interviews/${i.interview_id}/feedback`); setScorecards(old => ({ ...old, [i.interview_id]: result }));
        }, "Scorecard loaded.")}>View scorecard</button>{scorecards[i.interview_id] && <><p>{Object.entries(scorecards[i.interview_id].ratings).map(([key, value]) => `${key} ${value}/5`).join(" · ")}</p><p>{scorecards[i.interview_id].notes}</p></>}</>}
        {i.status === "scheduled" && <><button className="secondary" disabled={busy} onClick={() => void action(async () => { await post(`/interviews/${i.interview_id}/cancel`, {}); await loadDetails(); }, "Interview cancelled.")}>Cancel</button>
        <form className="stack" onSubmit={e => { const f = form(e); void action(async () => { await post(`/interviews/${i.interview_id}/reschedule`, { starts_at: new Date(String(f.get("start"))).toISOString(), ends_at: new Date(String(f.get("end"))).toISOString() }); await loadDetails(); }, "Interview rescheduled."); }}>
          <label>New start<input name="start" type="datetime-local" required/></label><label>New end<input name="end" type="datetime-local" required/></label><button className="secondary" disabled={busy}>Reschedule</button>
        </form>
        <form className="stack" onSubmit={e => { const f = form(e); void action(async () => { await post(`/interviews/${i.interview_id}/feedback`, { ratings: Object.fromEntries(i.criteria.map((c, n) => [c, Number(f.get(`rating${n}`))])), notes: f.get("notes") }); await loadDetails(); }, "Feedback saved."); }}>
          {i.criteria.map((c, n) => <label key={c}>{c}<input name={`rating${n}`} type="number" min="1" max="5" required/></label>)}<label>Notes<textarea name="notes" required/></label><button disabled={busy}>Save scorecard</button></form></>}</div>)}
      <form className="stack" onSubmit={e => { const f = form(e); void action(async () => {
        await post(`/applications/${applicationId}/interviews`, { interviewer: f.get("interviewer"), starts_at: new Date(String(f.get("start"))).toISOString(), ends_at: new Date(String(f.get("end"))).toISOString(), criteria: String(f.get("criteria")).split(",").map(s => s.trim()) }); await loadDetails();
      }, "Interview scheduled."); }}><label>Interviewer<input name="interviewer" required/></label><label>Start<input name="start" type="datetime-local" required/></label><label>End<input name="end" type="datetime-local" required/></label><label>Criteria, comma separated<input name="criteria" required/></label><button disabled={busy}>Schedule</button></form></div>
    </div></section>}
  </main></div></div>;
}
