const BASE = process.env.EXPO_PUBLIC_BACKEND_URL;

if (!BASE) {
  throw new Error("EXPO_PUBLIC_BACKEND_URL não configurada");
}

async function handle<T>(response: Response): Promise<T> {
  if (!response.ok) {
    let detail = `Erro ${response.status}`;
    try {
      const body = await response.json();
      if (typeof body.detail === "string") detail = body.detail;
    } catch {
      // mantém o detalhe padrão
    }
    throw new Error(detail);
  }
  return response.json() as Promise<T>;
}

export function apiGet<T>(path: string): Promise<T> {
  return fetch(`${BASE}/api${path}`).then((r) => handle<T>(r));
}

export function apiPost<T>(path: string, body?: unknown): Promise<T> {
  return fetch(`${BASE}/api${path}`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  }).then((r) => handle<T>(r));
}

export function apiPut<T>(path: string, body: unknown): Promise<T> {
  return fetch(`${BASE}/api${path}`, {
    method: "PUT",
    headers: { "content-type": "application/json" },
    body: JSON.stringify(body),
  }).then((r) => handle<T>(r));
}
