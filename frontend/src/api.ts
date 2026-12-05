const BASE = process.env.EXPO_PUBLIC_BACKEND_URL;

if (!BASE) {
  throw new Error("EXPO_PUBLIC_BACKEND_URL não configurada");
}

async function handle<T>(response: Response): Promise<T> {
  if (!response.ok) {
    if (response.status === 502) {
      throw new Error("O backend está temporariamente indisponível. Tente novamente.");
    }
    let detail = `Erro ${response.status}`;
    try {
      const body = await response.json();
      if (typeof body.detail === "string") {
        detail = body.detail;
      } else if (Array.isArray(body.detail) && body.detail.length > 0) {
        // erro de validação do FastAPI: mostra o campo e a mensagem de forma legível
        const first = body.detail[0];
        const field = (first.loc ?? []).filter((l: string) => l !== "body").join(".");
        const msg = String(first.msg ?? "")
          .replace("Input should be greater than or equal to", "deve ser maior ou igual a")
          .replace("Input should be less than or equal to", "deve ser menor ou igual a")
          .replace("Input should be greater than", "deve ser maior que")
          .replace("Input should be less than", "deve ser menor que")
          .replace("Input should be a valid number", "deve ser um número válido")
          .replace("Field required", "campo obrigatório");
        detail = field ? `Valor inválido em ${field}: ${msg}` : `Valor inválido: ${msg}`;
      }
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
