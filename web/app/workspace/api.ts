export type Card = {
  application_id: string; candidate_id: string; label: string; requisition_id: string; role: string;
  stage: string; status: string; applied_at: string; score: number | null;
  recommendation: "advance" | "review" | "decline" | null; outcome: "pending" | "waiting" | "advanced" | "reviewed";
  summary: string; skills: string[]; missing_skills: string[]; years_experience: number | null;
  strengths: string[]; gaps: string[]; interview_at: string | null; interviewer: string | null;
  next_action: "screen" | "scorecard" | "decide" | "answer" | null; interview_id: string | null;
  rating: number | null; interviewer_says: "yes" | "no" | null;
};
export type Job = {
  requisition_id: string; title: string; description: string; department?: string | null; location?: string | null;
  status: string; workflow_id?: string | null; public_slug?: string | null; published_at?: string | null;
};
export type Workflow = { workflow_id: string; stages: { key: string; label: string; outcome?: string }[] };
export type ActivityEvent = { type: string; automatic: boolean; at: string; details: Record<string, string | number | boolean | null> };
export type Activity = {
  week: { applications: number; assessed: number; advanced: number; interviews: number; hired: number };
  email_configured: boolean; events: ActivityEvent[];
};
export type Autopilot = {
  enabled: boolean; advance_score: number; decline_score: number; interviewer: string; timezone: string;
  weekdays: number[]; start_hour: number; end_hour: number; duration_minutes: number;
  interviewer_email: string; meeting_link: string;
};
export type Assessment = {
  summary: string; score: number | null; recommendation: string; outcome: string; assessed_at: string;
  gaps?: string[]; skills?: string[]; years_experience?: number;
  matches?: { requirement: string; kind: string; score: number; evidence: string; missing: string[] }[];
};
export type Interview = { interview_id: string; interviewer: string; criteria: string[]; starts_at: string; status: string };
export type Feedback = { ratings: Record<string, number>; notes: string; recommendation: "yes" | "no" | null };
export type Message = { communication_id: string; subject: string; status: string; created_at: string };

export async function api<T>(path: string, method = "GET", body?: unknown): Promise<T> {
  const response = await fetch(`/api/recruiting${path}`, {
    method, cache: "no-store",
    headers: body === undefined ? undefined : { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (!response.ok) {
    const data = await response.json().catch(() => null);
    throw new Error(typeof data?.detail === "string" ? data.detail : `The request failed (${response.status}). Try again.`);
  }
  return response.status === 204 ? undefined as T : response.json() as Promise<T>;
}

const STAGE_LABELS: Record<string, string> = { new: "Applied", screen: "Invited", interview: "Interview", offer: "Offer" };
export const stageLabel = (key: string, workflows: Workflow[] = []) => STAGE_LABELS[key]
  ?? workflows.flatMap(w => w.stages).find(s => s.key === key)?.label ?? key.replace(/_/g, " ");

export const shortTime = (iso: string) => new Date(iso).toLocaleString(undefined,
  { weekday: "short", day: "numeric", month: "short", hour: "numeric", minute: "2-digit" });

/** Waiting on someone in the organization, rather than on the candidate. */
export const needsYou = (card: Card) => card.next_action !== null && card.next_action !== "answer";

export function ago(iso: string): string {
  const minutes = Math.max(0, Math.round((Date.now() - new Date(iso).getTime()) / 60000));
  if (minutes < 1) return "now";
  if (minutes < 60) return `${minutes}m`;
  return minutes < 1440 ? `${Math.round(minutes / 60)}h` : `${Math.round(minutes / 1440)}d`;
}
