import { handleAuth } from "@workos-inc/authkit-nextjs";

// Without the public address, sign-in behind a proxy would return to an internal one.
export const GET = handleAuth({ baseURL: process.env.RECRUITRAG_WEB_URL || undefined });
