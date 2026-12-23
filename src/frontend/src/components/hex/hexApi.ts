import axios from "axios";
import api from "@/services/api";

export type Category =
  | "page"
  | "crc"
  | "segment"
  | "header"
  | "metadata"
  | "codec"
  | "payload"
  | "unknown"
  | "invalid";

export type Status = "field" | "opaque" | "padding" | "unreferenced" | "unknown" | "invalid";

export interface PathItem {
  id: number;
  name: string;
}

export interface BitGroup {
  bits: number;
  label: string;
  value: number;
}

export interface HexNode {
  id: number;
  parent_id: number | null;
  name: string;
  label: string;
  type: string;
  ranges: [number, number][];
  bits: { offset: number; length: number; groups?: BitGroup[] } | null;
  value: unknown;
  display: string;
  status: Status;
  nature: string;
  spec_ref: string;
  view: string;
  children_count: number;
  category: Category;
  help: string;
  time: number | null;
  duration: number | null;
  has_finding: boolean;
}

export interface OverlayField {
  id: number;
  name: string;
  ranges: [number, number][];
  category: Category;
  status: Status;
  display: string;
  has_finding: boolean;
  path: PathItem[];
  unit: { index: number; time: number; duration: number } | null;
}

export interface CoverageSummary {
  file_size: number;
  bytes: Record<Status, number>;
  percent: Record<Status, number>;
  complete: boolean;
}

export interface HexInfo {
  evidence_id: string;
  filename: string;
  file_size: number;
  sha256: string;
  format: string;
  index_ready: boolean;
  readonly: boolean;
  case_closed: boolean;
  reader_version: string;
  summary?: Record<string, unknown>;
  coverage_summary?: CoverageSummary;
  partial?: boolean;
  stop_reason?: string | null;
  findings_count?: number;
  has_units?: boolean;
}

export interface Finding {
  code: string;
  severity: string;
  nature: string;
  ranges: [number, number][];
  anchor: number;
  message: string;
  possible_causes: string[];
  data: Record<string, unknown>;
}

export interface CoverageRegion {
  start: number;
  length: number;
  status: Status;
}

export interface JobState<T = unknown> {
  id: string;
  kind: string;
  status: "running" | "done" | "cancelled" | "error";
  progress: number;
  message: string;
  error: string | null;
  code: string | null;
  elapsed_s: number;
  partial: unknown;
  result: T | null;
}

export interface SearchHit {
  offset: number;
  length: number;
  node_id?: number;
  name?: string;
  display?: string;
  path?: PathItem[];
}

export interface FileProfile {
  file_size: number;
  block: number;
  random_reference: { mean: number; stdev: number | null; approximate: boolean };
  entropy: number[];
  histogram: { counts: number[]; length: number };
}

/** Erro já traduzido para a tela. `kind` decide qual estado mostrar. */
export class HexError extends Error {
  kind: "changed" | "closed" | "preparing" | "missing" | "denied" | "other";
  status: number;

  constructor(message: string, kind: HexError["kind"], status: number) {
    super(message);
    this.kind = kind;
    this.status = status;
  }
}

const CHANGED_TEXT = "O arquivo mudou desde a verificação. Execute a verificação forense";

export function toHexError(err: unknown): HexError {
  if (err instanceof HexError) return err;
  if (axios.isAxiosError(err)) {
    const status = err.response?.status ?? 0;
    const raw = err.response?.data as { detail?: unknown } | undefined;
    const detail = typeof raw?.detail === "string" ? raw.detail : "";
    const reason = err.response?.headers?.["x-hex-reason"];
    if (status === 409 && reason === "file_changed") return new HexError(detail || CHANGED_TEXT, "changed", status);
    if (status === 409) return new HexError(detail || "Caso fechado", "closed", status);
    if (status === 202) return new HexError("Estrutura em preparação", "preparing", status);
    if (status === 404) return new HexError(detail || "Evidência não encontrada", "missing", status);
    if (status === 403) return new HexError(detail || "Sem permissão", "denied", status);
    if (status === 0) return new HexError("Sem resposta do servidor", "other", status);
    return new HexError(detail || `Falha na leitura (${status})`, "other", status);
  }
  return new HexError(err instanceof Error ? err.message : "Falha inesperada", "other", 0);
}

const base = (id: string) => `/hex-inspector/${id}`;

async function call<T>(fn: () => Promise<{ data: T; status: number }>): Promise<{ data: T; status: number }> {
  let res: { data: T; status: number };
  try {
    res = await fn();
  } catch (err) {
    throw toHexError(err);
  }
  const body = res.data as { job?: unknown } | null;
  if (res.status === 202 && !(body && typeof body === "object" && "job" in body)) {
    throw new HexError("Estrutura em preparação", "preparing", 202);
  }
  return res;
}

export async function getInfo(id: string): Promise<HexInfo> {
  return (await call(() => api.get<HexInfo>(`${base(id)}/info`))).data;
}

export async function getBytes(id: string, offset: number, length: number, signal?: AbortSignal): Promise<Uint8Array> {
  const res = await call(() =>
    api.get<ArrayBuffer>(`${base(id)}/bytes`, { params: { offset, length }, responseType: "arraybuffer", signal }),
  );
  return new Uint8Array(res.data);
}

export async function getOverlay(id: string, offset: number, length: number, signal?: AbortSignal) {
  return (
    await call(() =>
      api.get<{ fields: OverlayField[]; truncated: boolean }>(`${base(id)}/overlay`, { params: { offset, length }, signal }),
    )
  ).data;
}

export async function getNodes(id: string, params: { parent?: number | null; cursor?: number; limit?: number; around?: number }) {
  const query: Record<string, number> = {};
  if (params.parent != null) query.parent = params.parent;
  if (params.cursor != null) query.cursor = params.cursor;
  if (params.limit != null) query.limit = params.limit;
  if (params.around != null) query.around = params.around;
  return (
    await call(() =>
      api.get<{ nodes: HexNode[]; total: number; cursor: number; next_cursor: number | null }>(`${base(id)}/nodes`, {
        params: query,
      }),
    )
  ).data;
}

export interface NodePage {
  parent: number | null;
  nodes: HexNode[];
  total: number;
  cursor: number;
}

/** Páginas de irmãos de vários nós num pedido só. */
export async function getNodePages(id: string, around: number[]) {
  const query = new URLSearchParams();
  around.forEach((n) => query.append("around", String(n)));
  query.set("limit", "500");
  return (await call(() => api.get<{ pages: NodePage[] }>(`${base(id)}/nodes/pages?${query}`))).data.pages;
}

export async function getNodesAt(id: string, offset: number, signal?: AbortSignal) {
  return (
    await call(() =>
      api.get<{ offset: number; nodes: HexNode[]; path: PathItem[] }>(`${base(id)}/nodes/at`, { params: { offset }, signal }),
    )
  ).data;
}

export async function getCoverage(id: string) {
  return (await call(() => api.get<{ summary: CoverageSummary; regions: CoverageRegion[] }>(`${base(id)}/coverage`))).data;
}

export async function getFindings(id: string) {
  return (await call(() => api.get<{ findings: Finding[] }>(`${base(id)}/findings`))).data.findings;
}

export async function getTimeAt(id: string, seconds: number) {
  return (
    await call(() =>
      api.get<{ match: { offset: number; size: number; time: number; duration: number; node_id: number } | null }>(
        `${base(id)}/time`,
        { params: { seconds } },
      ),
    )
  ).data.match;
}

export interface JobHandle<T> {
  promise: Promise<T>;
  /** Para de acompanhar e cancela o job no servidor. */
  cancel: () => void;
  /** Só para de acompanhar; o job segue no servidor para quem mais o usa. */
  detach: () => void;
}

/**
 * Pedido que pode virar job. A resposta imediata vem em até 5 s; depois disso
 * acompanha o progresso até o fim, com cancelamento.
 */
export function runJob<T>(
  evidenceId: string,
  start: () => Promise<{ data: unknown; status: number }>,
  onProgress?: (job: JobState<T>) => void,
): JobHandle<T> {
  let jobId: string | null = null;
  let stopped = false;
  const cancel = () => {
    stopped = true;
    if (jobId) void api.delete(`${base(evidenceId)}/jobs/${jobId}`).catch(() => undefined);
  };
  const detach = () => {
    stopped = true;
  };
  const promise = (async () => {
    const first = await call(start);
    if (first.status !== 202) return first.data as T;
    let job = (first.data as { job: JobState<T> }).job;
    jobId = job.id;
    onProgress?.(job);
    while (!stopped) {
      await new Promise((resolve) => setTimeout(resolve, 600));
      if (stopped) break;
      job = (await call(() => api.get<JobState<T>>(`${base(evidenceId)}/jobs/${jobId}`))).data;
      onProgress?.(job);
      if (job.status === "done") return job.result as T;
      if (job.status === "error") {
        if (job.code === "file_changed") throw new HexError(CHANGED_TEXT, "changed", 409);
        throw new HexError(job.error || "Falha no job", "other", 422);
      }
      if (job.status === "cancelled") break;
    }
    throw new HexError("Cancelado", "other", 499);
  })();
  return { promise, cancel, detach };
}

export function buildIndex(id: string, onProgress?: (job: JobState) => void) {
  return runJob<{ index_ready: boolean }>(id, () => api.post(`${base(id)}/index`), onProgress);
}

export function fileStats(id: string, onProgress?: (job: JobState<FileProfile>) => void) {
  return runJob<FileProfile>(id, () => api.get(`${base(id)}/stats`), onProgress);
}

export interface SearchBody {
  mode: "hex" | "text" | "number" | "field" | "regex";
  pattern: string;
  width?: number;
  endian?: "little" | "big" | "both";
  ignore_case?: boolean;
  encoding?: string;
}

export function search(id: string, body: SearchBody, onProgress?: (job: JobState<{ hits: (number | SearchHit)[] }>) => void) {
  return runJob<{ hits: (number | SearchHit)[]; count: number; partial: boolean }>(
    id,
    () => api.post(`${base(id)}/search`, body),
    onProgress,
  );
}
