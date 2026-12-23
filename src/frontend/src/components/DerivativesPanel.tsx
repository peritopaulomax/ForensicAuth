import { useCallback, useEffect, useMemo, useState } from "react";
import { downloadEvidenceFile, listCaseDerivatives } from "@/services/evidence";
import HexJumpLink from "@/components/hex/HexJumpLink";
import ConfirmDestructiveDeleteModal from "@/components/ConfirmDestructiveDeleteModal";
import DerivativeThumbnailPair from "@/components/DerivativeThumbnailPair";
import DerivationGraphModal from "@/components/DerivationGraphModal";
import EvidenceFilePreview from "@/components/EvidenceFilePreview";
import FileListViewHeader from "@/components/FileListViewHeader";
import { useFileListViewMode } from "@/lib/fileListViewMode";
import { evidenceUsesThumbnail } from "@/lib/fileTypeIcons";
import { EVIDENCE_TYPE_LABELS, groupEvidencesByType } from "@/lib/evidenceByType";
import { copyEvidenceImageToClipboard } from "@/lib/copyImageClipboard";
import { copyEvidenceTextToClipboard, isTextualDerivative } from "@/lib/copyTextClipboard";
import {
  artifactDisplayTitle,
  derivativeJobId,
  derivativeParentIds,
  derivativeProcedure,
  derivativeTechniqueId,
  filterDerivatives,
  formatJobTimestamp,
  groupDerivativesByJob,
  parentDisplayName,
  type DerivativeGroupMode,
} from "@/lib/derivativeJobs";
import { resolveTechniqueLabel } from "@/config/forensicTechniqueMeta";
import type { Evidence, EvidenceDeletionResult } from "@/types/api";
import { fileGridContainerStyle, scrollableListStyle } from "@/styles/listHeights";

interface Props {
  caseId: string;
  parentEvidences: Evidence[];
  refreshKey?: number;
  initialGraphEvidenceId?: string | null;
}

const actionButtonStyle = {
  padding: "0.35rem 0.6rem",
  borderRadius: 6,
  cursor: "pointer",
  fontSize: "0.75rem",
} as const;

function formatBytes(bytes: number): string {
  if (bytes === 0) return "0 B";
  const k = 1024;
  const sizes = ["B", "KB", "MB", "GB"];
  const i = Math.floor(Math.log(bytes) / Math.log(k));
  return parseFloat((bytes / Math.pow(k, i)).toFixed(1)) + " " + sizes[i];
}

function canCopyImage(evidence: Evidence): boolean {
  return evidenceUsesThumbnail(evidence.file_type, evidence.original_filename, evidence.mime_type)
    && evidence.file_type !== "video";
}

function canCopyText(evidence: Evidence): boolean {
  if (canCopyImage(evidence)) return false;
  return isTextualDerivative({
    file_type: evidence.file_type,
    original_filename: evidence.original_filename,
    mime_type: evidence.mime_type,
  });
}

export default function DerivativesPanel({
  caseId,
  parentEvidences,
  refreshKey = 0,
  initialGraphEvidenceId = null,
}: Props) {
  const [derivatives, setDerivatives] = useState<Evidence[]>([]);
  const [loading, setLoading] = useState(true);
  const [exportingId, setExportingId] = useState<string | null>(null);
  const [copyingId, setCopyingId] = useState<string | null>(null);
  const [copiedId, setCopiedId] = useState<string | null>(null);
  const [graphTarget, setGraphTarget] = useState<Evidence | null>(null);
  const [deleteTargets, setDeleteTargets] = useState<Evidence[]>([]);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [viewMode, setViewMode] = useFileListViewMode();
  const [groupMode, setGroupMode] = useState<DerivativeGroupMode>("job");
  const [query, setQuery] = useState("");
  const [techniqueId, setTechniqueId] = useState("");
  const [parentId, setParentId] = useState("");
  const [fileType, setFileType] = useState("");
  const [collapsedJobs, setCollapsedJobs] = useState<Set<string>>(new Set());

  useEffect(() => {
    if (!initialGraphEvidenceId || derivatives.length === 0) return;
    const match = derivatives.find((item) => item.id === initialGraphEvidenceId);
    if (match) setGraphTarget(match);
  }, [initialGraphEvidenceId, derivatives]);

  const lookup = useMemo(() => {
    const map = new Map<string, Evidence>();
    for (const evidence of parentEvidences) map.set(evidence.id, evidence);
    for (const derivative of derivatives) map.set(derivative.id, derivative);
    return map;
  }, [parentEvidences, derivatives]);

  const load = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const data = await listCaseDerivatives(caseId);
      setDerivatives(data);
    } catch {
      setError("Erro ao carregar derivados");
    } finally {
      setLoading(false);
    }
  }, [caseId]);

  useEffect(() => {
    load();
  }, [load, refreshKey]);

  const visible = useMemo(
    () => filterDerivatives(derivatives, { query, techniqueId, parentId, fileType }, lookup),
    [derivatives, query, techniqueId, parentId, fileType, lookup],
  );

  const jobs = useMemo(() => groupDerivativesByJob(visible, lookup), [visible, lookup]);
  const { grouped, types } = useMemo(() => groupEvidencesByType(visible), [visible]);

  const techniqueOptions = useMemo(() => {
    const ids = [...new Set(derivatives.map(derivativeTechniqueId).filter(Boolean))];
    return ids
      .map((id) => ({ id, label: resolveTechniqueLabel(id) }))
      .sort((a, b) => a.label.localeCompare(b.label, "pt-BR"));
  }, [derivatives]);

  const parentOptions = useMemo(() => {
    const ids = [...new Set(derivatives.flatMap(derivativeParentIds))];
    return ids
      .map((id) => ({ id, label: parentDisplayName(id, lookup) }))
      .sort((a, b) => a.label.localeCompare(b.label, "pt-BR"));
  }, [derivatives, lookup]);

  const typeOptions = useMemo(() => {
    const values = [...new Set(derivatives.map((item) => item.file_type).filter(Boolean))];
    return values.map((value) => ({
      id: value,
      label: EVIDENCE_TYPE_LABELS[value] || value,
    }));
  }, [derivatives]);

  async function handleExport(evidence: Evidence) {
    setExportingId(evidence.id);
    setError("");
    try {
      await downloadEvidenceFile(evidence.id, evidence.original_filename);
    } catch {
      setError("Erro ao exportar derivado");
    } finally {
      setExportingId(null);
    }
  }

  async function handleExportPackage(items: Evidence[]) {
    setError("");
    try {
      for (const item of items) {
        await downloadEvidenceFile(item.id, item.original_filename);
      }
      setNotice(`${items.length} arquivo(s) do job exportado(s).`);
    } catch {
      setError("Erro ao exportar o pacote do job");
    }
  }

  async function handleCopyImage(evidence: Evidence) {
    setCopyingId(evidence.id);
    setError("");
    setNotice("");
    try {
      await copyEvidenceImageToClipboard(evidence.id);
      setCopiedId(evidence.id);
      setNotice("Imagem copiada. Cole no laudo ou no editor.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Não foi possível copiar a imagem");
    } finally {
      setCopyingId(null);
    }
  }

  async function handleCopyText(evidence: Evidence) {
    setCopyingId(evidence.id);
    setError("");
    setNotice("");
    try {
      await copyEvidenceTextToClipboard(evidence.id);
      setCopiedId(evidence.id);
      setNotice("Texto copiado. Cole no laudo ou no editor.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Não foi possível copiar o texto");
    } finally {
      setCopyingId(null);
    }
  }

  function renderParents(evidence: Evidence) {
    const ids = derivativeParentIds(evidence);
    if (ids.length === 0) return <>—</>;
    return (
      <>
        {ids.map((id, index) => {
          const name = parentDisplayName(id, lookup, evidence);
          const missing = name === "insumo excluído";
          return (
            <span key={`${id}-${index}`}>
              {index > 0 ? " · " : null}
              {missing ? (
                <span
                  data-testid="deleted-parent-badge"
                  title="O insumo desta derivação foi excluído do caso"
                  style={{
                    display: "inline-block",
                    padding: "0 0.35rem",
                    borderRadius: 4,
                    background: "#fef3c7",
                    border: "1px solid #fde68a",
                    color: "#92400e",
                    fontSize: "0.7rem",
                  }}
                >
                  insumo excluído
                </span>
              ) : (
                name
              )}
            </span>
          );
        })}
      </>
    );
  }

  function handleDeleted(result: EvidenceDeletionResult) {
    const removed = new Set([...result.deleted, ...result.dependents_deleted]);
    setDerivatives((prev) => prev.filter((evidence) => !removed.has(evidence.id)));
    if (result.failed.length > 0) {
      setError(result.failed.map((failure) => failure.detail).join("; "));
    }
  }

  function toggleJob(jobId: string) {
    setCollapsedJobs((current) => {
      const next = new Set(current);
      if (next.has(jobId)) next.delete(jobId);
      else next.add(jobId);
      return next;
    });
  }

  function renderActions(evidence: Evidence) {
    return (
      <div style={{ display: "flex", flexWrap: "wrap", gap: "0.35rem" }}>
        {canCopyImage(evidence) && (
          <button
            type="button"
            data-testid="copy-derivative-image"
            onClick={() => void handleCopyImage(evidence)}
            disabled={copyingId === evidence.id}
            style={{
              ...actionButtonStyle,
              background: copiedId === evidence.id ? "#ecfdf5" : "#fff",
              color: "#065f46",
              border: "1px solid #a7f3d0",
            }}
          >
            {copyingId === evidence.id ? "Copiando…" : copiedId === evidence.id ? "Copiada" : "Copiar imagem"}
          </button>
        )}
        {canCopyText(evidence) && (
          <button
            type="button"
            data-testid="copy-derivative-text"
            onClick={() => void handleCopyText(evidence)}
            disabled={copyingId === evidence.id}
            style={{
              ...actionButtonStyle,
              background: copiedId === evidence.id ? "#ecfdf5" : "#fff",
              color: "#065f46",
              border: "1px solid #a7f3d0",
            }}
          >
            {copyingId === evidence.id ? "Copiando…" : copiedId === evidence.id ? "Copiado" : "Copiar texto"}
          </button>
        )}
        <button
          type="button"
          onClick={() => void handleExport(evidence)}
          disabled={exportingId === evidence.id}
          style={{
            ...actionButtonStyle,
            background: "#1a1a2e",
            color: "#fff",
            border: "none",
            cursor: exportingId === evidence.id ? "wait" : "pointer",
          }}
        >
          {exportingId === evidence.id ? "…" : "Exportar"}
        </button>
        <HexJumpLink
          caseId={caseId}
          evidenceId={evidence.id}
          origin="Derivados"
          style={{
            ...actionButtonStyle,
            background: "#fff",
            color: "#0369a1",
            border: "1px solid #bae6fd",
            textDecoration: "none",
            display: "inline-flex",
            alignItems: "center",
          }}
        />
        <button
          type="button"
          onClick={() => setGraphTarget(evidence)}
          style={{
            ...actionButtonStyle,
            background: "#fff",
            color: "#1a1a2e",
            border: "1px solid #d1d5db",
          }}
        >
          Grafo
        </button>
        <button
          type="button"
          data-testid="delete-derivative"
          onClick={() => setDeleteTargets([evidence])}
          title="Excluir derivado"
          style={{
            ...actionButtonStyle,
            background: "#fff",
            color: "#991b1b",
            border: "1px solid #fecaca",
          }}
        >
          Excluir
        </button>
      </div>
    );
  }

  function renderPreview(evidence: Evidence, size: number) {
    const parentIdValue = derivativeParentIds(evidence)[0];
    const showThumb = evidenceUsesThumbnail(evidence.file_type, evidence.original_filename, evidence.mime_type);
    if (showThumb) {
      return (
        <DerivativeThumbnailPair
          parentEvidenceId={parentIdValue}
          derivativeEvidenceId={evidence.id}
          fileType={evidence.file_type}
          size={size}
        />
      );
    }
    return (
      <EvidenceFilePreview
        evidenceId={evidence.id}
        fileType={evidence.file_type}
        filename={evidence.original_filename}
        size={size}
      />
    );
  }

  function renderArtifactDetails(evidence: Evidence) {
    return (
      <details style={{ fontSize: "0.72rem", color: "#6b7280" }}>
        <summary style={{ cursor: "pointer" }}>Arquivo e hash</summary>
        <div style={{ marginTop: "0.35rem", lineHeight: 1.45 }}>
          <div>Arquivo oficial: {evidence.original_filename}</div>
          <div>{formatBytes(evidence.file_size)} · {EVIDENCE_TYPE_LABELS[evidence.file_type] || evidence.file_type}</div>
          <div style={{ fontFamily: "monospace", wordBreak: "break-all" }}>SHA-256: {evidence.sha256}</div>
        </div>
      </details>
    );
  }

  if (loading) {
    return <p style={{ color: "#6b7280", padding: "1rem 0" }}>Carregando derivados…</p>;
  }

  return (
    <div>
      {groupMode === "type" ? (
        <FileListViewHeader viewMode={viewMode} onViewModeChange={setViewMode} style={{ marginBottom: "1rem" }}>
          <div>
            <h2 style={{ margin: 0, fontSize: "1.15rem", color: "#1a1a2e" }}>Derivados</h2>
            <p style={{ margin: "0.35rem 0 0", fontSize: "0.8rem", color: "#6b7280" }}>
              Visão secundária por tipo de arquivo. A leitura principal continua sendo o job.
            </p>
          </div>
        </FileListViewHeader>
      ) : (
        <div style={{ marginBottom: "1rem" }}>
          <h2 style={{ margin: 0, fontSize: "1.15rem", color: "#1a1a2e" }}>Derivados</h2>
          <p style={{ margin: "0.35rem 0 0", fontSize: "0.8rem", color: "#6b7280" }}>
            Resultados salvos na cadeia de custódia, agrupados pelo job que os produziu.
          </p>
        </div>
      )}

      {error && (
        <div
          style={{
            background: "#fee2e2",
            color: "#991b1b",
            padding: "0.6rem 1rem",
            borderRadius: "6px",
            marginBottom: "1rem",
            fontSize: "0.85rem",
          }}
        >
          {error}
        </div>
      )}
      {notice && !error && (
        <div
          style={{
            background: "#ecfdf5",
            color: "#065f46",
            padding: "0.6rem 1rem",
            borderRadius: "6px",
            marginBottom: "1rem",
            fontSize: "0.85rem",
          }}
        >
          {notice}
        </div>
      )}

      {derivatives.length === 0 ? (
        <div
          style={{
            textAlign: "center",
            padding: "2.5rem",
            color: "#9ca3af",
            border: "1px dashed #e5e7eb",
            borderRadius: "8px",
          }}
        >
          Nenhum derivado salvo ainda. Use &quot;Salvar como derivado&quot; nas análises para registrar resultados aqui.
        </div>
      ) : (
        <>
          <div
            style={{
              display: "flex",
              flexWrap: "wrap",
              gap: "0.5rem",
              marginBottom: "1rem",
              alignItems: "center",
            }}
          >
            <input
              type="search"
              value={query}
              onChange={(event) => setQuery(event.target.value)}
              placeholder="Buscar técnica, insumo ou artefato"
              aria-label="Buscar derivados"
              style={{ flex: "1 1 100%", minWidth: 0, padding: "0.45rem 0.6rem", border: "1px solid #d1d5db", borderRadius: 6 }}
            />
            <select
              value={techniqueId}
              onChange={(event) => setTechniqueId(event.target.value)}
              aria-label="Filtrar por técnica"
              style={{ flex: "1 1 180px", minWidth: 0, padding: "0.45rem 0.5rem", border: "1px solid #d1d5db", borderRadius: 6 }}
            >
              <option value="">Todas as técnicas</option>
              {techniqueOptions.map((option) => (
                <option key={option.id} value={option.id}>{option.label}</option>
              ))}
            </select>
            <select
              value={parentId}
              onChange={(event) => setParentId(event.target.value)}
              aria-label="Filtrar por insumo"
              style={{ flex: "1 1 180px", minWidth: 0, padding: "0.45rem 0.5rem", border: "1px solid #d1d5db", borderRadius: 6 }}
            >
              <option value="">Todos os insumos</option>
              {parentOptions.map((option) => (
                <option key={option.id} value={option.id}>{option.label}</option>
              ))}
            </select>
            <select
              value={fileType}
              onChange={(event) => setFileType(event.target.value)}
              aria-label="Filtrar por tipo de artefato"
              style={{ flex: "1 1 160px", minWidth: 0, padding: "0.45rem 0.5rem", border: "1px solid #d1d5db", borderRadius: 6 }}
            >
              <option value="">Todos os tipos</option>
              {typeOptions.map((option) => (
                <option key={option.id} value={option.id}>{option.label}</option>
              ))}
            </select>
            <div style={{ display: "inline-flex", border: "1px solid #d1d5db", borderRadius: 6, overflow: "hidden" }}>
              <button
                type="button"
                data-testid="group-derivatives-by-job"
                onClick={() => setGroupMode("job")}
                style={{
                  padding: "0.4rem 0.7rem",
                  border: "none",
                  background: groupMode === "job" ? "#1a1a2e" : "#fff",
                  color: groupMode === "job" ? "#fff" : "#374151",
                  cursor: "pointer",
                  fontSize: "0.78rem",
                }}
              >
                Por job
              </button>
              <button
                type="button"
                data-testid="group-derivatives-by-type"
                onClick={() => setGroupMode("type")}
                style={{
                  padding: "0.4rem 0.7rem",
                  border: "none",
                  background: groupMode === "type" ? "#1a1a2e" : "#fff",
                  color: groupMode === "type" ? "#fff" : "#374151",
                  cursor: "pointer",
                  fontSize: "0.78rem",
                }}
              >
                Por tipo
              </button>
            </div>
          </div>

          {visible.length === 0 ? (
            <p style={{ color: "#6b7280" }}>Nenhum derivado corresponde aos filtros.</p>
          ) : groupMode === "job" ? (
            <div style={{ display: "flex", flexDirection: "column", gap: "0.85rem" }}>
              {jobs.map((job) => {
                const collapsed = collapsedJobs.has(job.id);
                return (
                  <section
                    key={job.id}
                    data-testid="derivative-job-panel"
                    style={{ border: "1px solid #e5e7eb", borderRadius: 8, background: "#fff" }}
                  >
                    <header
                      style={{
                        display: "flex",
                        justifyContent: "space-between",
                        gap: "0.75rem",
                        padding: "0.85rem 1rem",
                        background: "#f8fafc",
                        borderBottom: collapsed ? "none" : "1px solid #e5e7eb",
                        flexWrap: "wrap",
                      }}
                    >
                      <div style={{ minWidth: 0, flex: 1 }}>
                        <button
                          type="button"
                          onClick={() => toggleJob(job.id)}
                          style={{
                            background: "none",
                            border: "none",
                            padding: 0,
                            cursor: "pointer",
                            textAlign: "left",
                            color: "#1a1a2e",
                          }}
                        >
                          <strong style={{ fontSize: "0.95rem" }}>
                            {collapsed ? "▸" : "▾"} {job.techniqueLabel}
                          </strong>
                        </button>
                        <div style={{ fontSize: "0.78rem", color: "#4b5563", marginTop: "0.25rem" }}>
                          {job.procedure}
                        </div>
                        <div style={{ fontSize: "0.75rem", color: "#6b7280", marginTop: "0.2rem" }}>
                          Origem: {job.parentNames.length > 0 ? job.parentNames.join(" · ") : "—"}
                          {" · "}
                          {formatJobTimestamp(job.completedAt)}
                          {" · "}
                          {job.items.length} artefato(s)
                        </div>
                        {job.headline.length > 0 && (
                          <div style={{ fontSize: "0.75rem", color: "#1f2937", marginTop: "0.25rem" }}>
                            {job.headline.join(" · ")}
                          </div>
                        )}
                      </div>
                      <div style={{ display: "flex", flexWrap: "wrap", gap: "0.35rem", alignItems: "flex-start" }}>
                        <button
                          type="button"
                          onClick={() => void handleExportPackage(job.items)}
                          style={{
                            ...actionButtonStyle,
                            background: "#1a1a2e",
                            color: "#fff",
                            border: "none",
                          }}
                        >
                          Exportar job
                        </button>
                        <button
                          type="button"
                          onClick={() => setGraphTarget(job.items[0])}
                          style={{
                            ...actionButtonStyle,
                            background: "#fff",
                            color: "#1a1a2e",
                            border: "1px solid #d1d5db",
                          }}
                        >
                          Grafo do job
                        </button>
                        {job.items.length > 1 && (
                          <button
                            type="button"
                            data-testid="delete-derivative-package"
                            onClick={() => setDeleteTargets(job.items)}
                            style={{
                              ...actionButtonStyle,
                              background: "#fff",
                              color: "#991b1b",
                              border: "1px solid #fecaca",
                            }}
                          >
                            Excluir pacote ({job.items.length})
                          </button>
                        )}
                      </div>
                    </header>
                    {!collapsed && (
                      <div>
                        {job.items.map((evidence) => (
                          <div
                            key={evidence.id}
                            style={{
                              display: "grid",
                              gridTemplateColumns: "auto minmax(0, 1fr)",
                              gap: "0.75rem",
                              padding: "0.75rem 1rem",
                              borderBottom: "1px solid #f3f4f6",
                              alignItems: "start",
                            }}
                          >
                            {renderPreview(evidence, 52)}
                            <div style={{ minWidth: 0 }}>
                              <div style={{ fontWeight: 600, fontSize: "0.85rem", color: "#1a1a2e" }}>
                                {artifactDisplayTitle(evidence)}
                              </div>
                              <div style={{ fontSize: "0.75rem", color: "#6b7280", margin: "0.15rem 0 0.4rem" }}>
                                {renderParents(evidence)} · {formatBytes(evidence.file_size)}
                              </div>
                              {renderActions(evidence)}
                              <div style={{ marginTop: "0.4rem" }}>{renderArtifactDetails(evidence)}</div>
                            </div>
                          </div>
                        ))}
                      </div>
                    )}
                  </section>
                );
              })}
            </div>
          ) : (
            types.map((type) => (
              <section key={type} style={{ marginBottom: "1.5rem" }}>
                <h3
                  style={{
                    fontSize: "0.85rem",
                    fontWeight: 600,
                    color: "#374151",
                    marginBottom: "0.6rem",
                    textTransform: "uppercase",
                    letterSpacing: "0.03em",
                  }}
                >
                  {EVIDENCE_TYPE_LABELS[type] || type} ({grouped[type].length})
                </h3>
                <div
                  style={
                    viewMode === "grid"
                      ? {
                          ...fileGridContainerStyle,
                          gridTemplateColumns: "repeat(auto-fill, minmax(280px, 1fr))",
                        }
                      : {
                          border: "1px solid #e5e7eb",
                          borderRadius: 8,
                          overflow: "hidden",
                          background: "#fff",
                          ...scrollableListStyle,
                          maxHeight: 520,
                        }
                  }
                >
                  {grouped[type].map((evidence) => (
                    <div
                      key={evidence.id}
                      style={{
                        border: viewMode === "grid" ? "1px solid #e5e7eb" : "none",
                        borderBottom: viewMode === "list" ? "1px solid #f3f4f6" : undefined,
                        borderRadius: viewMode === "grid" ? 8 : 0,
                        padding: "0.85rem",
                        background: "#fff",
                        display: "flex",
                        flexDirection: "column",
                        gap: "0.5rem",
                      }}
                    >
                      <div style={{ display: "flex", gap: "0.6rem", alignItems: "flex-start" }}>
                        {renderPreview(evidence, 52)}
                        <div style={{ minWidth: 0, flex: 1 }}>
                          <div style={{ fontWeight: 600, fontSize: "0.85rem", color: "#1a1a2e" }}>
                            {artifactDisplayTitle(evidence)}
                          </div>
                          <div style={{ fontSize: "0.75rem", color: "#6b7280", marginTop: "0.2rem" }}>
                            {resolveTechniqueLabel(derivativeTechniqueId(evidence) || "técnica")}
                          </div>
                        </div>
                      </div>
                      <div style={{ fontSize: "0.75rem", color: "#374151", lineHeight: 1.4 }}>
                        <div><strong>Procedimento:</strong> {derivativeProcedure(evidence)}</div>
                        <div><strong>Origem:</strong> {renderParents(evidence)}</div>
                        <div><strong>Job:</strong> {derivativeJobId(evidence).slice(0, 8)}…</div>
                      </div>
                      {renderActions(evidence)}
                      {renderArtifactDetails(evidence)}
                    </div>
                  ))}
                </div>
              </section>
            ))
          )}
        </>
      )}

      {graphTarget && (
        <DerivationGraphModal
          evidenceId={graphTarget.id}
          evidenceName={graphTarget.original_filename}
          onClose={() => setGraphTarget(null)}
        />
      )}

      <ConfirmDestructiveDeleteModal
        open={deleteTargets.length > 0}
        caseId={caseId}
        targets={deleteTargets}
        kind="derivative"
        onClose={() => setDeleteTargets([])}
        onDeleted={handleDeleted}
      />
    </div>
  );
}
