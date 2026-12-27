import type { Metadata } from "next";
import { localDemo } from "../lib/local-demo";
import { SessionProvider } from "./session";
import "./styles.css";
import "./product.css";

export const metadata: Metadata = { title: "RecruitRAG", description: "Hiring that runs itself, with people making the calls." };

export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return <html lang="en"><body><SessionProvider demo={localDemo}>{children}</SessionProvider></body></html>;
}
