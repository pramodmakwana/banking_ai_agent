import "server-only";
import { cookies } from "next/headers";
import { redirect } from "next/navigation";

export * from "./types";

/** Where the Next.js server reaches the API (inside Docker: http://backend:8000). */
export const API_URL = process.env.API_URL ?? process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";
/** Where the browser reaches the API (document download links). */
// Read at runtime (not inlined at build time) so one image works behind any address.
export const PUBLIC_API_URL = process.env.PUBLIC_API_URL ?? process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";

export const SESSION_COOKIE = "onb_session";
export const USER_COOKIE = "onb_user";

export async function token(): Promise<string | undefined> {
  return (await cookies()).get(SESSION_COOKIE)?.value;
}

export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
  ) {
    super(message);
  }
}

async function call<T>(path: string, init: RequestInit = {}): Promise<T> {
  const t = await token();
  const headers = new Headers(init.headers);
  if (t) headers.set("Authorization", `Bearer ${t}`);
  if (init.body && !(init.body instanceof FormData)) headers.set("Content-Type", "application/json");
  const res = await fetch(`${API_URL}${path}`, { ...init, headers, cache: "no-store" });
  if (res.status === 401) redirect("/login");
  if (!res.ok) {
    let detail = res.statusText;
    try {
      const body = await res.json();
      detail = typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail);
    } catch {}
    throw new ApiError(res.status, detail);
  }
  return (await res.json()) as T;
}

/** GET for Server Components. Returns null when the API is down, so pages still render. */
export async function apiGet<T>(path: string): Promise<T | null> {
  try {
    return await call<T>(path);
  } catch (e) {
    if (e instanceof ApiError) return null;
    if (e && typeof e === "object" && "digest" in e) throw e; // redirect()
    return null;
  }
}

export async function apiSend<T>(path: string, method: string, body?: unknown): Promise<T> {
  return call<T>(path, {
    method,
    body: body instanceof FormData ? body : body === undefined ? undefined : JSON.stringify(body),
  });
}

export function publicUrl(url: string): string {
  return url.startsWith("http") ? url : `${PUBLIC_API_URL}${url}`;
}
