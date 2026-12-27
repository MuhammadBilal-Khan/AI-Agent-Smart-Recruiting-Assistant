import { cookies } from "next/headers";
import { NextRequest, NextResponse } from "next/server";
import { workspaceAccessToken } from "../../../../lib/access-token";
import { recruitingApiUrl, requireSameOrigin, tenantCookieName } from "../../../../lib/server-api";

export const dynamic = "force-dynamic";

async function proxyRecruitingRequest(request: NextRequest, path: string[]) {
  if (!["GET", "HEAD"].includes(request.method) && !requireSameOrigin(request)) {
    return NextResponse.json({ detail: "Cross-origin requests are not allowed." }, { status: 403 });
  }
  if (path.some((part) => !part || part === "." || part === ".." || part.includes("/") || part.includes("\\"))) {
    return NextResponse.json({ detail: "Invalid API path." }, { status: 400 });
  }

  const accessToken = await workspaceAccessToken();
  if (!accessToken) {
    return NextResponse.json({ detail: "Sign in to continue." }, { status: 401 });
  }

  const cookieStore = await cookies();
  const tenantId = cookieStore.get(tenantCookieName)?.value;
  const headers = new Headers();
  headers.set("Authorization", `Bearer ${accessToken}`);
  headers.set("Accept", request.headers.get("accept") ?? "application/json");
  for (const headerName of ["content-type", "range", "if-none-match"]) {
    const value = request.headers.get(headerName);
    if (value) headers.set(headerName, value);
  }
  if (tenantId) headers.set("X-Tenant-ID", tenantId);

  const apiPath = path.map((part) => encodeURIComponent(part)).join("/");
  let upstreamUrl: URL;
  try {
    upstreamUrl = recruitingApiUrl(`${apiPath}${request.nextUrl.search}`);
  } catch (error) {
    console.error("Invalid recruiting API configuration.", error);
    return NextResponse.json({ detail: "The recruiting API is not configured correctly." }, { status: 503 });
  }

  const init: RequestInit & { duplex?: "half" } = {
    method: request.method,
    headers,
    cache: "no-store",
    redirect: "manual",
  };
  if (!["GET", "HEAD"].includes(request.method) && request.body) {
    init.body = request.body;
    init.duplex = "half";
  }

  let upstream: Response;
  try {
    upstream = await fetch(upstreamUrl, init);
  } catch (error) {
    console.error("Recruiting API request failed.", error);
    return NextResponse.json({ detail: "The recruiting API is unavailable." }, { status: 502 });
  }

  const responseHeaders = new Headers({ "Cache-Control": "no-store" });
  for (const headerName of ["content-type", "content-disposition", "content-range", "accept-ranges", "etag"]) {
    const value = upstream.headers.get(headerName);
    if (value) responseHeaders.set(headerName, value);
  }
  return new Response(upstream.body, {
    status: upstream.status,
    headers: responseHeaders,
  });
}

type RouteContext = { params: Promise<{ path: string[] }> };

async function handle(request: NextRequest, context: RouteContext) {
  const { path } = await context.params;
  return proxyRecruitingRequest(request, path);
}

export const GET = handle;
export const HEAD = handle;
export const POST = handle;
export const PUT = handle;
export const PATCH = handle;
export const DELETE = handle;
