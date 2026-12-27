import { cookies } from "next/headers";
import { NextRequest, NextResponse } from "next/server";
import { workspaceAccessToken } from "../../../../lib/access-token";
import { recruitingApiUrl, requireSameOrigin, tenantCookieName } from "../../../../lib/server-api";

export const dynamic = "force-dynamic";

type Organization = { tenant_id: string; slug: string; display_name: string; role: string };

async function loadOrganizations(accessToken: string): Promise<Response> {
  return fetch(recruitingApiUrl("/organizations"), {
    headers: { Authorization: `Bearer ${accessToken}`, Accept: "application/json" },
    cache: "no-store",
  });
}

export async function GET() {
  const accessToken = await workspaceAccessToken();
  if (!accessToken) return NextResponse.json({ detail: "Sign in to continue." }, { status: 401 });

  let upstream: Response;
  try {
    upstream = await loadOrganizations(accessToken);
  } catch (error) {
    console.error("Could not load organization memberships.", error);
    return NextResponse.json({ detail: "The recruiting API is unavailable." }, { status: 502 });
  }
  const body: unknown = await upstream.json().catch(() => null);
  if (!upstream.ok) return NextResponse.json(body, { status: upstream.status });
  if (!Array.isArray(body)) {
    return NextResponse.json({ detail: "The organization response was invalid." }, { status: 502 });
  }

  const organizations = body as Organization[];
  const cookieStore = await cookies();
  const currentTenantId = cookieStore.get(tenantCookieName)?.value;
  const selectedTenantId = organizations.some((organization) => organization.tenant_id === currentTenantId)
    ? currentTenantId
    : null;
  const response = NextResponse.json({ organizations, selectedTenantId }, { headers: { "Cache-Control": "no-store" } });
  if (currentTenantId && !selectedTenantId) response.cookies.delete(tenantCookieName);
  return response;
}

export async function POST(request: NextRequest) {
  if (!requireSameOrigin(request)) {
    return NextResponse.json({ detail: "Cross-origin requests are not allowed." }, { status: 403 });
  }
  const accessToken = await workspaceAccessToken();
  if (!accessToken) return NextResponse.json({ detail: "Sign in to continue." }, { status: 401 });

  let body: unknown;
  try {
    body = await request.json();
  } catch {
    return NextResponse.json({ detail: "A valid JSON request is required." }, { status: 400 });
  }
  const tenantId = typeof body === "object" && body !== null && "tenant_id" in body
    ? body.tenant_id
    : null;
  if (typeof tenantId !== "string" || !tenantId || tenantId.length > 36) {
    return NextResponse.json({ detail: "Select a valid organization." }, { status: 422 });
  }

  let upstream: Response;
  try {
    upstream = await loadOrganizations(accessToken);
  } catch (error) {
    console.error("Could not verify organization membership.", error);
    return NextResponse.json({ detail: "The recruiting API is unavailable." }, { status: 502 });
  }
  if (!upstream.ok) {
    const errorBody: unknown = await upstream.json().catch(() => null);
    return NextResponse.json(errorBody, { status: upstream.status });
  }
  const organizations: unknown = await upstream.json().catch(() => null);
  if (!Array.isArray(organizations) || !organizations.some(
    (organization) => typeof organization === "object"
      && organization !== null
      && "tenant_id" in organization
      && organization.tenant_id === tenantId,
  )) {
    return NextResponse.json({ detail: "You do not have access to that organization." }, { status: 403 });
  }

  const response = NextResponse.json({ selectedTenantId: tenantId }, { headers: { "Cache-Control": "no-store" } });
  response.cookies.set(tenantCookieName, tenantId, {
    httpOnly: true,
    secure: process.env.NODE_ENV === "production",
    sameSite: "lax",
    path: "/",
    maxAge: 60 * 60 * 24 * 30,
  });
  return response;
}
