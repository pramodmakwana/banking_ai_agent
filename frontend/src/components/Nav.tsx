import Link from "next/link";
import { Suspense } from "react";
import { cookies } from "next/headers";
import { logout } from "@/app/actions";
import { USER_COOKIE } from "@/lib/api";

const links = [
  { href: "/cases", label: "Case queue" },
  { href: "/cases/new", label: "New case" },
  { href: "/studio", label: "Evaluation Studio" },
  { href: "/agents", label: "How it works" },
];

async function UserBadge() {
  const raw = (await cookies()).get(USER_COOKIE)?.value;
  if (!raw) {
    return (
      <Link href="/login" className="text-sm text-slate-600 hover:text-slate-900">
        Sign in
      </Link>
    );
  }
  let user = { name: "Signed in", role: "" };
  try {
    user = JSON.parse(raw);
  } catch {}
  return (
    <form action={logout} className="flex items-center gap-3 text-sm">
      <span className="text-slate-600">
        {user.name} <span className="text-slate-400">({user.role})</span>
      </span>
      <button className="text-slate-500 underline-offset-2 hover:underline">Sign out</button>
    </form>
  );
}

export function Nav() {
  return (
    <header className="border-b border-slate-200 bg-white">
      <nav className="mx-auto flex max-w-6xl items-center gap-6 px-6 py-4">
        <Link href="/" className="font-semibold text-slate-900">
          Northbridge · Onboarding Agents
        </Link>
        {links.map((l) => (
          <Link key={l.href} href={l.href} className="text-sm text-slate-600 hover:text-slate-900">
            {l.label}
          </Link>
        ))}
        <div className="ml-auto">
          <Suspense fallback={null}>
            <UserBadge />
          </Suspense>
        </div>
      </nav>
    </header>
  );
}
