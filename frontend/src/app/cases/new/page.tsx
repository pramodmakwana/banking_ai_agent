import { createCase } from "@/app/actions";
import { NewCaseForm } from "@/components/forms";
import { Card } from "@/components/ui";

export default function NewCasePage() {
  return (
    <div className="space-y-4">
      <h1 className="text-2xl font-semibold">New onboarding case</h1>
      <Card>
        <NewCaseForm action={createCase} />
      </Card>
      <p className="text-sm text-slate-500">
        Use synthetic data only. The CRM customer ID must exist in the mock CRM (seeded IDs start at C-30000).
      </p>
    </div>
  );
}
