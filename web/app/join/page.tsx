import { withAuth } from "@workos-inc/authkit-nextjs";
import Link from "next/link";
import InvitationForm from "./invitation-form";

export const dynamic = "force-dynamic";

type JoinPageProps = { searchParams: Promise<{ token?: string | string[] }> };

export default async function JoinPage({ searchParams }: JoinPageProps) {
  const params = await searchParams;
  const token = typeof params.token === "string" && /^[A-Za-z0-9_-]{40,128}$/.test(params.token)
    ? params.token
    : "";
  const { user } = await withAuth();

  if (!user) {
    const returnTo = token ? `/join?token=${encodeURIComponent(token)}` : "/join";
    return <main className="auth-page"><section className="card auth-card">
      <div className="eyebrow">ORGANIZATION INVITATION</div><h1>Sign in to join</h1>
      <p>Sign in with the email address that received this invitation. Your verified email must match the invitation.</p>
      <div className="auth-actions"><a className="primary-action" href={`/login?returnTo=${encodeURIComponent(returnTo)}`}>Sign in</a>
        <a className="secondary" href={`/signup?returnTo=${encodeURIComponent(returnTo)}`}>Create account</a></div>
    </section></main>;
  }

  return <main className="auth-page"><section className="card auth-card">
    <div className="eyebrow">ORGANIZATION INVITATION</div><h1>Join an organization</h1>
    <p>Signed in as {user.email}. The invitation can only be used by the account whose verified email matches it.</p>
    <InvitationForm initialToken={token} />
    <Link className="secondary" href="/">Back to workspace</Link>
  </section></main>;
}
