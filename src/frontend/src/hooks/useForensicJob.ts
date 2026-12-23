import { useCallback, useEffect, useRef, useState } from "react";
import { evidenceDisplayName } from "@/lib/evidenceLabel";
import api from "@/services/api";
import type { Evidence } from "@/types/api";
import { useActiveAnalysis } from "@/context/ActiveAnalysisContext";
import {
  matchesResumeTarget,
  parametersKey,
  readActiveAnalysis,
  readDetachedQueue,
} from "@/lib/activeAnalysisStorage";

export interface ForensicJobState {
  running: boolean;
  currentJobId: string | null;
  result: Record<string, unknown> | null;
  error: string | null;
  progress: number;
  progressLabel: string;
}

export interface RunAnalysisOptions {
  /** Chamado após o job completar (ex.: carregar PNGs/HTML); progresso atinge 100% após o callback. */
  onArtifactsLoaded?: (jobId: string, result: Record<string, unknown>) => Promise<void>;
  /** Tempo maximo de espera pelo job (ms). Padrao 4 min; audio usa 45 min. */
  maxWaitMs?: number;
  /** Mensagem exibida se o polling expirar antes do job concluir. */
  timeoutMessage?: string;
  /** Se false, nao guarda o JSON completo no estado do hook (evita payloads enormes). */
  retainResult?: boolean;
}

const AUDIO_TECHNIQUES = new Set([
  "audio_spectrogram",
  "audio_enf",
  "audio_ltas",
  "audio_levels",
  "audio_dc_local",
  "audio_spoofing_detection",
]);

const ML_TECHNIQUES = new Set([
  "synthetic_image_detection",
  "safire",
  "imdlbenco",
  "videofact",
  "stil_video_detection",
  "lowres_fake_video",
  "truvil",
  "vilocal",
  "presentation_attack_detection",
  "moe_ffd",
  "audio_spoofing_detection",
]);

const CPU_HEAVY_TECHNIQUES = new Set([
  "jpeg_ghosts",
  "copy_move_pca",
]);

function defaultMaxWaitMs(technique: string): number {
  if (AUDIO_TECHNIQUES.has(technique)) {
    return 45 * 60 * 1000;
  }
  if (ML_TECHNIQUES.has(technique)) {
    return 30 * 60 * 1000;
  }
  if (CPU_HEAVY_TECHNIQUES.has(technique)) {
    return 12 * 60 * 1000;
  }
  return 4 * 60 * 1000;
}

function useSmoothProgress() {
  const [progress, setProgress] = useState(0);
  const displayRef = useRef(0);
  const targetRef = useRef(0);
  const rafRef = useRef<number | null>(null);

  const stopLoop = useCallback(() => {
    if (rafRef.current != null) {
      cancelAnimationFrame(rafRef.current);
      rafRef.current = null;
    }
  }, []);

  const tick = useCallback(() => {
    const target = targetRef.current;
    const current = displayRef.current;
    const diff = target - current;

    if (Math.abs(diff) < 0.25) {
      displayRef.current = target;
      setProgress(target);
      rafRef.current = null;
      return;
    }

    displayRef.current += diff * 0.15;
    setProgress(displayRef.current);
    rafRef.current = requestAnimationFrame(tick);
  }, []);

  const setTarget = useCallback(
    (value: number) => {
      const next = Math.max(0, Math.min(100, value));
      if (next <= targetRef.current + 0.01 && next <= displayRef.current + 0.25) {
        targetRef.current = Math.max(targetRef.current, next);
        return;
      }
      targetRef.current = Math.max(targetRef.current, next);
      if (rafRef.current == null) {
        rafRef.current = requestAnimationFrame(tick);
      }
    },
    [tick]
  );

  const reset = useCallback(() => {
    stopLoop();
    displayRef.current = 0;
    targetRef.current = 0;
    setProgress(0);
  }, [stopLoop]);

  return { progress, setTarget, reset, stopLoop };
}

interface JobStatusPayload {
  status: string;
  progress?: number;
  progress_message?: string;
  error_message?: string | null;
  gpu_queue_position?: number | null;
  pending_gpu_jobs?: number | null;
  gpu_queue_message?: string | null;
}

function rememberJobInUrl(jobId: string) {
  const url = new URL(window.location.href);
  if (url.searchParams.get("job") === jobId) return;
  url.searchParams.set("job", jobId);
  window.history.replaceState(window.history.state, "", `${url.pathname}${url.search}${url.hash}`);
  window.dispatchEvent(new PopStateEvent("popstate"));
}

async function findResumableJobId(
  evidenceId: string,
  technique: string,
  parameters: Record<string, unknown>,
): Promise<string | null> {
  const pathname = window.location.pathname;
  const stored = readActiveAnalysis();
  if (stored && matchesResumeTarget(stored, pathname, technique, evidenceId, parameters)) {
    return stored.jobId;
  }
  const fromQuery = new URLSearchParams(window.location.search).get("job");
  if (!fromQuery) return null;
  try {
    const res = await api.get<{
      technique?: string;
      evidence_id?: string;
      parameters?: Record<string, unknown>;
      status?: string;
    }>(`/analysis/${fromQuery}`);
    const job = res.data;
    if (
      job.technique === technique &&
      String(job.evidence_id) === evidenceId &&
      parametersKey(job.parameters || {}) === parametersKey(parameters) &&
      job.status !== "failed" &&
      job.status !== "cancelled"
    ) {
      return fromQuery;
    }
  } catch {
    return null;
  }
  return null;
}

export function useForensicJob() {
  const { publish, clear, reattach, record, releaseEpoch } = useActiveAnalysis();
  const resumeAttempted = useRef(false);
  const runGenRef = useRef(0);
  const abandonedRef = useRef(false);
  const followJobRef = useRef<string | null>(null);
  const handledReleaseEpoch = useRef(releaseEpoch);
  const [running, setRunning] = useState(false);
  const [currentJobId, setCurrentJobId] = useState<string | null>(null);
  const [result, setResult] = useState<Record<string, unknown> | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [progressLabel, setProgressLabel] = useState("");
  const { progress, setTarget, reset: resetProgress, stopLoop } = useSmoothProgress();

  const applyBackendProgress = useCallback(
    (data: JobStatusPayload) => {
      const pct = typeof data.progress === "number" ? data.progress : 0;
      setTarget(pct);
      if (data.status === "pending" && data.gpu_queue_message) {
        setProgressLabel(data.gpu_queue_message);
      } else if (data.progress_message) {
        setProgressLabel(data.progress_message);
      }
    },
    [setTarget]
  );

  const fetchResultBlob = useCallback(async (jobId: string, filename: string): Promise<Blob | null> => {
    try {
      const response = await api.get(
        `/analysis/${jobId}/result/file?filename=${encodeURIComponent(filename)}`,
        { responseType: "blob" }
      );
      return response.data as Blob;
    } catch {
      return null;
    }
  }, []);

  const fetchResultText = useCallback(
    async (jobId: string, filename: string): Promise<string | null> => {
      const blob = await fetchResultBlob(jobId, filename);
      if (!blob) return null;
      try {
        return await blob.text();
      } catch {
        return null;
      }
    },
    [fetchResultBlob]
  );

  const fetchResultJson = useCallback(
    async <T>(jobId: string, filename: string): Promise<T | null> => {
      const text = await fetchResultText(jobId, filename);
      if (!text) return null;
      try {
        return JSON.parse(text) as T;
      } catch {
        return null;
      }
    },
    [fetchResultText]
  );

  const fetchImage = useCallback(
    async (jobId: string, filename: string): Promise<string | null> => {
      const blob = await fetchResultBlob(jobId, filename);
      if (!blob) return null;
      return URL.createObjectURL(blob);
    },
    [fetchResultBlob]
  );

  const readJobOutcome = useCallback(
    async (jobId: string): Promise<Record<string, unknown> | null> => {
      const res = await api.get<JobStatusPayload>(`/analysis/${jobId}`);
      applyBackendProgress(res.data);
      if (res.data.status === "completed") {
        setTarget(99);
        const detail = await api.get(`/analysis/${jobId}/result`);
        return detail.data as Record<string, unknown>;
      }
      if (res.data.status === "failed") {
        throw new Error(res.data.error_message || "Job falhou");
      }
      if (res.data.status === "cancelled") {
        throw new Error(res.data.error_message || "Analise cancelada");
      }
      return null;
    },
    [applyBackendProgress, setTarget],
  );

  const pollResult = useCallback(
    async (
      jobId: string,
      maxWaitMs = 4 * 60 * 1000,
      pollIntervalMs = 400,
      timeoutMessage?: string,
      shouldContinue?: () => boolean,
    ): Promise<Record<string, unknown> | null> => {
      const intervalMs = pollIntervalMs;
      const infinite = !Number.isFinite(maxWaitMs) || maxWaitMs <= 0;
      const maxAttempts = infinite
        ? Number.MAX_SAFE_INTEGER
        : Math.max(1, Math.ceil(maxWaitMs / intervalMs));
      if (shouldContinue && !shouldContinue()) return null;
      const immediate = await readJobOutcome(jobId);
      if (immediate || (shouldContinue && !shouldContinue())) return immediate;
      for (let i = 0; i < maxAttempts; i++) {
        if (shouldContinue && !shouldContinue()) return null;
        await new Promise((r) => setTimeout(r, intervalMs));
        if (shouldContinue && !shouldContinue()) return null;
        const outcome = await readJobOutcome(jobId);
        if (outcome) return outcome;
      }
      if (infinite) {
        throw new Error("Job interrompido inesperadamente durante a espera.");
      }
      const minutes = Math.round(maxWaitMs / 60000);
      throw new Error(
        timeoutMessage ||
          `Timeout aguardando resultado (${minutes} min). ` +
            "O job pode ainda estar em processamento; verifique os resultados do caso em instantes.",
      );
    },
    [readJobOutcome]
  );

  const releaseLocalFollow = useCallback(() => {
    abandonedRef.current = true;
    runGenRef.current += 1;
    followJobRef.current = null;
    setRunning(false);
    setCurrentJobId(null);
    setResult(null);
    setError(null);
    stopLoop();
    resetProgress();
    setProgressLabel("");
  }, [resetProgress, stopLoop]);

  // "Deixar seguir" sinaliza releaseEpoch — solta Processando mesmo com race no record.
  useEffect(() => {
    if (releaseEpoch === handledReleaseEpoch.current) return;
    handledReleaseEpoch.current = releaseEpoch;
    if (running || followJobRef.current) {
      releaseLocalFollow();
    }
  }, [releaseEpoch, running, releaseLocalFollow]);

  useEffect(() => {
    if (!running && !followJobRef.current) return;
    // Só solta se já havia job em follow: record=null no intervalo setRunning→publish NÃO deve abortar.
    if (!record) {
      if (followJobRef.current) {
        releaseLocalFollow();
      }
      return;
    }
    if (record.detached) {
      if (!followJobRef.current || record.jobId === followJobRef.current) {
        releaseLocalFollow();
      }
      return;
    }
    if (followJobRef.current && record.jobId !== followJobRef.current) {
      releaseLocalFollow();
    }
  }, [record, running, releaseLocalFollow]);

  const runAnalysis = useCallback(
    async (
      evidenceId: string,
      technique: string,
      parameters: Record<string, unknown>,
      options?: RunAnalysisOptions
    ) => {
      const gen = ++runGenRef.current;
      abandonedRef.current = false;
      followJobRef.current = null;
      const stillFollowing = () => !abandonedRef.current && gen === runGenRef.current;

      setRunning(true);
      setError(null);
      setResult(null);
      setCurrentJobId(null);
      resetProgress();

      const storedBefore = readActiveAnalysis();
      let evidenceLabel =
        storedBefore?.evidenceId === evidenceId ? storedBefore.evidenceLabel : undefined;
      if (!evidenceLabel) {
        try {
          const meta = await api.get<Evidence>(`/evidences/${evidenceId}`);
          if (meta.data.original_filename) evidenceLabel = evidenceDisplayName(meta.data);
        } catch {
          /* a fila ainda funciona sem o nome */
        }
      }

      const baseRecord = {
        jobId: "",
        pathname: window.location.pathname,
        technique,
        evidenceId,
        evidenceLabel,
        parametersKey: parametersKey(parameters),
        parameters,
        search: window.location.search,
        detached: false,
      };

      try {
        let jobId: string | null = null;
        const stored = storedBefore;
        const resumingStored =
          Boolean(stored) &&
          matchesResumeTarget(stored!, window.location.pathname, technique, evidenceId, parameters) &&
          (stored!.phase === "running" || stored!.phase === "completed");
        if (resumingStored) {
          jobId = stored!.jobId;
        } else {
          jobId = await findResumableJobId(evidenceId, technique, parameters);
        }
        resumeAttempted.current = true;

        const loadingFinished = Boolean(jobId) && resumingStored && stored!.phase === "completed";

        if (!jobId) {
          setProgressLabel("Enviando analise…");
          setTarget(3);
          const response = await api.post("/analysis", {
            evidence_id: evidenceId,
            technique,
            parameters,
          });
          jobId = response.data.job_id as string;
          if (typeof response.data.progress === "number") {
            setTarget(response.data.progress);
          }
          if (response.data.progress_message) {
            setProgressLabel(response.data.progress_message);
          } else {
            setProgressLabel("Aguardando inicio do processamento…");
          }
        } else if (loadingFinished) {
          setProgressLabel("Carregando resultados na interface…");
          setTarget(90);
        } else {
          setProgressLabel("Retomando analise em andamento…");
          setTarget(3);
        }
        if (!stillFollowing()) return;
        setCurrentJobId(jobId);
        followJobRef.current = jobId;
        rememberJobInUrl(jobId);
        const activeNow = readActiveAnalysis();
        const resumingThisJob =
          Boolean(activeNow) &&
          activeNow!.technique === technique &&
          activeNow!.evidenceId === evidenceId &&
          activeNow!.parametersKey === parametersKey(parameters) &&
          (activeNow!.detached || activeNow!.phase === "completed");
        if (!activeNow?.detached || resumingThisJob) reattach();
        if (!stillFollowing()) return;
        publish({
          ...baseRecord,
          jobId,
          search: window.location.search,
          phase: loadingFinished ? "completed" : "running",
          saved: false,
          detached: false,
          outcome: loadingFinished ? "completed" : undefined,
        });
        // detach entre o check e o publish pode ter enfileirado este job — não seguir preso.
        if (!stillFollowing() || readDetachedQueue().some((item) => item.jobId === jobId)) {
          releaseLocalFollow();
          return;
        }

        const waitMs = options?.maxWaitMs ?? defaultMaxWaitMs(technique);
        const pollMs = ML_TECHNIQUES.has(technique) ? 250 : 400;
        const jobResult = await pollResult(jobId, waitMs, pollMs, options?.timeoutMessage, stillFollowing);
        if (!stillFollowing()) return;

        if (jobResult?.success === false) {
          throw new Error(String(jobResult.error || "Analise falhou"));
        }

        setProgressLabel("Carregando resultados na interface…");
        setTarget(99);

        if (options?.onArtifactsLoaded && jobResult) {
          await options.onArtifactsLoaded(jobId, jobResult);
        }
        if (!stillFollowing()) return;

        if (options?.retainResult !== false) {
          setResult(jobResult);
        } else {
          setResult(null);
        }
        setTarget(100);
        setProgressLabel("Concluido");
        if (!stillFollowing()) return;
        publish({
          ...baseRecord,
          jobId,
          search: window.location.search,
          phase: "completed",
          saved: false,
          detached: false,
        });
        if (!stillFollowing() || readDetachedQueue().some((item) => item.jobId === jobId)) {
          releaseLocalFollow();
          return;
        }

        await new Promise((r) => setTimeout(r, 350));

        return { jobId, result: jobResult };
      } catch (err: unknown) {
        if (!stillFollowing()) return;
        const message =
          (err as { response?: { data?: { detail?: string } } })?.response?.data?.detail ||
          (err instanceof Error ? err.message : "Erro ao executar analise");
        setError(message);
        clear();
        throw err;
      } finally {
        if (gen !== runGenRef.current) return;
        followJobRef.current = null;
        setRunning(false);
        stopLoop();
        setTimeout(() => {
          if (gen !== runGenRef.current) return;
          resetProgress();
          setProgressLabel("");
        }, 700);
      }
    },
    [clear, pollResult, publish, reattach, releaseLocalFollow, resetProgress, setTarget, stopLoop]
  );

  const reset = useCallback(() => {
    const active = readActiveAnalysis();
    // Após "deixar seguir" o ativo já foi para a fila; ainda assim solta Processando…
    if (followJobRef.current || running) {
      releaseLocalFollow();
    }
    setResult(null);
    setError(null);
    setCurrentJobId(null);
    resetProgress();
    setProgressLabel("");
    // Mantém job concluído nesta tela recuperável; a fila detached é outra chave.
    if (active?.phase === "completed" && !active.saved) return;
    if (!active || active.phase !== "running") clear();
  }, [clear, releaseLocalFollow, resetProgress, running]);

  /** Limpa estado da execução atual sem apagar histórico por aba no hub. */
  const clearRunDisplay = useCallback(() => {
    setResult(null);
    setError(null);
    setCurrentJobId(null);
  }, []);

  return {
    running,
    currentJobId,
    result,
    error,
    progress,
    progressLabel,
    runAnalysis,
    fetchImage,
    fetchResultText,
    fetchResultJson,
    reset,
    clearRunDisplay,
    setError,
  };
}
