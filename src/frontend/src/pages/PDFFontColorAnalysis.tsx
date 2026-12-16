import { useCallback, useEffect, useState } from "react";
import { useParams } from "react-router-dom";
import TechniquePageShell from "@/components/TechniquePageShell";
import { MessageBox, ProcessButton } from "@/components/AnalysisPageShell";
import { useForensicJob } from "@/hooks/useForensicJob";
import { useGroupAwareEvidence } from "@/hooks/useGroupAwareEvidence";
import { useDerivativeSave } from "@/hooks/useDerivativeSave";
import { useTechniqueRuntime } from "@/hooks/useTechniqueRuntime";
import api from "@/services/api";
import { PDF_VIEWER_HEIGHT } from "@/styles/pdfViewer";
import { useResumeStoredAnalysis } from "@/hooks/useResumeStoredAnalysis";

type OverlayMode = "font" | "size" | "touchup";
type KeyMode = "family" | "subset" | "resource" | "object" | "class";

const KEY_MODE_HELP: Record<KeyMode, string> = {
  family: "Uma cor por família de fonte (nome lógico do span).",
  subset:
    "Uma cor por /BaseFont completo (distingue tags de subset, ex.: ABCDEF+Arial vs GHIJKL+Arial).",
  resource:
    "Uma cor por recurso no content stream (Tf: TT0, C2_8…). Diferencia edições com o mesmo BaseFont.",
  object: "Uma cor por objeto PDF do dicionário de fonte (útil quando nomes diferentes apontam ao mesmo objeto).",
  class:
    "Agrupa recursos por regex (padrão: C<n>_<n> = edição Acrobat; restante = Demais recursos).",
};

export default function PDFFontColorAnalysis() {
  const { caseId } = useParams<{ caseId: string }>();
  const [opacity, setOpacity] = useState(0.42);
  const [keyMode, setKeyMode] = useState<KeyMode>("family");
  const [mode, setMode] = useState<OverlayMode>("font");
  const [pdfUrl, setPdfUrl] = useState<string | null>(null);
  const [, setLegend] = useState("");
  const { running, currentJobId, result, error, progress, progressLabel, runAnalysis, reset } =
    useForensicJob();
  const { saving, saveMessage, save, clearMessage } = useDerivativeSave();
  const { status: runtimeStatus } = useTechniqueRuntime("pdf_font_color_overlay");

  const runtimeOk = runtimeStatus?.available ?? null;
  const runtimeReason = runtimeStatus?.reason || "";

  useEffect(() => () => {
    if (pdfUrl) URL.revokeObjectURL(pdfUrl);
  }, [pdfUrl]);

  function clearResults() {
    reset();
    setLegend("");
    clearMessage();
    if (pdfUrl) URL.revokeObjectURL(pdfUrl);
    setPdfUrl(null);
  }

  const applyEvidence = useCallback(
    (_id: string) => {
      clearResults();
    },
    []
  );

  const { embedded, showEvidencePicker, evidenceId, selectionSource, onSelectEvidence } =
    useGroupAwareEvidence(caseId!, applyEvidence);

  const analysisParams =
    mode === "font"
      ? ({
          opacity,
          mode,
          key_mode: keyMode,
          by_subset: keyMode === "subset",
        } as Record<string, unknown>)
      : ({ opacity, mode } as Record<string, unknown>);

  useResumeStoredAnalysis(
    Boolean(evidenceId && runtimeOk === true),
    "pdf_font_color_overlay",
    evidenceId,
    analysisParams,
    () => { void process(); },
  );

  async function process() {
    if (!evidenceId || !runtimeOk) return;
    clearMessage();
    setLegend("");
    if (pdfUrl) {
      URL.revokeObjectURL(pdfUrl);
      setPdfUrl(null);
    }
    try {
      await runAnalysis(evidenceId, "pdf_font_color_overlay", analysisParams, {
        onArtifactsLoaded: async (jobId, jobResult) => {
          const res = await api.get(`/analysis/${jobId}/result/file?filename=font_overlay.pdf`, {
            responseType: "blob",
          });
          if (pdfUrl) URL.revokeObjectURL(pdfUrl);
          setPdfUrl(URL.createObjectURL(new Blob([res.data], { type: "application/pdf" })));
          setLegend(String(jobResult?.legend_preview || ""));
        },
      });
    } catch {
    }
  }

  if (!caseId) return null;

  const parametersPanel = (
    <>
      <label style={{ display: "block", marginTop: "0.75rem", fontSize: "0.82rem" }}>
        Opacidade do overlay: {opacity}
        <input
          type="range"
          min={0.1}
          max={1}
          step={0.05}
          value={opacity}
          onChange={(e) => setOpacity(Number(e.target.value))}
          style={{ width: "100%", maxWidth: 320 }}
        />
      </label>

      <label style={{ display: "block", marginTop: "0.75rem", fontSize: "0.82rem" }}>
        Modo de overlay
        <select
          value={mode}
          onChange={(e) => setMode(e.target.value as OverlayMode)}
          style={{
            display: "block",
            width: "100%",
            maxWidth: 320,
            marginTop: "0.25rem",
            padding: "0.35rem 0.5rem",
            borderRadius: 6,
            border: "1px solid #d1d5db",
            background: "#fff",
          }}
        >
          <option value="font">Por fonte</option>
          <option value="size">Por tamanho (heatmap azul → vermelho)</option>
          <option value="touchup">Por marcador TouchUp_TextEdit</option>
        </select>
      </label>

      {mode === "font" && (
        <>
          <label style={{ display: "block", marginTop: "0.75rem", fontSize: "0.82rem" }}>
            Chave de coloração
            <select
              value={keyMode}
              onChange={(e) => setKeyMode(e.target.value as KeyMode)}
              style={{
                display: "block",
                width: "100%",
                maxWidth: 320,
                marginTop: "0.25rem",
                padding: "0.35rem 0.5rem",
                borderRadius: 6,
                border: "1px solid #d1d5db",
                background: "#fff",
              }}
            >
              <option value="family">Por família</option>
              <option value="subset">Por subset (/BaseFont)</option>
              <option value="resource">Por recurso (Tf / Resources)</option>
              <option value="object">Por objeto PDF</option>
              <option value="class">Por classe (regex de recurso)</option>
            </select>
          </label>
          <p style={{ fontSize: "0.78rem", color: "#6b7280", margin: "0.35rem 0 0" }}>
            {KEY_MODE_HELP[keyMode]}
          </p>
        </>
      )}

      {mode === "size" && (
        <p style={{ fontSize: "0.78rem", color: "#6b7280", margin: "0.35rem 0 0" }}>
          Cada tamanho de fonte recebe uma cor: azul (pequeno) → verde → amarelo → vermelho (grande).
        </p>
      )}

      {mode === "touchup" && (
        <p style={{ fontSize: "0.78rem", color: "#6b7280", margin: "0.35rem 0 0" }}>
          Caixas translúcidas sobre regiões ligadas a TouchUp_TextEdit: bloco (vermelho), segmento
          (laranja) e fontes C&lt;n&gt;_&lt;n&gt; fora de segmento (roxo). O número no canto é o id do marcador.
        </p>
      )}

      <div style={{ marginTop: "1rem" }}>
        <ProcessButton
          onClick={process}
          disabled={!evidenceId || runtimeOk === false}
          running={running}
          progress={progress}
          progressLabel={progressLabel}
          label="Gerar overlay"
        />
      </div>
    </>
  );

  const showCsvSave =
    mode === "touchup" ||
    (mode === "font" && (keyMode === "resource" || keyMode === "object" || keyMode === "class"));

  const resultSummary = (() => {
    if (!result) return null;
    if (mode === "size") {
      return `${Number(result.sizes_count)} tamanhos · ${Number(result.rectangles)} realces`;
    }
    if (mode === "touchup") {
      return `${Number(result.markers_count ?? result.fonts_count)} marcadores · ${Number(result.rectangles)} realces`;
    }
    return `${Number(result.fonts_count)} chaves · ${Number(result.rectangles)} realces`;
  })();

  const resultPanel = (
    <>
      {pdfUrl && (
        <iframe
          title="PDF font overlay"
          src={pdfUrl}
          style={{
            width: "100%",
            height: PDF_VIEWER_HEIGHT,
            border: "1px solid #e5e7eb",
            borderRadius: 8,
          }}
        />
      )}
      {result && (
        <p style={{ fontSize: "0.82rem", color: "#374151", marginTop: 8 }}>
          {resultSummary}
          {result.mode ? ` · modo ${String(result.mode)}` : ""}
        </p>
      )}
      {currentJobId && (
        <div style={{ display: "flex", gap: "0.5rem", flexWrap: "wrap", marginTop: "0.75rem" }}>
          <button
            type="button"
            onClick={() => save(currentJobId, "font_overlay.pdf", "pdf_overlay")}
            disabled={!!saving}
            style={btnPrimary}
          >
            {saving ? "Salvando…" : "Salvar PDF overlay nos derivados"}
          </button>
          <button
            type="button"
            onClick={() => save(currentJobId, "font_legend.txt", "font_legend")}
            disabled={!!saving}
            style={btnPrimary}
          >
            {saving ? "Salvando…" : "Salvar legenda TXT nos derivados"}
          </button>
          {showCsvSave && (
            <button
              type="button"
              onClick={() => save(currentJobId, "font_overlay.csv", "font_overlay_csv")}
              disabled={!!saving}
              style={btnPrimary}
            >
              {saving ? "Salvando…" : "Salvar CSV nos derivados"}
            </button>
          )}
        </div>
      )}
      {saveMessage && <MessageBox type={saveMessage.type} text={saveMessage.text} />}
    </>
  );

  return (
    <TechniquePageShell
      caseId={caseId}
      techniqueId="pdf_font_color_overlay"
      mediaType="pdf"
      embedded={embedded}
      evidenceId={evidenceId}
      selectionSource={selectionSource}
      onSelectEvidence={onSelectEvidence}
      showEvidencePicker={showEvidencePicker}
      running={running}
      error={error}
      progress={progress}
      progressLabel={progressLabel}
      saveMessage={saveMessage}
      runtimeOk={runtimeOk}
      runtimeReason={runtimeReason}
      parametersPanel={parametersPanel}
      resultPanel={resultPanel || undefined}
    />
  );
}

const btnPrimary = {
  padding: "0.45rem 0.9rem",
  background: "#1a1a2e",
  color: "#fff",
  border: "none",
  borderRadius: 6,
  cursor: "pointer",
  fontSize: "0.85rem",
  fontWeight: 500,
} as const;
