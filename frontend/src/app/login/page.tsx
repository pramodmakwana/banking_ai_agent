import { login } from "@/app/actions";
import { LoginForm } from "@/components/forms";

export default function LoginPage() {
  return (
    <div className="mx-auto mt-12 max-w-sm rounded-lg border border-slate-200 bg-white p-6 shadow-sm">
      <h1 className="text-lg font-semibold">Sign in</h1>
      <p className="mb-4 mt-1 text-sm text-slate-500">
        Demo users: analyst@, analyst2@, compliance@ and admin@northbridge.example. The password is the
        SEED_PASSWORD you set (default demo-password-1).
      </p>
      <LoginForm action={login} />
    </div>
  );
}
