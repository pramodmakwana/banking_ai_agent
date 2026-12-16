import Link from "next/link";
import { Suspense } from "react";
import { Card } from "@/components/ui";
import { apiGet, type StageTarget } from "@/lib/api";

async function ModelRouting() {
  const targets = await apiGet<StageTarget[]>("/api/v1/llm/targets");
  if (!targets) return <p className="mt-2 text-sm text-amber-700">Backend not reachable.</p>;
  return (
    <table className="text-sm">
      <tbody>
        {targets.map((t) => (
          <tr key={t.stage}>
            <td className="py-1 pr-6 text-slate-500">{t.stage}</td>
            <td className="py-1 font-mono">
              {t.provider}:{t.model}
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

export default function Home() {
  return (
    <div className="space-y-8">
      <section>
        <h1 className="text-3xl font-semibold">Onboarding investigations, done by agents and checked by people</h1>
        <p className="mt-3 max-w-3xl text-slate-600">
          Five agents read each case&apos;s documents, compare them with the application, the CRM and the bank&apos;s case history,
          cite the policy that applies, draft the actions, and check their own work before a reviewer sees it. Nothing changes
          in any system until a reviewer approves it. Every run is measured in the Evaluation Studio.
        </p>
        <div className="mt-5 flex flex-wrap gap-3">
          <Link href="/cases" className="rounded bg-slate-900 px-4 py-2 text-sm text-white">
            Open case queue
          </Link>
          <Link href="/studio" className="rounded border border-slate-300 bg-white px-4 py-2 text-sm">
            Evaluation Studio
          </Link>
          <Link href="/agents" className="rounded border border-slate-300 bg-white px-4 py-2 text-sm">
            How the agents work
          </Link>
        </div>
      </section>
      <Card title="Model routing (per stage)">
        <Suspense fallback={<p className="text-sm text-slate-500">Loading…</p>}>
          <ModelRouting />
        </Suspense>
      </Card>
    </div>
  );
}
