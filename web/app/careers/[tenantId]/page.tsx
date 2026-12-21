import Link from "next/link";
import { notFound } from "next/navigation";
import { recruitingApiUrl } from "../../../lib/server-api";

type Job = {
  tenant_id: string;
  organization_name: string;
  slug: string;
  title: string;
  department?: string | null;
  location?: string | null;
  employment_type: string;
  published_at: string;
};

type CareersPageProps = { params: Promise<{ tenantId: string }> };

export default async function CareersPage({ params }: CareersPageProps) {
  const { tenantId } = await params;
  if (!/^[A-Za-z0-9_-]{1,36}$/.test(tenantId)) notFound();

  let jobs: Job[];
  try {
    const response = await fetch(
      recruitingApiUrl(`public/${encodeURIComponent(tenantId)}/jobs`),
      { cache: "no-store" },
    );
    if (!response.ok) {
      return <main className="careers-page"><section className="card" role="alert">
        <h1>Careers are temporarily unavailable</h1>
        <p>Please try again later.</p>
      </section></main>;
    }
    jobs = await response.json() as Job[];
  } catch (error) {
    console.error("Could not load public job listings.", error);
    return <main className="careers-page"><section className="card" role="alert">
      <h1>Careers are temporarily unavailable</h1>
      <p>Please try again later.</p>
    </section></main>;
  }

  const organizationName = jobs[0]?.organization_name ?? "Careers";
  return <main className="careers-page">
    <header className="careers-heading">
      <div className="eyebrow">CAREERS</div>
      <h1>Join {organizationName}</h1>
      <p>Explore current opportunities and apply directly.</p>
    </header>
    {jobs.length === 0 ? <section className="card" role="status">
      <h2>No open positions right now</h2>
      <p>Please check back later.</p>
    </section> : <section className="careers-list" aria-label="Open positions">
      {jobs.map(job => <article className="card careers-job" key={job.slug}>
        <div>
          <h2><Link href={`/careers/${encodeURIComponent(tenantId)}/${encodeURIComponent(job.slug)}`}>{job.title}</Link></h2>
          <p>{[job.department, job.location, job.employment_type.replace(/_/g, " ")].filter(Boolean).join(" · ")}</p>
        </div>
        <Link className="secondary careers-link" href={`/careers/${encodeURIComponent(tenantId)}/${encodeURIComponent(job.slug)}`}>View role</Link>
      </article>)}
    </section>}
  </main>;
}
