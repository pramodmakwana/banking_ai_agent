export default function StudioPage() {
  return (
    <div>
      <h1 className="text-2xl font-semibold">Evaluation Studio</h1>
      <p className="mt-2 max-w-2xl text-slate-600">
        Run the golden dataset against a configuration, compare runs side by side, inspect failures
        and replay any case from any step. Run history arrives with the MVP; for now runs are
        started from the command line with <code className="font-mono">make eval</code>.
      </p>
    </div>
  );
}
