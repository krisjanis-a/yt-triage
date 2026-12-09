// Thin fetch wrapper: JSON in/out, FastAPI's {detail} turned into ApiError messages.

export class ApiError extends Error {
  constructor(message: string, readonly status: number) {
    super(message);
  }
}

type Params = Record<string, string | number | boolean | null | undefined | (string | number)[]>;

/** Query string from params; empty strings, null, undefined and false are left out. */
export function qs(params: Params = {}): string {
  const p = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) {
    if (Array.isArray(v)) v.forEach((x) => p.append(k, String(x)));
    else if (v !== '' && v !== null && v !== undefined && v !== false) p.set(k, v === true ? '1' : String(v));
  }
  const s = p.toString();
  return s ? `?${s}` : '';
}

async function handle<T>(r: Response): Promise<T> {
  const text = await r.text();
  let data: unknown = text;
  try {
    data = text ? JSON.parse(text) : null;
  } catch {
    /* plain text body */
  }
  if (!r.ok) {
    const detail = (data as { detail?: unknown } | null)?.detail;
    throw new ApiError(typeof detail === 'string' ? detail : `Request failed (${r.status})`, r.status);
  }
  return data as T;
}

export async function get<T>(url: string, params?: Params): Promise<T> {
  return handle<T>(await fetch(url + qs(params), { headers: { Accept: 'application/json' } }));
}

export async function post<T = { ok: boolean }>(url: string, body?: unknown): Promise<T> {
  return handle<T>(
    await fetch(url, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body ?? {}),
    }),
  );
}

export async function upload<T>(url: string, file: File): Promise<T> {
  const fd = new FormData();
  fd.append('file', file);
  return handle<T>(await fetch(url, { method: 'POST', body: fd }));
}

export async function getText(url: string): Promise<string> {
  const r = await fetch(url);
  if (!r.ok) throw new ApiError(`Request failed (${r.status})`, r.status);
  return r.text();
}
