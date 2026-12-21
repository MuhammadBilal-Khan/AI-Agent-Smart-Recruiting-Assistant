import { getSignInUrl } from "@workos-inc/authkit-nextjs";
import { NextRequest, NextResponse } from "next/server";
import { safeAuthReturnPath } from "../../lib/auth-return-path";

export async function GET(request: NextRequest) {
  const returnTo = safeAuthReturnPath(request.nextUrl.searchParams.get("returnTo"));
  const signInUrl = await getSignInUrl({ returnTo });
  return NextResponse.redirect(signInUrl);
}
