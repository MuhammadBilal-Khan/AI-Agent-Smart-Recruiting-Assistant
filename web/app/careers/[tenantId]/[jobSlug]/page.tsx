import Link from "next/link";
import { notFound } from "next/navigation";
import { recruitingApiUrl } from "../../../../lib/server-api";
import ApplicationForm from "./application-form";

type Job = {
  tenant_id: string;
  organization_name: string;
  requisition_id: string;
  slug: string;
  title: string;
  description: string;
  department?: string | null;
  location?: string | null;
  employment_type: string;
  published_at: string;
};

type JobPageProps = { params: Promise<{ tenantId: string; jobSlug: string }> };

export default async function PublicJobPage({ params }: JobPageProps) {
  const { tenantId, jobSlug } = await params;
  if (!/^[A-Za-z0-9_-]{1,36}$/.test(tenantId) || !/^[a-z0-9-]{1,140}$/.test(jobSlug)) notFound();

  let response: Response;
  try {
    response = await fetch(
      recruitingApiUrl(`public/${encodeURIComponent(tenantId)}/jobs/${encodeURIComponent(jobSlug)}`),
      { cache: "no-store" },
    );
  } catch (error) {
    console.error("Could not load public job details.", error);
    return <main className="hq careers"><section role="alert">
      <h1>This job is temporarily unavailable</h1>
      <p>Please try again later.</p>
    </section></main>;
  }
  if (response.status === 404) notFound();
  if (!response.ok) {
    return <main className="hq careers"><section role="alert">
      <h1>This job is temporarily unavailable</h1>
      <p>Please try again later.</p>
    </section></main>;
  }
  let job: Job;
  try {
    job = await response.json() as Job;
  } catch (error) {
    console.error("Public job details were invalid.", error);
    return <main className="hq careers"><section role="alert">
      <h1>This job is temporarily unavailable</h1>
      <p>Please try again later.</p>
    </section></main>;
  }

  return <main className="hq careers">
    <Link href={`/careers/${encodeURIComponent(tenantId)}`} className="careers-back">← All open positions</Link>
    <div className="careers-detail-layout">
      <article className="careers-detail">
        <p className="sub">{job.organization_name}</p>
        <h1>{job.title}</h1>
        <p className="careers-meta">{[job.department, job.location, job.employment_type.replace(/_/g, " ")].filter(Boolean).join(" · ")}</p>
        <div className="careers-description">{job.description}</div>
      </article>
      <section className="panel careers-apply">
        <h2>Apply for this role</h2>
        <p className="sub">Your name is hidden while your resume is assessed, and a person makes any decision not to go ahead.</p>
        <ApplicationForm tenantId={tenantId} jobSlug={job.slug} />
      </section>
    </div>
  </main>;
}
