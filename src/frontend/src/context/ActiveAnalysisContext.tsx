import { createContext, useCallback, useContext, useMemo, useRef, useState, type ReactNode } from "react";
import {
  clearActiveAnalysis,
  clearAutorunHold,
  clearDetachedQueue,
  detachedQueueHasRunning,
  enqueueDetached,
  holdAutorun,
  MAX_DETACHED_JOBS,
  readActiveAnalysis,
  readDetachedQueue,
  removeDetached,
  updateDetached,
  writeActiveAnalysis,
  type ActiveAnalysisPhase,
  type ActiveAnalysisRecord,
} from "@/lib/activeAnalysisStorage";

export type AnalysisGuardPhase = "running" | "unsaved" | null;

export interface PendingAnalysisAction {
  run: () => void;
  openUrl?: string;
}

interface ActiveAnalysisContextValue {
  record: ActiveAnalysisRecord | null;
  /** Fila de jobs deixados em segundo plano (rodando ou aguardando Ver resultado). */
  queue: ActiveAnalysisRecord[];
  /** Compat: primeiro item da fila. */
  background: ActiveAnalysisRecord | null;
  phase: AnalysisGuardPhase;
  followEpoch: number;
  /** Incrementa ao "deixar seguir" — hooks soltam Processando sem depender de race no record. */
  releaseEpoch: number;
  pendingAction: PendingAnalysisAction | null;
  maxDetachedJobs: number;
  publish: (record: ActiveAnalysisRecord) => void;
  markSaved: () => void;
  clear: () => void;
  clearDetached: () => void;
  dismissDetached: (jobId: string) => void;
  /** Enfileira o job ativo e libera a tela. false se a fila estiver cheia. */
  detach: () => boolean;
  reattach: () => void;
  /** Remove da fila e devolve o registro (para montar a URL da nova aba). */
  claimDetached: (jobId: string) => ActiveAnalysisRecord | null;
  markDetachedFinished: (jobId: string, outcome: "completed" | "failed" | "cancelled") => void;
  requestAction: (action: () => void, openUrl?: string) => boolean;
  dismissPending: () => void;
  confirmPending: () => void;
}

const ActiveAnalysisContext = createContext<ActiveAnalysisContextValue | null>(null);

function phaseOf(record: ActiveAnalysisRecord | null): AnalysisGuardPhase {
  if (!record || record.saved || record.detached) return null;
  if (record.phase === "running") return "running";
  return null;
}

export function ActiveAnalysisProvider({ children }: { children: ReactNode }) {
  const [record, setRecord] = useState<ActiveAnalysisRecord | null>(() => {
    const active = readActiveAnalysis();
    // Job já detached na chave ativa: move para a fila e libera a tela.
    if (active?.detached && !active.saved) {
      enqueueDetached(active);
      clearActiveAnalysis();
      return null;
    }
    return active;
  });
  const [queue, setQueue] = useState<ActiveAnalysisRecord[]>(() => readDetachedQueue());
  const [followEpoch, setFollowEpoch] = useState(0);
  const [releaseEpoch, setReleaseEpoch] = useState(0);
  const [pendingAction, setPendingAction] = useState<PendingAnalysisAction | null>(null);
  const recordRef = useRef(record);
  recordRef.current = record;

  const refreshQueue = useCallback(() => {
    setQueue(readDetachedQueue());
  }, []);

  const publish = useCallback((next: ActiveAnalysisRecord) => {
    const normalized = { ...next, detached: Boolean(next.detached) };
    // Job já enfileirado ("deixar seguir"): atualiza a fila, não reprende a tela.
    const queued = readDetachedQueue();
    if (queued.some((item) => item.jobId === normalized.jobId)) {
      updateDetached(normalized.jobId, {
        phase: normalized.phase,
        outcome: normalized.outcome,
        saved: normalized.saved,
      });
      setQueue(readDetachedQueue());
      if (recordRef.current?.jobId === normalized.jobId) {
        clearActiveAnalysis();
        setRecord(null);
      }
      return;
    }
    const current = recordRef.current;
    if (
      current?.detached &&
      !current.saved &&
      current.jobId &&
      current.jobId !== normalized.jobId
    ) {
      enqueueDetached(current);
      refreshQueue();
    }
    writeActiveAnalysis(normalized);
    setRecord(normalized);
  }, [refreshQueue]);

  const markSaved = useCallback(() => {
    setRecord((current) => {
      if (!current) return current;
      const next = { ...current, saved: true };
      writeActiveAnalysis(next);
      return next;
    });
  }, []);

  const clear = useCallback(() => {
    clearActiveAnalysis();
    if (!detachedQueueHasRunning()) clearAutorunHold();
    setRecord(null);
  }, []);

  const clearDetached = useCallback(() => {
    clearDetachedQueue();
    setQueue([]);
    const active = readActiveAnalysis();
    if (!active || active.phase !== "running" || active.saved) clearAutorunHold();
  }, []);

  const dismissDetached = useCallback((jobId: string) => {
    removeDetached(jobId);
    const next = readDetachedQueue();
    setQueue(next);
    if (!next.some((item) => item.phase === "running") && !readActiveAnalysis()?.phase) {
      clearAutorunHold();
    }
  }, []);

  const detach = useCallback((): boolean => {
    const current = recordRef.current;
    if (!current || current.saved) {
      clearActiveAnalysis();
      setRecord(null);
      setReleaseEpoch((value) => value + 1);
      return true;
    }
    const queued = readDetachedQueue();
    if (!queued.some((item) => item.jobId === current.jobId) && queued.length >= MAX_DETACHED_JOBS) {
      return false;
    }
    holdAutorun();
    enqueueDetached({ ...current, detached: true });
    clearActiveAnalysis();
    setRecord(null);
    setQueue(readDetachedQueue());
    setReleaseEpoch((value) => value + 1);
    return true;
  }, []);

  const reattach = useCallback(() => {
    clearAutorunHold();
    const current = recordRef.current;
    if (!current?.detached) return;
    const next = { ...current, detached: false };
    writeActiveAnalysis(next);
    setRecord(next);
    setFollowEpoch((value) => value + 1);
  }, []);

  const claimDetached = useCallback((jobId: string) => {
    const claimed = removeDetached(jobId);
    setQueue(readDetachedQueue());
    if (!detachedQueueHasRunning()) clearAutorunHold();
    return claimed;
  }, []);

  const markDetachedFinished = useCallback((jobId: string, outcome: "completed" | "failed" | "cancelled") => {
    updateDetached(jobId, { phase: "completed", outcome });
    setQueue(readDetachedQueue());
    if (!detachedQueueHasRunning()) clearAutorunHold();
  }, []);

  const requestAction = useCallback(
    (action: () => void, openUrl?: string) => {
      if (!phaseOf(record)) {
        setPendingAction(null);
        action();
        return false;
      }
      setPendingAction({ run: action, openUrl });
      return true;
    },
    [record],
  );

  const dismissPending = useCallback(() => setPendingAction(null), []);

  const confirmPending = useCallback(() => {
    const action = pendingAction;
    setPendingAction(null);
    action?.run();
  }, [pendingAction]);

  const value = useMemo<ActiveAnalysisContextValue>(
    () => ({
      record,
      queue,
      background: queue[0] ?? null,
      phase: phaseOf(record),
      followEpoch,
      releaseEpoch,
      pendingAction,
      maxDetachedJobs: MAX_DETACHED_JOBS,
      publish,
      markSaved,
      clear,
      clearDetached,
      dismissDetached,
      detach,
      reattach,
      claimDetached,
      markDetachedFinished,
      requestAction,
      dismissPending,
      confirmPending,
    }),
    [
      record,
      queue,
      followEpoch,
      releaseEpoch,
      pendingAction,
      publish,
      markSaved,
      clear,
      clearDetached,
      dismissDetached,
      detach,
      reattach,
      claimDetached,
      markDetachedFinished,
      requestAction,
      dismissPending,
      confirmPending,
    ],
  );

  return <ActiveAnalysisContext.Provider value={value}>{children}</ActiveAnalysisContext.Provider>;
}

export function useActiveAnalysis(): ActiveAnalysisContextValue {
  const ctx = useContext(ActiveAnalysisContext);
  if (!ctx) {
    return {
      record: null,
      queue: [],
      background: null,
      phase: null,
      followEpoch: 0,
      releaseEpoch: 0,
      pendingAction: null,
      maxDetachedJobs: MAX_DETACHED_JOBS,
      publish: () => undefined,
      markSaved: () => undefined,
      clear: () => undefined,
      clearDetached: () => undefined,
      dismissDetached: () => undefined,
      detach: () => true,
      reattach: () => undefined,
      claimDetached: () => null,
      markDetachedFinished: () => undefined,
      requestAction: (action) => {
        action();
        return false;
      },
      dismissPending: () => undefined,
      confirmPending: () => undefined,
    };
  }
  return ctx;
}

export function publishAnalysisPhase(
  publish: (record: ActiveAnalysisRecord) => void,
  base: Omit<ActiveAnalysisRecord, "phase" | "saved" | "detached" | "search" | "parameters"> & {
    parameters?: Record<string, unknown>;
    search?: string;
  },
  phase: ActiveAnalysisPhase,
): void {
  publish({
    ...base,
    search: base.search ?? window.location.search,
    parameters: base.parameters ?? {},
    phase,
    saved: false,
    detached: false,
  });
}
