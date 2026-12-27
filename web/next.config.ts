import type { NextConfig } from "next";

// A separate folder lets the local demo run beside another dev server.
const config: NextConfig = { distDir: process.env.NEXT_DIST_DIR || ".next" };

export default config;
