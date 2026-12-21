import { signOut } from "@workos-inc/authkit-nextjs";
import { NextRequest, NextResponse } from "next/server";
import { requireSameOrigin } from "../../lib/server-api";

export async function POST(request: NextRequest) {
  if (!requireSameOrigin(request)) {
    return NextResponse.json({ detail: "Cross-origin requests are not allowed." }, { status: 403 });
  }
  const redirectUri = process.env.NEXT_PUBLIC_WORKOS_REDIRECT_URI ?? request.url;
  await signOut({ returnTo: new URL("/", redirectUri).toString() });
}
