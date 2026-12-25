import { NextRequest, NextResponse } from "next/server";
import { recruitingApiUrl, requireSameOrigin } from "../../../../lib/server-api";

export const dynamic = "force-dynamic";

type RouteContext = { params: Promise<{ path: string[] }> };

async function handle(request: NextRequest, context: RouteContext) {
  const { path } = await context.params;
  if (!path.length || path.some((part) => !/^[A-Za-z0-9_-]{1,140}$/.test(part))) {
    return NextResponse.json({ detail: "Invalid careers API path." }, { status: 400 });
  }
  if (request.method === "POST" && !requireSameOrigin(request)) {
    return NextResponse.json({ detail: "Cross-origin requests are not allowed." }, { status: 403 });
  }
  if (!["GET", "POST"].includes(request.method)) {
    return NextResponse.json({ detail: "Method not allowed." }, { status: 405 });
  }

  const headers = new Headers({ Accept: "application/json" });
  const contentType = request.headers.get("content-type");
  if (contentType) headers.set("Content-Type", contentType);
  // The API rate-limits applications by this address when it trusts this server.
  const forwardedFor = request.headers.get("x-forwarded-for");
  if (forwardedFor) headers.set("X-Forwarded-For", forwardedFor);
  const init: RequestInit & { duplex?: "half" } = {
    method: request.method,
    headers,
    cache: "no-store",
    redirect: "manual",
  };
  if (request.method === "POST" && request.body) {
    init.body = request.body;
    init.duplex = "half";
  }

  let upstream: Response;
  try {
    const apiPath = ["public", ...path].map(encodeURIComponent).join("/");
    upstream = await fetch(recruitingApiUrl(apiPath), init);
  } catch (error) {
    console.error("Public careers API request failed.", error);
    return NextResponse.json({ detail: "The careers service is unavailable." }, { status: 502 });
  }

  const responseHeaders = new Headers({ "Cache-Control": "no-store" });
  const upstreamContentType = upstream.headers.get("content-type");
  if (upstreamContentType) responseHeaders.set("Content-Type", upstreamContentType);
  const retryAfter = upstream.headers.get("retry-after");
  if (retryAfter) responseHeaders.set("Retry-After", retryAfter);
  return new Response(upstream.body, {
    status: upstream.status,
    headers: responseHeaders,
  });
}

export const GET = handle;
export const POST = handle;
