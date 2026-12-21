import { getSignUpUrl } from "@workos-inc/authkit-nextjs";
import { NextRequest, NextResponse } from "next/server";
import { safeAuthReturnPath } from "../../lib/auth-return-path";

export async function GET(request: NextRequest) {
  const returnTo = safeAuthReturnPath(request.nextUrl.searchParams.get("returnTo"));
  const signUpUrl = await getSignUpUrl({ returnTo });
  return NextResponse.redirect(signUpUrl);
}
