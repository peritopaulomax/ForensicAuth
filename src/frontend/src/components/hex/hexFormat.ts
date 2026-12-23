import type { Category, Status } from "./hexApi";

export const hx = (n: number, w = 8) => n.toString(16).toUpperCase().padStart(w, "0");
export const N = (n: number | bigint) => n.toLocaleString("pt-BR");
export const clamp = (v: number, a: number, b: number) => Math.max(a, Math.min(b, v));

/** Tempo no formato do protótipo: 0:03,00. */
export const T = (s: number) => `${Math.floor(s / 60)}:${(s % 60).toFixed(2).padStart(5, "0").replace(".", ",")}`;

export const pct = (part: number, total: number) => {
  const value = total ? (part / total) * 100 : 0;
  if (value > 0 && value < 0.05) return "<0,1%";
  return `${value.toLocaleString("pt-BR", { maximumFractionDigits: 1 })}%`;
};

/** Bytes a selecionar de um item: só o primeiro trecho quando os demais estão em outro lugar do arquivo. */
export function selectionOf(ranges: [number, number][]): [number, number] {
  let end = ranges[0][0] + ranges[0][1];
  for (const [start, length] of ranges.slice(1)) {
    if (start !== end) break;
    end = start + length;
  }
  return [ranges[0][0], end - 1];
}

/** Largura da coluna de posição: 8 dígitos, ou mais em arquivo acima de 4 GB. */
export const offsetDigits = (size: number) => Math.max(8, Math.max(1, size - 1).toString(16).length);

export function fieldColor(category: Category, status: Status, unit: number | null | undefined): string {
  if (status === "invalid" || category === "invalid") return "var(--c-bad)";
  if (status === "unknown" || status === "unreferenced" || category === "unknown") return "var(--c-unk)";
  switch (category) {
    case "page":
      return "var(--c-page)";
    case "crc":
      return "var(--c-crc)";
    case "segment":
      return "var(--c-seg)";
    case "header":
      return "var(--c-head)";
    case "metadata":
      return "var(--c-tags)";
    case "codec":
      return "var(--c-toc)";
    case "payload":
      return unit != null && unit % 2 === 1 ? "var(--c-a1)" : "var(--c-a0)";
    default:
      return "var(--c-page)";
  }
}

export function statusColor(status: Status): string {
  if (status === "unknown" || status === "unreferenced") return "var(--c-unk)";
  if (status === "invalid") return "var(--c-bad)";
  if (status === "opaque" || status === "padding") return "var(--c-a0)";
  return "var(--c-page)";
}

export function classColor(byte: number): string {
  if (byte === 0) return "var(--c-unk)";
  if (byte === 255) return "var(--c-crc)";
  if (byte > 31 && byte < 127) return "var(--c-head)";
  if (byte < 32) return "var(--c-tags)";
  return "var(--c-page)";
}

export const STATUS_TEXT: Record<Status, string> = {
  field: "Campo interpretado",
  opaque: "Conteúdo não detalhado",
  padding: "Preenchimento",
  unreferenced: "Sem referência",
  unknown: "Não identificado",
  invalid: "Valor inválido",
};

export const SEVERITY_TEXT: Record<string, string> = {
  high: "Alta",
  medium: "Média",
  low: "Baixa",
  info: "Informativo",
};

export const NATURE_TEXT: Record<string, string> = {
  fact: "Fato",
  interpretation: "Interpretação",
  hypothesis: "Hipótese",
};

export function isTyping(target: EventTarget | null): boolean {
  const el = target as HTMLElement | null;
  if (!el) return false;
  return /^(INPUT|SELECT|TEXTAREA)$/.test(el.tagName) || el.isContentEditable;
}
