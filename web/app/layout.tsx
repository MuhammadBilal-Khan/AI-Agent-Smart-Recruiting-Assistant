import type { Metadata } from "next";
import { AuthKitProvider } from "@workos-inc/authkit-nextjs/components";
import "./styles.css";

export const metadata: Metadata = { title: "RecruitRAG Workspace", description: "Recruiter workspace" };

export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return <html lang="en"><body><AuthKitProvider>{children}</AuthKitProvider></body></html>;
}
