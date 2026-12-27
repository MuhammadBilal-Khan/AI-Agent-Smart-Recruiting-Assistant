"use client";

import { useCallback, useEffect, useState } from "react";

/** Loads and submits the page behind a private link. */
export function usePrivateLink<T>(kind: string, tenantId: string, token: string) {
  const path = `/api/careers/${encodeURIComponent(tenantId)}/${kind}/${encodeURIComponent(token)}`;
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const request = useCallback(async (init?: RequestInit) => {
    const response = await fetch(path, { cache: "no-store", ...init });
    const body = response.status === 204 ? null : await response.json().catch(() => null);
    if (!response.ok) throw new Error(typeof body?.detail === "string" ? body.detail : "Something went wrong. Try again.");
    return body;
  }, [path]);
  const load = useCallback(async () => setData(await request()), [request]);
  useEffect(() => { load().catch(e => setError(e.message)); }, [load]);
  const send = async (body: unknown) => {
    setBusy(true); setError("");
    try {
      await request({ method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
      await load();
      return true;
    } catch (e) {
      setError(e instanceof Error ? e.message : "Something went wrong. Try again.");
      return false;
    } finally { setBusy(false); }
  };
  return { data, error, busy, send, load };
}
