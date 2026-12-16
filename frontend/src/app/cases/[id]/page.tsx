import { Suspense } from "react";
import { notFound } from "next/navigation";
import { sendFeedback, startRun } from "@/app/actions";
import { Actions, AuditTimeline, Citations, Documents, Findings, Notes, RecommendationCard } from "@/components/case-parts";
import { FeedbackForm, RunAgentsForm } from "@/components/forms";
import { Card, Label, Muted } from "@/components/ui";
import { apiGet, type Action, type AuditEvent, type CaseSummary, type DocumentInfo, type Note, type Run } from "@/lib/api";

async function CaseView({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  const [c, runs, docs, actions, notes, audit] = await Promise.all([
    apiGet<CaseSummary>(`/api/v1/cases/${id}`),
    apiGet<Run[]>(`/api/v1/cases/${id}/runs`),
    apiGet<DocumentInfo[]>(`/api/v1/cases/${id}/documents`),
    apiGet<Action[]>(`/api/v1/cases/${id}/actions`),
    apiGet<Note[]>(`/api/v1/cases/${id}/notes`),
    apiGet<AuditEvent[]>(`/api/v1/cases/${id}/audit`),
  ]);
  if (!c) notFound();
  const latest = runs?.[0];
  const app = c.application ?? {};
  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <p className="font-mono text-sm text-slate-500">{c.reference}</p>
          <h1 className="text-2xl font-semibold">{String(app.full_name ?? "Unnamed applicant")}</h1>
          <div className="mt-2 flex flex-wrap items-center gap-2 text-sm">
            <Label value={c.status} />
            <Label value={c.risk_rating} />
            <span className="text-slate-500">{c.case_type.replaceAll("_", " ")}</span>
            <span className="text-slate-500">· CRM {c.customer_ref ?? "-"}</span>
            <span className="text-slate-500">· DOB {String(app.date_of_birth ?? "-")}</span>
            <span className="text-slate-500">· {String(app.address ?? "")}</span>
          </div>
        </div>
        <RunAgentsForm action={startRun.bind(null, c.id)} />
      </div>

      {latest ? (
        <>
          <RecommendationCard run={latest} />
          {latest.recommendation && (
            <div className="grid gap-5 lg:grid-cols-2">
              <Findings rec={latest.recommendation} />
              <Suspense fallback={<Card title="Policy cited">Loading…</Card>}>
                <Citations rec={latest.recommendation} />
              </Suspense>
            </div>
          )}
        </>
      ) : (
        <Card>
          <Muted>The agents have not looked at this case yet. Press “Run the agents”.</Muted>
        </Card>
      )}

      <Actions actions={actions ?? []} />
      {latest?.recommendation && (
        <Card title="Was the agents' decision right?">
          <FeedbackForm action={sendFeedback.bind(null, c.id, latest.recommendation.decision)} current={latest.recommendation.decision} />
        </Card>
      )}
      <div className="grid gap-5 lg:grid-cols-2">
        <Documents docs={docs ?? []} />
        <div className="space-y-5">
          <Notes notes={notes ?? []} />
          <AuditTimeline events={audit ?? []} />
        </div>
      </div>
    </div>
  );
}

export default function CasePage({ params }: { params: Promise<{ id: string }> }) {
  return (
    <Suspense fallback={<p className="text-sm text-slate-500">Loading case…</p>}>
      <CaseView params={params} />
    </Suspense>
  );
}
