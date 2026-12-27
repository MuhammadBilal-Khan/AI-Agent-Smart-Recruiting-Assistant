/** Opens the workspace without WorkOS. Never true in a production build. */
export const localDemo = process.env.NODE_ENV === "development" && process.env.RECRUITRAG_LOCAL_DEMO === "true";
