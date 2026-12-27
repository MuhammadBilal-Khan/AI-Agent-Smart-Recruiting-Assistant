export const dynamic = "force-dynamic";

/** For the container's health check only; /status covers the whole service. */
export function GET() {
  return new Response("ok");
}
