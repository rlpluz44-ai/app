export function money(value: number | null | undefined): string {
  if (value === null || value === undefined || Number.isNaN(value)) return "--";
  const negative = value < 0;
  const [int, dec] = Math.abs(value).toFixed(2).split(".");
  const grouped = int.replace(/\B(?=(\d{3})+(?!\d))/g, ".");
  return `${negative ? "-" : ""}R$ ${grouped},${dec}`;
}

export function signedMoney(value: number | null | undefined): string {
  if (value === null || value === undefined || Number.isNaN(value)) return "--";
  return `${value > 0 ? "+" : ""}${money(value)}`;
}

export function pct(value: number | null | undefined, digits = 0): string {
  if (value === null || value === undefined || Number.isNaN(value)) return "--";
  const normalized = value > 1 ? value : value * 100;
  return `${normalized.toFixed(digits)}%`;
}

export function price(value: number | null | undefined): string {
  if (value === null || value === undefined || Number.isNaN(value)) return "--";
  return value.toFixed(4);
}

export function maskEmail(email: string | null | undefined): string {
  if (!email) return "";
  const [user, domain] = email.split("@");
  if (!domain) return email;
  return `${user.slice(0, 2)}***@${domain}`;
}

// Horário de Brasília (UTC-3 fixo, sem horário de verão desde 2019) — igual ao da corretora.
// Strings sem fuso vindas da API são tratadas como UTC.
const BRT_OFFSET_MS = 3 * 60 * 60 * 1000;

export function parseUtc(value: string | number | null | undefined): number {
  if (value === null || value === undefined) return NaN;
  if (typeof value === "number") return value;
  const hasZone = /([zZ]|[+-]\d{2}:?\d{2})$/.test(value);
  return Date.parse(hasZone ? value : `${value}Z`);
}

export function brTime(value: string | number | null | undefined, withSeconds = false, withDate = false): string {
  const ms = parseUtc(value);
  if (!Number.isFinite(ms)) return "--";
  const d = new Date(ms - BRT_OFFSET_MS);
  const p = (n: number) => String(n).padStart(2, "0");
  const time = `${p(d.getUTCHours())}:${p(d.getUTCMinutes())}${withSeconds ? `:${p(d.getUTCSeconds())}` : ""}`;
  // entradas de outros dias ganham a data para não confundir com as de hoje
  const today = new Date(Date.now() - BRT_OFFSET_MS);
  const otherDay = d.getUTCDate() !== today.getUTCDate() || d.getUTCMonth() !== today.getUTCMonth();
  return withDate || otherDay ? `${p(d.getUTCDate())}/${p(d.getUTCMonth() + 1)} ${time}` : time;
}
