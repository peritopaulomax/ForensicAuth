import { useCallback, useEffect, useRef, useState } from "react";
import { useImageGroupSession } from "@/context/ImageGroupSessionContext";
import { useActiveAnalysis } from "@/context/ActiveAnalysisContext";
import { evidenceDestinationUrl } from "@/lib/activeAnalysisStorage";

/**
 * Evidência local (página dedicada) ou compartilhada (aba dentro do grupo de análise).
 * Quando embutido (ImageGroupSession / media-group), chama `applyEvidence` sempre que a evidência do grupo mudar.
 */
export function useGroupAwareEvidence(
  caseId: string,
  applyEvidence: (id: string, source: "original" | "derivative") => void,
) {
  const groupSession = useImageGroupSession();
  const embedded = groupSession != null;
  const { requestAction, record, followEpoch } = useActiveAnalysis();
  const handledFollowEpoch = useRef(followEpoch);

  const [localEvidence, setLocalEvidence] = useState<string | null>(() => {
    if (typeof window === "undefined") return null;
    return new URLSearchParams(window.location.search).get("evidence");
  });
  const [localSource, setLocalSource] = useState<"original" | "derivative">(() => {
    if (typeof window === "undefined") return "original";
    return new URLSearchParams(window.location.search).get("source") === "derivative" ? "derivative" : "original";
  });

  const evidenceId = embedded ? groupSession.evidenceId : localEvidence;
  const selectionSource = embedded ? groupSession.selectionSource : localSource;

  const appliedKeyRef = useRef<string | null>(null);

  useEffect(() => {
    if (!embedded || !groupSession.evidenceId) return;
    const key = `${groupSession.evidenceId}:${groupSession.selectionSource}`;
    if (appliedKeyRef.current === key) return;
    appliedKeyRef.current = key;
    applyEvidence(groupSession.evidenceId, groupSession.selectionSource);
  }, [embedded, groupSession?.evidenceId, groupSession?.selectionSource, applyEvidence]);

  const onSelectEvidence = useCallback(
    (id: string, source: "original" | "derivative" = "original") => {
      if (embedded) return;
      const apply = () => {
        setLocalEvidence(id);
        setLocalSource(source);
        applyEvidence(id, source);
      };
      if (evidenceId && evidenceId !== id) {
        requestAction(apply, evidenceDestinationUrl(id, source));
        return;
      }
      apply();
    },
    [embedded, applyEvidence, evidenceId, requestAction],
  );

  useEffect(() => {
    if (!embedded) {
      const params = new URLSearchParams(window.location.search);
      setLocalEvidence(params.get("evidence"));
      setLocalSource(params.get("source") === "derivative" ? "derivative" : "original");
      appliedKeyRef.current = null;
    }
  }, [caseId, embedded]);

  // Só ao reassumir (Voltar / Ver resultado): uma vez. Depois a troca de imagem fica livre.
  useEffect(() => {
    if (embedded) return;
    if (followEpoch === handledFollowEpoch.current) return;
    if (!record || record.saved || record.detached) return;
    if (record.phase !== "running" && record.phase !== "completed") return;
    if (record.pathname !== window.location.pathname) return;
    handledFollowEpoch.current = followEpoch;
    const source = new URLSearchParams(record.search || "").get("source") === "derivative" ? "derivative" : "original";
    setLocalEvidence(record.evidenceId);
    setLocalSource(source);
    applyEvidence(record.evidenceId, source);
  }, [embedded, followEpoch, record, applyEvidence]);

  return {
    embedded,
    showEvidencePicker: !embedded,
    showPageShell: !embedded,
    evidenceId,
    selectionSource,
    onSelectEvidence,
    groupId: groupSession?.groupId ?? null,
  };
}
