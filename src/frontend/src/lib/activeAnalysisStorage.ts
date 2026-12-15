export const ACTIVE_ANALYSIS_KEY = "forensicauth:active-analysis";
/** @deprecated migrado para DETACHED_QUEUE_KEY */
export const DETACHED_ANALYSIS_KEY = "forensicauth:detached-analysis";
export const DETACHED_QUEUE_KEY = "forensicauth:detached-queue";
export const HOLD_AUTORUN_KEY = "forensicauth:hold-autorun";

export const MAX_DETACHED_JOBS = 5;

export type ActiveAnalysisPhase = "running" | "completed";

export interface ActiveAnalysisRecord {
  jobId: string;
  pathname: string;
  search: string;
  technique: string;
  evidenceId: string;
  /** Nome do arquivo para identificar o item na fila (ex.: DSC_2814.jpg). */
  evidenceLabel?: string;
  parametersKey: string;
  parameters: Record<string, unknown>;
  phase: ActiveAnalysisPhase;
  saved: boolean;
  detached: boolean;
  outcome?: "completed" | "failed" | "cancelled";
}

export function parametersKey(parameters: Record<string, unknown>): string {
  try {
    return JSON.stringify(parameters ?? {});
  } catch {
    return "";
  }
}

function parseAnalysisRecord(raw: unknown): ActiveAnalysisRecord | null {
  if (!raw || typeof raw !== "object") return null;
  try {
    const parsed = raw as ActiveAnalysisRecord;
    if (!parsed?.jobId || !parsed.pathname || !parsed.technique) return null;
    return {
      ...parsed,
      search: parsed.search || "",
      parameters: parsed.parameters || {},
      detached: Boolean(parsed.detached),
    };
  } catch {
    return null;
  }
}

function parseAnalysisRecordJson(raw: string | null): ActiveAnalysisRecord | null {
  if (!raw) return null;
  try {
    return parseAnalysisRecord(JSON.parse(raw));
  } catch {
    return null;
  }
}

export function readActiveAnalysis(): ActiveAnalysisRecord | null {
  return parseAnalysisRecordJson(sessionStorage.getItem(ACTIVE_ANALYSIS_KEY));
}

export function writeActiveAnalysis(record: ActiveAnalysisRecord): void {
  sessionStorage.setItem(ACTIVE_ANALYSIS_KEY, JSON.stringify(record));
}

export function clearActiveAnalysis(): void {
  sessionStorage.removeItem(ACTIVE_ANALYSIS_KEY);
}

function migrateLegacyDetachedInto(queue: ActiveAnalysisRecord[]): ActiveAnalysisRecord[] {
  const legacy = parseAnalysisRecordJson(sessionStorage.getItem(DETACHED_ANALYSIS_KEY));
  if (legacy) {
    sessionStorage.removeItem(DETACHED_ANALYSIS_KEY);
    if (!queue.some((item) => item.jobId === legacy.jobId)) {
      queue = [...queue, { ...legacy, detached: true }];
    }
  }
  return queue;
}

export function readDetachedQueue(): ActiveAnalysisRecord[] {
  let queue: ActiveAnalysisRecord[] = [];
  try {
    const raw = sessionStorage.getItem(DETACHED_QUEUE_KEY);
    if (raw) {
      const parsed = JSON.parse(raw) as unknown;
      if (Array.isArray(parsed)) {
        queue = parsed.map(parseAnalysisRecord).filter((item): item is ActiveAnalysisRecord => Boolean(item));
      }
    }
  } catch {
    queue = [];
  }
  queue = migrateLegacyDetachedInto(queue);
  return queue.map((item) => ({ ...item, detached: true }));
}

export function writeDetachedQueue(queue: ActiveAnalysisRecord[]): void {
  const normalized = queue.map((item) => ({ ...item, detached: true }));
  sessionStorage.setItem(DETACHED_QUEUE_KEY, JSON.stringify(normalized));
  sessionStorage.removeItem(DETACHED_ANALYSIS_KEY);
}

export function clearDetachedQueue(): void {
  sessionStorage.removeItem(DETACHED_QUEUE_KEY);
  sessionStorage.removeItem(DETACHED_ANALYSIS_KEY);
}

/** Compat: lê o primeiro da fila (ou o legado). */
export function readDetachedAnalysis(): ActiveAnalysisRecord | null {
  return readDetachedQueue()[0] ?? null;
}

/** Compat: substitui a fila por um único item. */
export function writeDetachedAnalysis(record: ActiveAnalysisRecord): void {
  writeDetachedQueue([{ ...record, detached: true }]);
}

export function clearDetachedAnalysis(): void {
  clearDetachedQueue();
}

export function enqueueDetached(record: ActiveAnalysisRecord): { ok: true } | { ok: false; reason: "full" } {
  const queue = readDetachedQueue().filter((item) => item.jobId !== record.jobId);
  if (queue.length >= MAX_DETACHED_JOBS) {
    return { ok: false, reason: "full" };
  }
  writeDetachedQueue([...queue, { ...record, detached: true }]);
  return { ok: true };
}

export function removeDetached(jobId: string): ActiveAnalysisRecord | null {
  const queue = readDetachedQueue();
  const found = queue.find((item) => item.jobId === jobId) ?? null;
  if (!found) return null;
  writeDetachedQueue(queue.filter((item) => item.jobId !== jobId));
  return found;
}

export function updateDetached(
  jobId: string,
  patch: Partial<Pick<ActiveAnalysisRecord, "phase" | "outcome" | "saved">>,
): ActiveAnalysisRecord | null {
  const queue = readDetachedQueue();
  let updated: ActiveAnalysisRecord | null = null;
  const next = queue.map((item) => {
    if (item.jobId !== jobId) return item;
    updated = { ...item, ...patch, detached: true };
    return updated;
  });
  if (!updated) return null;
  writeDetachedQueue(next);
  return updated;
}

export function detachedQueueHasRunning(): boolean {
  return readDetachedQueue().some((item) => item.phase === "running" && !item.saved);
}

export function matchesResumeTarget(
  record: ActiveAnalysisRecord,
  pathname: string,
  technique: string,
  evidenceId: string,
  parameters: Record<string, unknown>,
): boolean {
  return (
    !record.saved &&
    record.pathname === pathname &&
    record.technique === technique &&
    record.evidenceId === evidenceId &&
    record.parametersKey === parametersKey(parameters)
  );
}

export function holdAutorun(): void {
  sessionStorage.setItem(HOLD_AUTORUN_KEY, "1");
}

export function clearAutorunHold(): void {
  sessionStorage.removeItem(HOLD_AUTORUN_KEY);
}

export function autorunHeld(): boolean {
  return sessionStorage.getItem(HOLD_AUTORUN_KEY) === "1";
}

export function evidenceDestinationUrl(evidenceId: string, source: string): string {
  const url = new URL(window.location.href);
  url.searchParams.set("evidence", evidenceId);
  url.searchParams.set("source", source);
  url.searchParams.delete("job");
  return `${url.pathname}${url.search}${url.hash}`;
}

export function urlWithoutJob(pathWithSearch: string): string {
  const url = new URL(pathWithSearch, window.location.origin);
  url.searchParams.delete("job");
  return `${url.pathname}${url.search}${url.hash}`;
}

/** URL da tela do job para abrir em outra aba (sessionStorage não é compartilhado). */
export function detachedJobUrl(record: ActiveAnalysisRecord): string {
  const url = new URL(`${record.pathname}${record.search || ""}`, window.location.origin);
  url.searchParams.set("evidence", record.evidenceId);
  if (record.jobId) url.searchParams.set("job", record.jobId);
  return `${url.pathname}${url.search}${url.hash}`;
}
