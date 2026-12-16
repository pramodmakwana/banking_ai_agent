"use server";

import { refresh } from "next/cache";
import { cookies } from "next/headers";
import { redirect } from "next/navigation";
import { API_URL, ApiError, SESSION_COOKIE, USER_COOKIE, apiSend, type EvalRun, type Run, type User } from "@/lib/api";

export type FormState = { error?: string; ok?: string } | undefined;

function message(e: unknown): string {
  if (e instanceof ApiError) return e.message;
  return "Something went wrong. Is the API running?";
}

function rethrowRedirect(e: unknown) {
  if (e && typeof e === "object" && "digest" in e) throw e;
}

export async function login(_: FormState, form: FormData): Promise<FormState> {
  const res = await fetch(`${API_URL}/api/v1/auth/login`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ email: form.get("email"), password: form.get("password") }),
    cache: "no-store",
  }).catch(() => null);
  if (!res) return { error: "Cannot reach the API." };
  if (!res.ok) return { error: "Wrong email or password." };
  const body = (await res.json()) as { token: string; user: User };
  const jar = await cookies();
  const secure = process.env.NODE_ENV === "production" && process.env.COOKIE_SECURE !== "false";
  const opts = { httpOnly: true, sameSite: "lax" as const, secure, path: "/", maxAge: 12 * 3600 };
  jar.set(SESSION_COOKIE, body.token, opts);
  jar.set(USER_COOKIE, JSON.stringify({ name: body.user.display_name, role: body.user.role }), opts);
  redirect("/cases");
}

export async function logout() {
  const jar = await cookies();
  jar.delete(SESSION_COOKIE);
  jar.delete(USER_COOKIE);
  redirect("/login");
}

export async function startRun(caseId: string, _: FormState, form: FormData): Promise<FormState> {
  const mode = String(form.get("mode") ?? "");
  const config = mode ? { extraction_method: mode, assess_method: mode, propose_method: mode, analytics_method: mode === "llm" ? "llm" : "rules", critic_method: mode === "llm" ? "llm" : "rules" } : {};
  try {
    const run = await apiSend<Run>(`/api/v1/cases/${caseId}/runs`, "POST", { config });
    refresh();
    return { ok: `Run finished: ${run.status.replaceAll("_", " ")}` };
  } catch (e) {
    rethrowRedirect(e);
    return { error: message(e) };
  }
}

export async function decideAction(actionId: string, decision: "approve" | "reject" | "escalate", _: FormState, form: FormData): Promise<FormState> {
  try {
    await apiSend(`/api/v1/actions/${actionId}/${decision}`, "POST", { reason: form.get("reason") || null });
    refresh();
    return { ok: "Saved" };
  } catch (e) {
    rethrowRedirect(e);
    return { error: message(e) };
  }
}

export async function editAction(actionId: string, _: FormState, form: FormData): Promise<FormState> {
  let args: unknown;
  try {
    args = JSON.parse(String(form.get("arguments") ?? "{}"));
  } catch {
    return { error: "Arguments must be valid JSON." };
  }
  try {
    await apiSend(`/api/v1/actions/${actionId}`, "PATCH", { arguments: args });
    refresh();
    return { ok: "Updated. Approvals start again." };
  } catch (e) {
    rethrowRedirect(e);
    return { error: message(e) };
  }
}

export async function sendFeedback(caseId: string, original: string, _: FormState, form: FormData): Promise<FormState> {
  try {
    await apiSend(`/api/v1/cases/${caseId}/feedback`, "POST", {
      target: "decision",
      path: "recommendation.decision",
      original_value: original,
      corrected_value: form.get("corrected"),
      comment: form.get("comment") || null,
    });
    return { ok: "Thanks. Your correction is saved as a golden-case candidate." };
  } catch (e) {
    rethrowRedirect(e);
    return { error: message(e) };
  }
}

export async function replayRun(runId: string, _: FormState, form: FormData): Promise<FormState> {
  const config: Record<string, unknown> = {};
  const mode = String(form.get("mode") ?? "");
  if (mode) Object.assign(config, { assess_method: mode, propose_method: mode, critic_method: mode === "llm" ? "llm" : "rules" });
  const target = String(form.get("target") ?? "").trim();
  if (target) config.targets = { assess: target, propose: target, judge: target };
  let run: Run;
  try {
    run = await apiSend<Run>(`/api/v1/runs/${runId}/replay`, "POST", { from_node: form.get("from_node"), config });
  } catch (e) {
    rethrowRedirect(e);
    return { error: message(e) };
  }
  redirect(`/runs/${run.id}`);
}

export async function startEval(_: FormState, form: FormData): Promise<FormState> {
  let run: EvalRun;
  try {
    run = await apiSend<EvalRun>(`/api/v1/evals/runs`, "POST", { config: form.get("config") });
  } catch (e) {
    rethrowRedirect(e);
    return { error: message(e) };
  }
  redirect(`/studio/runs/${run.id}`);
}

export async function createCase(_: FormState, form: FormData): Promise<FormState> {
  const application = {
    full_name: form.get("full_name"),
    date_of_birth: form.get("date_of_birth"),
    address: form.get("address"),
    nationality: form.get("nationality") || "Fictland",
  } as Record<string, unknown>;
  for (const key of ["declared_annual_income", "expected_monthly_deposits", "company_name", "company_number"]) {
    const value = String(form.get(key) ?? "").trim();
    if (value) application[key] = value;
  }
  const owners = String(form.get("owners") ?? "")
    .split("\n")
    .map((line) => line.split(",").map((part) => part.trim()))
    .filter((parts) => parts[0])
    .map(([full_name, date_of_birth, ownership_percent]) => ({ full_name, date_of_birth: date_of_birth || null, ownership_percent: ownership_percent || null }));
  if (owners.length) application.owners = owners;
  let id: string;
  try {
    const created = await apiSend<{ id: string }>(`/api/v1/cases`, "POST", {
      reference: String(form.get("reference") || "").trim() || `NB-${Date.now().toString().slice(-6)}`,
      case_type: form.get("case_type"),
      customer_ref: form.get("customer_ref") || null,
      application_date: form.get("application_date") || null,
      application,
    });
    id = created.id;
    for (const file of form.getAll("files")) {
      if (file instanceof File && file.size > 0) {
        const body = new FormData();
        body.append("file", file, file.name);
        await apiSend(`/api/v1/cases/${id}/documents`, "POST", body);
      }
    }
  } catch (e) {
    rethrowRedirect(e);
    return { error: message(e) };
  }
  redirect(`/cases/${id}`);
}
