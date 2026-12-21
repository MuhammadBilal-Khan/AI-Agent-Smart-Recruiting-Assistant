export function safeAuthReturnPath(value: string | null): string {
  if (!value) return "/";
  try {
    const url = new URL(value, "https://recruitrag.invalid");
    const token = url.searchParams.get("token");
    if (
      url.origin === "https://recruitrag.invalid"
      && url.pathname === "/join"
      && token
      && /^[A-Za-z0-9_-]{40,128}$/.test(token)
      && [...url.searchParams.keys()].every((key) => key === "token")
    ) {
      return `${url.pathname}?token=${encodeURIComponent(token)}`;
    }
  } catch {
    return "/";
  }
  return "/";
}
