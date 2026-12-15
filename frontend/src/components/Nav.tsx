import Link from "next/link";

const links = [
  { href: "/cases", label: "Case queue" },
  { href: "/studio", label: "Evaluation Studio" },
];

export function Nav() {
  return (
    <header className="border-b border-slate-200 bg-white">
      <nav className="mx-auto flex max-w-6xl items-center gap-8 px-6 py-4">
        <Link href="/" className="font-semibold text-slate-900">
          Onboarding Agent
        </Link>
        {links.map((l) => (
          <Link key={l.href} href={l.href} className="text-sm text-slate-600 hover:text-slate-900">
            {l.label}
          </Link>
        ))}
      </nav>
    </header>
  );
}
