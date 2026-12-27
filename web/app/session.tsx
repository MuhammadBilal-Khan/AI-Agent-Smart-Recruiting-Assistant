"use client";

import { createContext, useContext } from "react";
import { AuthKitProvider, useAuth } from "@workos-inc/authkit-nextjs/components";

type Session = { user: { email: string } | null; loading: boolean; demo: boolean };
const SessionContext = createContext<Session>({ user: null, loading: true, demo: false });

function WorkOsSession({ children }: { children: React.ReactNode }) {
  const { user, loading } = useAuth();
  return <SessionContext value={{ user, loading, demo: false }}>{children}</SessionContext>;
}

export function SessionProvider({ demo, children }: { demo: boolean; children: React.ReactNode }) {
  if (demo) return <SessionContext value={{ user: { email: "demo@localhost" }, loading: false, demo: true }}>{children}</SessionContext>;
  return <AuthKitProvider><WorkOsSession>{children}</WorkOsSession></AuthKitProvider>;
}

export const useSession = () => useContext(SessionContext);
