import { authkitProxy } from "@workos-inc/authkit-nextjs";
import { NextRequest, NextResponse } from "next/server";
import { localDemo } from "./lib/local-demo";

/** The demo has no sign-in, so it only answers on this computer. */
function demoProxy(request: NextRequest) {
  const host = (request.headers.get("host") ?? "").replace(/:\d+$/, "");
  return ["localhost", "127.0.0.1"].includes(host)
    ? NextResponse.next()
    : new NextResponse("The local demo is only available on this computer.", { status: 403 });
}

export default localDemo ? demoProxy : authkitProxy();

export const config = {
  matcher: ["/((?!_next/static|_next/image|favicon.ico|auth/callback|healthz).*)"],
};
