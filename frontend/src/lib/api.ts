export const API_URL = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";

export type CaseSummary = {
  id: string;
  reference: string;
  case_type: string;
  status: string;
  risk_rating: string | null;
  customer_ref: string | null;
  application_date: string | null;
  created_at: string;
  updated_at: string;
};

export type StageTarget = { stage: string; provider: string; model: string };

/** Fetch JSON from the backend. Returns null when the API is unreachable so pages still render. */
export async function apiGet<T>(path: string): Promise<T | null> {
  try {
    const res = await fetch(`${API_URL}${path}`, { cache: "no-store" });
    if (!res.ok) return null;
    return (await res.json()) as T;
  } catch {
    return null;
  }
}
