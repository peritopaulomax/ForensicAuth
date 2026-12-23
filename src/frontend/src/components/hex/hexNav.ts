/**
 * Ida ao painel hexadecimal e volta à tela de origem.
 *
 * A origem fica no estado da navegação (`hexFrom`). Antes de sair, a URL da origem recebe a
 * evidência selecionada, para que a volta reabra o mesmo grupo, aba, evidência e job.
 */
import { useCallback } from "react";
import { useNavigate, type NavigateFunction } from "react-router-dom";

/** Botão de texto das telas do caso (fora do painel). */
export const HEX_BUTTON_STYLE = {
  display: "inline-block",
  padding: "0.35rem 0.75rem",
  border: "1px solid #0369a1",
  borderRadius: 6,
  color: "#0369a1",
  fontSize: "0.82rem",
  fontWeight: 600,
  textDecoration: "none",
  background: "#fff",
  whiteSpace: "nowrap",
} as const;

export interface HexTarget {
  caseId: string;
  evidenceId: string;
  offset?: number | null;
  length?: number | null;
}

export interface HexOrigin {
  /** Nome que o botão Voltar mostra. */
  label: string;
  url: string;
}

export interface HexOriginRequest {
  label: string;
  /** Parâmetros gravados na URL da origem antes de sair (`null` remove). */
  keep?: Record<string, string | null | undefined>;
}

/** Trecho que cobre todas as faixas `[início, comprimento]` de um achado; `null` se não houver faixa válida. */
export function rangeSpan(ranges: unknown): { offset: number; length: number } | null {
  if (!Array.isArray(ranges)) return null;
  let lo = Infinity;
  let hi = -Infinity;
  for (const item of ranges) {
    if (!Array.isArray(item) || item.length < 2) continue;
    const [start, size] = item.map(Number);
    if (!Number.isSafeInteger(start) || !Number.isSafeInteger(size) || start < 0 || size <= 0) continue;
    lo = Math.min(lo, start);
    hi = Math.max(hi, start + size);
  }
  return Number.isFinite(lo) ? { offset: lo, length: hi - lo } : null;
}

export function hexUrl({ caseId, evidenceId, offset, length }: HexTarget): string {
  const params = new URLSearchParams({ evidence: evidenceId });
  if (offset != null && offset >= 0) {
    params.set("offset", String(Math.floor(offset)));
    if (length != null && length > 0) params.set("length", String(Math.floor(length)));
  }
  return `/cases/${caseId}/analysis/hex_inspector?${params.toString()}`;
}

export function originUrl(current: { pathname: string; search: string }, keep?: HexOriginRequest["keep"]): string {
  const params = new URLSearchParams(current.search);
  for (const [key, value] of Object.entries(keep ?? {})) {
    if (value == null || value === "") params.delete(key);
    else params.set(key, value);
  }
  const query = params.toString();
  return `${current.pathname}${query ? `?${query}` : ""}`;
}

export function readHexOrigin(state: unknown): HexOrigin | null {
  const from = (state as { hexFrom?: Partial<HexOrigin> } | null)?.hexFrom;
  if (!from || typeof from.url !== "string" || typeof from.label !== "string" || !from.url.startsWith("/")) return null;
  return { label: from.label, url: from.url };
}

export function openInHex(
  navigate: NavigateFunction,
  current: { pathname: string; search: string; state?: unknown },
  target: HexTarget,
  origin: HexOriginRequest,
): void {
  const back = originUrl(current, origin.keep);
  if (back !== `${current.pathname}${current.search}`) navigate(back, { replace: true, state: current.state });
  navigate(hexUrl(target), { state: { hexFrom: { label: origin.label, url: back } satisfies HexOrigin } });
}

/** Volta à origem pelo histórico quando ela é a entrada anterior; senão abre a URL dela; sem origem, o caso. */
export function leaveHex(navigate: NavigateFunction, caseId: string, from: HexOrigin | null, historyIndex: number): void {
  if (!from) {
    navigate(`/cases/${caseId}`);
    return;
  }
  if (historyIndex > 0) navigate(-1);
  else navigate(from.url, { replace: true });
}

/** Lê a URL do navegador, que inclui o `?job=` gravado fora do roteador. */
export function useOpenInHex() {
  const navigate = useNavigate();
  return useCallback(
    (target: HexTarget, origin: HexOriginRequest) => {
      openInHex(
        navigate,
        { pathname: window.location.pathname, search: window.location.search, state: window.history.state?.usr },
        target,
        origin,
      );
    },
    [navigate],
  );
}
