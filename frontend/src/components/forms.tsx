"use client";

import { useActionState, useState } from "react";
import type { FormState } from "@/app/actions";

type Action = (state: FormState, form: FormData) => Promise<FormState>;

function Status({ state, pending }: { state: FormState; pending?: boolean }) {
  if (pending) return <span className="text-xs text-slate-500">Working…</span>;
  if (state?.error) return <span className="text-xs text-red-700">{state.error}</span>;
  if (state?.ok) return <span className="text-xs text-emerald-700">{state.ok}</span>;
  return null;
}

const button = "rounded px-3 py-1.5 text-sm font-medium disabled:opacity-50";
const input = "w-full rounded border border-slate-300 px-3 py-2 text-sm";

export function LoginForm({ action }: { action: Action }) {
  const [state, formAction, pending] = useActionState(action, undefined);
  return (
    <form action={formAction} className="space-y-3">
      <input name="email" type="email" required placeholder="Email" defaultValue="analyst@northbridge.example" className={input} />
      <input name="password" type="password" required placeholder="Password" className={input} />
      <button disabled={pending} className={`${button} w-full bg-slate-900 text-white`}>
        Sign in
      </button>
      <Status state={state} pending={pending} />
    </form>
  );
}

export function RunAgentsForm({ action }: { action: Action }) {
  const [state, formAction, pending] = useActionState(action, undefined);
  return (
    <form action={formAction} className="flex flex-wrap items-center gap-2">
      <select name="mode" className="rounded border border-slate-300 px-2 py-1.5 text-sm" defaultValue="">
        <option value="">Configured models</option>
        <option value="llm">Models (LLM)</option>
        <option value="rules">Rules baseline (no model)</option>
      </select>
      <button disabled={pending} className={`${button} bg-slate-900 text-white`}>
        {pending ? "Agents investigating…" : "Run the agents"}
      </button>
      <Status state={state} />
    </form>
  );
}

export function ActionControls({
  approve,
  reject,
  escalate,
  edit,
  args,
}: {
  approve: Action;
  reject: Action;
  escalate: Action;
  edit: Action;
  args: Record<string, unknown>;
}) {
  const [aState, aAction, aPending] = useActionState(approve, undefined);
  const [rState, rAction, rPending] = useActionState(reject, undefined);
  const [eState, eAction, ePending] = useActionState(escalate, undefined);
  const [dState, dAction, dPending] = useActionState(edit, undefined);
  const [editing, setEditing] = useState(false);
  const state = aState ?? rState ?? eState ?? dState;
  const pending = aPending || rPending || ePending || dPending;
  return (
    <div className="mt-3 space-y-2">
      <div className="flex flex-wrap items-center gap-2">
        <form action={aAction}>
          <button disabled={pending} className={`${button} bg-emerald-600 text-white`}>Approve</button>
        </form>
        <button type="button" onClick={() => setEditing((v) => !v)} className={`${button} border border-slate-300`}>
          {editing ? "Cancel edit" : "Edit"}
        </button>
        <form action={rAction} className="flex items-center gap-1">
          <input name="reason" placeholder="Reason to reject" className="rounded border border-slate-300 px-2 py-1.5 text-sm" />
          <button disabled={pending} className={`${button} border border-red-300 text-red-700`}>Reject</button>
        </form>
        <form action={eAction}>
          <input type="hidden" name="reason" value="Escalated by reviewer" />
          <button disabled={pending} className={`${button} border border-amber-300 text-amber-800`}>Escalate</button>
        </form>
        <Status state={state} pending={pending} />
      </div>
      {editing && (
        <form action={dAction} className="space-y-2">
          <textarea name="arguments" rows={6} defaultValue={JSON.stringify(args, null, 2)} className={`${input} font-mono text-xs`} />
          <button disabled={pending} className={`${button} bg-slate-900 text-white`}>Save changes</button>
        </form>
      )}
    </div>
  );
}

export function FeedbackForm({ action, current }: { action: Action; current: string }) {
  const [state, formAction, pending] = useActionState(action, undefined);
  return (
    <form action={formAction} className="flex flex-wrap items-center gap-2">
      <span className="text-sm text-slate-600">The right decision was</span>
      <select name="corrected" defaultValue={current} className="rounded border border-slate-300 px-2 py-1.5 text-sm">
        {["approve", "request_documents", "hold", "escalate", "reject"].map((d) => (
          <option key={d} value={d}>
            {d.replaceAll("_", " ")}
          </option>
        ))}
      </select>
      <input name="comment" placeholder="Why (optional)" className="min-w-64 flex-1 rounded border border-slate-300 px-2 py-1.5 text-sm" />
      <button disabled={pending} className={`${button} border border-slate-300`}>Save correction</button>
      <Status state={state} pending={pending} />
    </form>
  );
}

export function ReplayForm({ action, nodes }: { action: Action; nodes: string[] }) {
  const [state, formAction, pending] = useActionState(action, undefined);
  return (
    <form action={formAction} className="grid gap-2 sm:grid-cols-4">
      <select name="from_node" defaultValue="assess" className="rounded border border-slate-300 px-2 py-1.5 text-sm">
        {nodes.map((n) => (
          <option key={n} value={n}>
            from {n.replaceAll("_", " ")}
          </option>
        ))}
      </select>
      <select name="mode" defaultValue="" className="rounded border border-slate-300 px-2 py-1.5 text-sm">
        <option value="">same method</option>
        <option value="llm">LLM judgment</option>
        <option value="rules">rules baseline</option>
      </select>
      <input name="target" placeholder="model, e.g. ollama:qwen2.5:14b" className="rounded border border-slate-300 px-2 py-1.5 font-mono text-xs" />
      <button disabled={pending} className={`${button} bg-slate-900 text-white`}>{pending ? "Replaying…" : "Replay"}</button>
      <div className="sm:col-span-4">
        <Status state={state} />
      </div>
    </form>
  );
}

export function EvalStartForm({ action, configs }: { action: Action; configs: { key: string; name: string; budget_usd: number | null; description: string }[] }) {
  const [state, formAction, pending] = useActionState(action, undefined);
  return (
    <form action={formAction} className="flex flex-wrap items-center gap-2">
      <select name="config" defaultValue="ci-rules" className="rounded border border-slate-300 px-2 py-1.5 text-sm">
        {configs.map((c) => (
          <option key={c.key} value={c.key} title={c.description}>
            {c.key}
            {c.budget_usd ? ` (budget $${c.budget_usd})` : ""}
          </option>
        ))}
      </select>
      <button disabled={pending} className={`${button} bg-slate-900 text-white`}>Start evaluation</button>
      <Status state={state} pending={pending} />
    </form>
  );
}

export function NewCaseForm({ action }: { action: Action }) {
  const [state, formAction, pending] = useActionState(action, undefined);
  return (
    <form action={formAction} className="grid gap-4 sm:grid-cols-2">
      <label className="text-sm">
        Reference
        <input name="reference" placeholder="Leave blank to generate one" className={input} />
      </label>
      <label className="text-sm">
        Case type
        <select name="case_type" className={input} defaultValue="identity_mismatch">
          <option value="identity_mismatch">Identity mismatch</option>
          <option value="expired_or_missing_document">Expired or missing document</option>
          <option value="sanctions_pep_hit">Sanctions or PEP hit</option>
          <option value="source_of_funds">Source of funds</option>
          <option value="business_ubo">Business onboarding (UBO)</option>
        </select>
      </label>
      <label className="text-sm">
        CRM customer ID
        <input name="customer_ref" placeholder="C-30000" className={input} />
      </label>
      <label className="text-sm">
        Application date
        <input name="application_date" type="date" className={input} />
      </label>
      <label className="text-sm">
        Full name (as applied)
        <input name="full_name" required className={input} />
      </label>
      <label className="text-sm">
        Date of birth
        <input name="date_of_birth" type="date" className={input} />
      </label>
      <label className="text-sm sm:col-span-2">
        Address
        <input name="address" className={input} />
      </label>
      <label className="text-sm">
        Company name (business cases)
        <input name="company_name" className={input} />
      </label>
      <label className="text-sm">
        Company registry number
        <input name="company_number" placeholder="FC100201" className={input} />
      </label>
      <label className="text-sm sm:col-span-2">
        Owners, one per line: name, date of birth, percent
        <textarea name="owners" rows={3} placeholder={"Ana Lund, 1984-05-05, 60\nBo Strand, 1987-06-10, 40"} className={input} />
      </label>
      <label className="text-sm">
        Declared annual income (source of funds cases)
        <input name="declared_annual_income" inputMode="numeric" placeholder="50000" className={input} />
      </label>
      <label className="text-sm">
        Expected monthly deposits
        <input name="expected_monthly_deposits" inputMode="numeric" placeholder="4000" className={input} />
      </label>
      <label className="text-sm sm:col-span-2">
        Documents (PDF, PNG or JPEG; synthetic data only)
        <input name="files" type="file" multiple accept="application/pdf,image/png,image/jpeg" className="mt-1 block text-sm" />
      </label>
      <div className="flex items-center gap-3 sm:col-span-2">
        <button disabled={pending} className={`${button} bg-slate-900 text-white`}>{pending ? "Uploading…" : "Create case"}</button>
        <Status state={state} />
      </div>
    </form>
  );
}
