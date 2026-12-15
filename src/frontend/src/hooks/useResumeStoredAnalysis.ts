import { useEffect, useRef } from "react";
import { useActiveAnalysis } from "@/context/ActiveAnalysisContext";
import { matchesResumeTarget, readActiveAnalysis } from "@/lib/activeAnalysisStorage";

/**
 * Ao montar a tela, retoma o job gravado (ou o `?job=` da URL em nova aba)
 * quando técnica, evidência e parâmetros coincidem. Não inicia análise nova.
 */
export function useResumeStoredAnalysis(
  ready: boolean,
  technique: string | null | undefined,
  evidenceId: string | null | undefined,
  parameters: Record<string, unknown>,
  resume: () => void,
): void {
  const started = useRef(false);
  const resumeRef = useRef(resume);
  resumeRef.current = resume;
  const parametersRef = useRef(parameters);
  parametersRef.current = parameters;
  const { record, followEpoch } = useActiveAnalysis();
  const handledEpoch = useRef(followEpoch);

  useEffect(() => {
    if (!ready || !technique || !evidenceId || started.current) return;
    const stored = readActiveAnalysis();
    if (stored && !stored.detached) {
      if (!matchesResumeTarget(stored, window.location.pathname, technique, evidenceId, parametersRef.current)) {
        return;
      }
      started.current = true;
      resumeRef.current();
      return;
    }
    // Nova aba: sessionStorage vazio; a URL traz o job a carregar.
    const jobFromQuery = new URLSearchParams(window.location.search).get("job");
    if (!jobFromQuery) return;
    started.current = true;
    resumeRef.current();
  }, [ready, technique, evidenceId, parameters]);

  useEffect(() => {
    if (followEpoch === handledEpoch.current) return;
    if (!ready || !technique || !evidenceId || !record || record.detached || record.saved) return;
    if (record.phase !== "running" && record.phase !== "completed") return;
    if (!matchesResumeTarget(record, window.location.pathname, technique, evidenceId, parametersRef.current)) {
      return;
    }
    handledEpoch.current = followEpoch;
    started.current = true;
    resumeRef.current();
  }, [followEpoch, record, ready, technique, evidenceId, parameters]);
}
