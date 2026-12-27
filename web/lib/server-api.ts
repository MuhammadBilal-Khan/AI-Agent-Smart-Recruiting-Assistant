import "server-only";

import { NextRequest } from "next/server";

export const tenantCookieName = "recruitrag_tenant";

export function recruitingApiUrl(path: string): URL {
  const configuredUrl = process.env.RECRUITING_API_URL ?? "http://127.0.0.1:8000";
  let baseUrl: URL;
  try {
    baseUrl = new URL(configuredUrl);
  } catch (error) {
    throw new Error("RECRUITING_API_URL must be an absolute HTTP(S) URL.", { cause: error });
  }
  if (!["http:", "https:"].includes(baseUrl.protocol) || baseUrl.username || baseUrl.password) {
    throw new Error("RECRUITING_API_URL must use HTTP(S) and must not contain credentials.");
  }
  return new URL(path.replace(/^\/+/, ""), `${baseUrl.toString().replace(/\/+$/, "")}/`);
}

export function requireSameOrigin(request: NextRequest): boolean {
  const origin = request.headers.get("origin");
  // Behind the HTTPS proxy, Next.js sees its own internal address instead of the public one.
  const publicUrl = process.env.RECRUITRAG_WEB_URL;
  return origin !== null && origin === (publicUrl ? new URL(publicUrl).origin : request.nextUrl.origin);
}
