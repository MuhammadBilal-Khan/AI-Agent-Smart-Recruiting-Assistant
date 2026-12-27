import "server-only";

import { withAuth } from "@workos-inc/authkit-nextjs";
import { localDemo } from "./local-demo";

/** The API ignores this value in local development, and rejects it everywhere else. */
export async function workspaceAccessToken(): Promise<string | undefined> {
  if (localDemo) return "local-demo";
  return (await withAuth()).accessToken;
}
