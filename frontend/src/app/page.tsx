import Link from "next/link";
import { Suspense } from "react";
import { apiGet, type StageTarget } from "@/lib/api";

async function ModelRouting() {
  const targets = await apiGet<StageTarget[]>("/api/v1/llm/targets");
  if (!targets) return <p className="mt-2 text-sm text-amber-700">Backend not reachable.</p>;
  return (
    <table className="mt-3 text-sm">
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
        <h1 className="text-2xl font-semibold">Onboarding investigations</h1>
        <p className="mt-2 max-w-2xl text-slate-600">
          The agent reads each case&apos;s documents, checks them against the application and CRM,
          cites the relevant policy and proposes actions. Nothing changes until a reviewer approves
          it.
        </p>
        <div className="mt-4 flex gap-3">
          <Link href="/cases" className="rounded bg-slate-900 px-4 py-2 text-sm text-white">
            Open case queue
          </Link>
          <Link href="/studio" className="rounded border border-slate-300 px-4 py-2 text-sm">
            Evaluation Studio
          </Link>
        </div>
      </section>
      <section>
        <h2 className="text-lg font-medium">Model routing</h2>
        <Suspense fallback={<p className="mt-2 text-sm text-slate-500">Loading…</p>}>
          <ModelRouting />
        </Suspense>
      </section>
    </div>
  );
}
