import { useEffect, useMemo, useState } from "react";
import { useBlocker } from "react-router-dom";
import AnalysisLeaveModal from "@/components/AnalysisLeaveModal";
import { useActiveAnalysis } from "@/context/ActiveAnalysisContext";
import {
  detachedJobUrl,
  MAX_DETACHED_JOBS,
  urlWithoutJob,
  type ActiveAnalysisRecord,
} from "@/lib/activeAnalysisStorage";
import { evidenceDisplayName } from "@/lib/evidenceLabel";
import api from "@/services/api";
import type { Evidence } from "@/types/api";
import { cancelAnalysisJob } from "@/services/analysis";

export default function AnalysisNavigationGuard() {
  const {
    phase,
    record,
    queue,
    pendingAction,
    dismissPending,
    confirmPending,
    clear,
    dismissDetached,
    detach,
    claimDetached,
    markDetachedFinished,
  } = useActiveAnalysis();
  const [cancellingId, setCancellingId] = useState<string | null>(null);
  const [queueProgress, setQueueProgress] = useState<Record<string, number>>({});
  const [evidenceNames, setEvidenceNames] = useState<Record<string, string>>({});
  const [queueFullMessage, setQueueFullMessage] = useState(false);
  const blocker = useBlocker(({ currentLocation, nextLocation }) => {
    if (!phase) return false;
    if (currentLocation.pathname !== nextLocation.pathname) return true;
    const current = new URLSearchParams(currentLocation.search);
    const next = new URLSearchParams(nextLocation.search);
    current.delete("job");
    next.delete("job");
    current.delete("evidence");
    next.delete("evidence");
    current.delete("source");
    next.delete("source");
    return current.toString() !== next.toString() || currentLocation.hash !== nextLocation.hash;
  });

  const bannerItems = useMemo(
    () => queue.filter((item) => !item.saved),
    [queue],
  );

  useEffect(() => {
    if (!phase) return;
    const onBeforeUnload = (event: BeforeUnloadEvent) => {
      event.preventDefault();
      event.returnValue = "";
    };
    window.addEventListener("beforeunload", onBeforeUnload);
    return () => window.removeEventListener("beforeunload", onBeforeUnload);
  }, [phase]);

  useEffect(() => {
    if (phase) return;
    if (pendingAction) confirmPending();
    if (blocker.state === "blocked") blocker.proceed();
  }, [phase, pendingAction, blocker, confirmPending]);

  useEffect(() => {
    const missing = bannerItems
      .filter((item) => !item.evidenceLabel && !evidenceNames[item.evidenceId])
      .map((item) => item.evidenceId);
    const unique = [...new Set(missing)];
    if (unique.length === 0) return;
    let cancelled = false;
    void Promise.all(
      unique.map(async (evidenceId) => {
        try {
          const res = await api.get<Evidence>(`/evidences/${evidenceId}`);
          if (cancelled || !res.data.original_filename) return;
          setEvidenceNames((prev) => ({ ...prev, [evidenceId]: evidenceDisplayName(res.data) }));
        } catch {
          /* mantém a fila sem o nome */
        }
      }),
    );
    return () => {
      cancelled = true;
    };
  }, [bannerItems, evidenceNames]);

  useEffect(() => {
    const runningIds = bannerItems.filter((item) => item.phase === "running").map((item) => item.jobId);
    if (runningIds.length === 0) {
      setQueueProgress({});
      return;
    }
    let cancelled = false;
    const tick = async () => {
      await Promise.all(
        runningIds.map(async (jobId) => {
          try {
            const res = await api.get<{ status?: string; progress?: number }>(`/analysis/${jobId}`);
            if (cancelled) return;
            if (typeof res.data.progress === "number") {
              setQueueProgress((prev) => ({ ...prev, [jobId]: res.data.progress as number }));
            }
            if (res.data.status === "completed" || res.data.status === "failed" || res.data.status === "cancelled") {
              markDetachedFinished(jobId, res.data.status);
            }
          } catch {
            /* a faixa permanece até a próxima leitura */
          }
        }),
      );
    };
    void tick();
    const timer = window.setInterval(() => void tick(), 2000);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, [bannerItems, markDetachedFinished]);

  const blocked = blocker.state === "blocked" || pendingAction != null;

  const openInNewTab = (item: ActiveAnalysisRecord) => {
    const claimed = claimDetached(item.jobId) ?? item;
    const href = detachedJobUrl(claimed);
    window.open(href, "_blank", "noopener,noreferrer");
  };

  const banner =
    bannerItems.length > 0 && !blocked ? (
      <div
        role="status"
        style={{
          position: "fixed",
          top: 0,
          left: 0,
          right: 0,
          zIndex: 70,
          padding: "0.4rem 0.75rem",
          background: "#1e3a5f",
          color: "#fff",
          fontSize: "0.78rem",
          display: "flex",
          flexDirection: "column",
          gap: "0.35rem",
          alignItems: "stretch",
        }}
      >
        <div style={{ textAlign: "center", opacity: 0.9 }}>
          Jobs em segundo plano ({bannerItems.length}/{MAX_DETACHED_JOBS}). Resultados abrem em nova aba.
        </div>
        {bannerItems.map((item) => {
          const finished = item.phase === "completed";
          const progress = queueProgress[item.jobId];
          const fileName = item.evidenceLabel || evidenceNames[item.evidenceId] || "arquivo";
          const shortName = fileName.length > 42 ? `${fileName.slice(0, 39)}…` : fileName;
          const status =
            item.outcome === "failed"
              ? "falhou"
              : item.outcome === "cancelled"
                ? "cancelada"
                : finished
                  ? "concluída"
                  : `em processamento${progress != null ? ` · ${Math.round(progress)}%` : ""}`;
          return (
            <div
              key={item.jobId}
              style={{
                display: "flex",
                gap: "0.6rem",
                justifyContent: "center",
                alignItems: "center",
                flexWrap: "wrap",
              }}
            >
              <span title={`${fileName} · ${item.technique}`}>
                <strong style={{ fontWeight: 600 }}>{shortName}</strong>
                {" · "}
                {item.technique}
                {" · "}
                {status}
              </span>
              {(finished && item.outcome !== "failed" && item.outcome !== "cancelled") || item.phase === "running" ? (
                <button type="button" onClick={() => openInNewTab(item)} style={bannerButton}>
                  {finished ? "Ver resultado" : "Voltar"}
                </button>
              ) : null}
              {finished ? (
                <button type="button" onClick={() => dismissDetached(item.jobId)} style={bannerButton}>
                  Dispensar
                </button>
              ) : (
                <button
                  type="button"
                  disabled={cancellingId === item.jobId}
                  onClick={() => {
                    setCancellingId(item.jobId);
                    void cancelAnalysisJob(item.jobId)
                      .catch(() => undefined)
                      .finally(() => setCancellingId(null));
                  }}
                  style={bannerButton}
                >
                  {cancellingId === item.jobId ? "Cancelando…" : "Cancelar"}
                </button>
              )}
            </div>
          );
        })}
      </div>
    ) : phase === "running" && !blocked ? (
      <div
        role="status"
        style={{
          position: "fixed",
          top: 0,
          left: 0,
          right: 0,
          zIndex: 70,
          padding: "0.35rem 0.75rem",
          background: "#1e3a5f",
          color: "#fff",
          fontSize: "0.78rem",
          textAlign: "center",
        }}
      >
        Análise em andamento nesta tela.
      </div>
    ) : null;

  if (!blocked || !phase) return banner;

  const stay = () => {
    setQueueFullMessage(false);
    dismissPending();
    if (blocker.state === "blocked") blocker.reset();
  };

  const destination =
    blocker.state === "blocked" && blocker.location
      ? urlWithoutJob(`${blocker.location.pathname}${blocker.location.search}${blocker.location.hash}`)
      : pendingAction?.openUrl;

  const openTab = destination
    ? () => {
        window.open(destination, "_blank", "noopener,noreferrer");
        stay();
      }
    : undefined;

  const leave = async (cancelJob: boolean) => {
    setCancellingId(record?.jobId ?? "leave");
    setQueueFullMessage(false);
    try {
      if (cancelJob && record?.jobId && phase === "running") {
        await cancelAnalysisJob(record.jobId);
        clear();
      } else {
        const ok = detach();
        if (!ok) {
          setQueueFullMessage(true);
          setCancellingId(null);
          return;
        }
      }
      if (pendingAction) confirmPending();
      if (blocker.state === "blocked") blocker.proceed();
    } catch {
      setCancellingId(null);
      return;
    }
    setCancellingId(null);
  };

  return (
    <>
      {banner}
      <AnalysisLeaveModal
        cancelling={cancellingId != null}
        onStay={stay}
        onOpenTab={openTab}
        onLeave={(cancelJob) => void leave(cancelJob)}
      />
      {queueFullMessage ? (
        <div
          role="alert"
          style={{
            position: "fixed",
            bottom: "1rem",
            left: "50%",
            transform: "translateX(-50%)",
            zIndex: 90,
            background: "#7f1d1d",
            color: "#fff",
            padding: "0.55rem 0.85rem",
            borderRadius: 6,
            fontSize: "0.82rem",
            maxWidth: "min(520px, 92vw)",
            textAlign: "center",
          }}
        >
          Já há {MAX_DETACHED_JOBS} jobs em segundo plano. Dispense ou cancele um na faixa antes de deixar outro seguir.
        </div>
      ) : null}
    </>
  );
}

const bannerButton = {
  border: "1px solid rgba(255,255,255,0.45)",
  background: "transparent",
  color: "#fff",
  borderRadius: 4,
  padding: "0.1rem 0.45rem",
  cursor: "pointer",
  fontSize: "0.75rem",
} as const;
