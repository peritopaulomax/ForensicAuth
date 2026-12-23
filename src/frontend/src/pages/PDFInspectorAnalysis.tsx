/**
 * Inspetor PDF — paridade funcional com Projeto-REA/linux/pdf_inspector.
 * Enriquecimentos FA (evidência do caso, TechniquePageShell) sem empobrecer o legado.
 */
import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type CSSProperties,
  type KeyboardEvent as ReactKeyboardEvent,
  type PointerEvent as ReactPointerEvent,
  type ReactNode,
} from "react";
import { useParams } from "react-router-dom";
import TechniquePageShell from "@/components/TechniquePageShell";
import { MessageBox, ProcessButton } from "@/components/AnalysisPageShell";
import { useForensicJob } from "@/hooks/useForensicJob";
import { useDerivativeSave } from "@/hooks/useDerivativeSave";
import { useGroupAwareEvidence } from "@/hooks/useGroupAwareEvidence";
import { useTechniqueRuntime } from "@/hooks/useTechniqueRuntime";
import { useResumeStoredAnalysis } from "@/hooks/useResumeStoredAnalysis";
import api from "@/services/api";
import ZoomableImageViewer from "@/components/ZoomableImageViewer";
import HexJumpLink from "@/components/hex/HexJumpLink";
import {
  applyTreeArrow,
  defaultOpenKeys,
  flattenVisible,
  isTreeArrow,
} from "@/lib/pdfInspectorTree";

type ExportKind =
  | "object_text"
  | "object_stored"
  | "stream_raw"
  | "stream_decoded"
  | "inline_stored"
  | "inline_png"
  | "revision"
  | "revision_page_diff"
  | "revision_page_trio"
  | "revision_page_overlay"
  | "paint_flow_json"
  | "paint_flow_png"
  | "hidden_json"
  | "hidden_overlay_png"
  | "hidden_reconstruct_png"
  | "report"
  | "bootstrap";

/* ---------- types (espelho do bootstrap REA) ---------- */

type TreeNode = {
  id?: string;
  label?: string;
  kind?: string;
  num?: number;
  gen?: number;
  page?: number;
  inline?: number | null;
  children?: TreeNode[];
};

type StoredSection = {
  id: number;
  offset: number;
  revision?: number | null;
  kind?: string;
  role?: string;
  prev?: number | null;
  supplement?: number | null;
  trailer?: string;
  complete?: boolean;
  count: number;
  start: number;
};

type StoredRow = {
  number: number;
  generation: number;
  offset?: number | null;
  kind?: string;
  section: number;
  slot: number;
  container?: number | null;
  index?: number | null;
  change?: string | null;
  active?: boolean;
};

type Bootstrap = {
  summary?: {
    filename?: string;
    file_size?: number;
    pdf_version?: string;
    pages?: number;
    objects?: number;
    encrypted?: boolean;
    info?: Record<string, string>;
  };
  security?: Record<string, unknown>;
  tree?: TreeNode;
  hierarchy?: TreeNode;
  warnings?: string[];
  recovered?: boolean;
  stored?: {
    sections?: StoredSection[];
    rows?: StoredRow[];
    ends?: Record<string, number>;
    linearized?: boolean;
  };
  xref?: Array<{ num: number; gen: number; kind: string; used_by: number }>;
};

type ObjectView = {
  num?: number;
  gen?: number;
  kind?: string;
  text?: string;
  described?: string;
  stream?: string;
  hex?: string;
  content?: string;
  tokens?: Array<{ t?: string; v?: string; d?: string }>;
  is_image?: boolean;
  stored_hex?: string;
  file_offset?: number | null;
  stored_length?: number | null;
  refs_to?: Array<{ num: number; gen: number; kind?: string }>;
  refs_from?: Array<{ num: number; gen: number; kind?: string }>;
  notes?: string[];
};

type CenterMode = "text" | "hex" | "content" | "stream" | "image" | "stored" | "paint_flow" | "hidden";
type LeftTab = "tree" | "pages" | "fonts" | "images";
type XrefView = "stored" | "interpreted";
type ChangedPage = {
  index: number;
  page: number;
  status: string;
  diff_ratio?: number;
  changed_objects?: string[];
  object_bboxes?: Array<{
    object?: string | null;
    kind?: string;
    source?: "typed" | "pixel_visual" | string;
    bbox_pdf?: number[] | null;
    bbox_px?: number[] | null;
    note?: string;
  }>;
  bbox_count?: number;
  typed_bbox_count?: number;
  pixel_bbox_count?: number;
};

type RevisionVisual = {
  revision_before: number;
  revision_after: number;
  pages_before: number;
  pages_after: number;
  changed_count: number;
  changed_pages: ChangedPage[];
  method?: string;
  mode?: string;
  object_diff?: unknown;
  unmapped_objects?: string[];
  changed_object_count?: number;
  overlay_legend?: { typed?: string; pixel_visual?: string };
};


type PaintFlowView = "layers" | "grouped" | "raw";

type PaintFlowRun = {
  ord: number;
  kind: string;
  family?: string;
  layer_key?: string;
  resource?: string;
  basefont?: string;
  font_embedded?: boolean | null;
  flags?: string[];
  sample?: string;
  op_count?: number;
  suggested_label?: string;
  bbox_pdf?: number[] | null;
  bbox_px?: number[] | null;
  member_bboxes_px?: number[][];
  member_kinds?: string[];
  color?: number[];
  touchup_tag?: string;
  raw_count?: number;
};

type PaintFlowAnalysis = {
  page_index: number;
  page: number;
  view?: PaintFlowView | string;
  run_count: number;
  raw_run_count?: number;
  grouped_run_count?: number;
  layer_count?: number;
  runs: PaintFlowRun[];
  dpi?: number;
  method?: string;
  disclaimer?: string;
  summary_text?: string;
  legend?: Record<string, string>;
};

function paintFlowViewOf(v: string | undefined): PaintFlowView {
  if (v === "raw" || v === "grouped" || v === "layers") return v;
  return "layers";
}

type HiddenItem = {
  ord: number;
  kind?: string;
  mechanisms?: string[];
  mechanism_label?: string;
  sample?: string;
  font?: string;
  size?: number | null;
  opacity?: number;
  xref?: number;
  hint?: string;
  bbox_pdf?: number[] | null;
  bbox_px?: number[] | null;
  color?: number[];
};

type HiddenAnalysis = {
  page_index: number;
  page: number;
  item_count: number;
  items: HiddenItem[];
  off_layers?: Array<{ xref?: number; name?: string }>;
  method?: string;
  disclaimer?: string;
  summary_text?: string;
  truncated?: boolean;
};

type CenterPanel =
  | { kind: "idle"; text: string }
  | { kind: "object" }
  | { kind: "page"; content: string; tokens?: ObjectView["tokens"] }
  | { kind: "hexfile"; start: number; stop: number; size: number; hex: string }
  | { kind: "forensic"; title: string; data: unknown }
  | { kind: "entry"; title: string; data: Record<string, unknown> }
  | { kind: "revision_visual"; title: string; data: RevisionVisual }
  | { kind: "paint_flow"; title: string; pageIndex: number; data: PaintFlowAnalysis }
  | { kind: "hidden"; title: string; pageIndex: number; data: HiddenAnalysis };

const FORENSIC_ACTIONS: { key: string; label: string }[] = [
  { key: "identity", label: "Integridade" },
  { key: "hex", label: "HEX integral" },
  { key: "map", label: "Mapa físico" },
  { key: "timeline", label: "Metadados por revisão" },
  { key: "diff", label: "Comparar revisões" },
  { key: "signatures", label: "Assinaturas (overview)" },
  { key: "inventory", label: "Inventário" },
  { key: "visual", label: "Indícios visuais" },
  { key: "report", label: "Relatório JSON" },
];

function revName(section: StoredSection): string {
  return section.revision == null ? "Fora da cadeia" : `R${section.revision}`;
}

function DetailTree({ name, value }: { name: string; value: unknown }) {
  if (value == null || typeof value !== "object") {
    return (
      <div style={{ fontSize: "0.78rem" }}>
        {name}: {String(value ?? "—")}
      </div>
    );
  }
  if (Array.isArray(value) && value.length === 3 && typeof value[0] === "number" && typeof value[2] === "string") {
    return (
      <div style={{ fontSize: "0.78rem" }}>
        {name}: [{value[0]}, {value[1]}) · {value[2]}
      </div>
    );
  }
  const entries = Object.entries(value as Record<string, unknown>);
  return (
    <details style={{ marginLeft: 4 }}>
      <summary style={{ cursor: "pointer", fontSize: "0.8rem" }}>
        {name} ({entries.length})
      </summary>
      <div style={{ paddingLeft: 10 }}>
        {entries.map(([k, v]) => (
          <DetailTree key={k} name={Array.isArray(value) ? `#${Number(k) + 1}` : k} value={v} />
        ))}
      </div>
    </details>
  );
}

function TreeList({
  node,
  depth,
  activeKey,
  onSelect,
  pathKey,
  openKeys,
  onToggle,
}: {
  node: TreeNode;
  depth: number;
  activeKey: string | null;
  onSelect: (n: TreeNode, key: string) => void;
  pathKey: string;
  openKeys: Set<string>;
  onToggle: (key: string) => void;
}) {
  const kids = node.children || [];
  const key = pathKey;
  const open = kids.length > 0 && openKeys.has(key);
  const active = activeKey === key;
  return (
    <div style={{ marginLeft: depth ? 10 : 0 }}>
      <div
        role="treeitem"
        aria-expanded={kids.length ? open : undefined}
        aria-selected={active}
        data-tree-key={key}
        style={{ display: "flex", gap: 4, alignItems: "center", fontSize: "0.8rem", padding: "1px 0" }}
      >
        {kids.length > 0 ? (
          <button
            type="button"
            tabIndex={-1}
            style={tinyBtn}
            onClick={() => onToggle(key)}
            aria-label={open ? "Recolher" : "Expandir"}
          >
            {open ? "−" : "+"}
          </button>
        ) : (
          <span style={{ width: 18, display: "inline-block" }} />
        )}
        <button
          type="button"
          tabIndex={-1}
          style={{
            ...labelBtn,
            background: active ? "#e5e7eb" : "transparent",
            fontWeight: active ? 600 : 400,
          }}
          onClick={() => onSelect(node, key)}
        >
          {node.label || node.id || "(nó)"}
        </button>
      </div>
      {open &&
        kids.map((c, i) => (
          <TreeList
            key={`${key}/${c.label || i}`}
            node={c}
            depth={depth + 1}
            activeKey={activeKey}
            onSelect={onSelect}
            pathKey={`${key}/${c.label || i}`}
            openKeys={openKeys}
            onToggle={onToggle}
          />
        ))}
    </div>
  );
}


/* ---------- layout redimensionável ---------- */

const LAYOUT_STORAGE_KEY = "fa.pdf_inspector.layout.v1";
const LAYOUT_MIN_HEIGHT = 280;
const LAYOUT_MIN_SIDE_PCT = 12;
const LAYOUT_MIN_CENTER_PCT = 22;

type InspectorLayout = {
  leftPct: number;
  rightPct: number;
  height: number;
};

const DEFAULT_LAYOUT: InspectorLayout = {
  leftPct: 22,
  rightPct: 28,
  height: 520,
};

function clamp(n: number, min: number, max: number): number {
  return Math.min(max, Math.max(min, n));
}

function loadInspectorLayout(): InspectorLayout {
  try {
    const raw = localStorage.getItem(LAYOUT_STORAGE_KEY);
    if (!raw) return { ...DEFAULT_LAYOUT };
    const parsed = JSON.parse(raw) as Partial<InspectorLayout>;
    let leftPct = clamp(Number(parsed.leftPct) || DEFAULT_LAYOUT.leftPct, LAYOUT_MIN_SIDE_PCT, 48);
    let rightPct = clamp(Number(parsed.rightPct) || DEFAULT_LAYOUT.rightPct, LAYOUT_MIN_SIDE_PCT, 48);
    if (leftPct + rightPct > 100 - LAYOUT_MIN_CENTER_PCT) {
      const scale = (100 - LAYOUT_MIN_CENTER_PCT) / (leftPct + rightPct);
      leftPct = Math.max(LAYOUT_MIN_SIDE_PCT, leftPct * scale);
      rightPct = Math.max(LAYOUT_MIN_SIDE_PCT, rightPct * scale);
    }
    return {
      leftPct,
      rightPct,
      height: clamp(Number(parsed.height) || DEFAULT_LAYOUT.height, LAYOUT_MIN_HEIGHT, 2000),
    };
  } catch {
    return { ...DEFAULT_LAYOUT };
  }
}

function persistInspectorLayout(next: InspectorLayout): InspectorLayout {
  try {
    localStorage.setItem(LAYOUT_STORAGE_KEY, JSON.stringify(next));
  } catch {
    /* ignore quota / private mode */
  }
  return next;
}

function PanelResizeHandle({
  orientation,
  onDelta,
  onDoubleClick,
  title,
}: {
  orientation: "vertical" | "horizontal";
  onDelta: (dx: number, dy: number) => void;
  onDoubleClick?: () => void;
  title?: string;
}) {
  const dragging = useRef(false);
  const last = useRef({ x: 0, y: 0 });

  function onPointerDown(e: ReactPointerEvent<HTMLDivElement>) {
    e.preventDefault();
    dragging.current = true;
    last.current = { x: e.clientX, y: e.clientY };
    e.currentTarget.setPointerCapture(e.pointerId);
    document.body.style.cursor = orientation === "vertical" ? "col-resize" : "row-resize";
    document.body.style.userSelect = "none";
  }

  function onPointerMove(e: ReactPointerEvent<HTMLDivElement>) {
    if (!dragging.current) return;
    const dx = e.clientX - last.current.x;
    const dy = e.clientY - last.current.y;
    last.current = { x: e.clientX, y: e.clientY };
    if (dx !== 0 || dy !== 0) onDelta(dx, dy);
  }

  function endDrag(e: ReactPointerEvent<HTMLDivElement>) {
    if (!dragging.current) return;
    dragging.current = false;
    try {
      e.currentTarget.releasePointerCapture(e.pointerId);
    } catch {
      /* already released */
    }
    document.body.style.cursor = "";
    document.body.style.userSelect = "";
  }

  const vertical = orientation === "vertical";
  return (
    <div
      role="separator"
      aria-orientation={vertical ? "vertical" : "horizontal"}
      title={title}
      onPointerDown={onPointerDown}
      onPointerMove={onPointerMove}
      onPointerUp={endDrag}
      onPointerCancel={endDrag}
      onDoubleClick={onDoubleClick}
      style={{
        flex: "0 0 auto",
        width: vertical ? 8 : "100%",
        height: vertical ? "100%" : 8,
        cursor: vertical ? "col-resize" : "row-resize",
        background: "transparent",
        position: "relative",
        touchAction: "none",
        zIndex: 2,
      }}
    >
      <div
        style={{
          position: "absolute",
          inset: vertical ? "8% 2px" : "2px 8%",
          borderRadius: 999,
          background: "#d1d5db",
        }}
      />
    </div>
  );
}


export default function PDFInspectorAnalysis() {
  const { caseId } = useParams<{ caseId: string }>();
  const [password, setPassword] = useState("");
  const [bootstrap, setBootstrap] = useState<Bootstrap | null>(null);
  const [leftTab, setLeftTab] = useState<LeftTab>("tree");
  const [xrefView, setXrefView] = useState<XrefView>("stored");
  const [xrefFilter, setXrefFilter] = useState("");
  const [foldAll, setFoldAll] = useState(false);
  const [centerMode, setCenterMode] = useState<CenterMode>("text");
  const [objectView, setObjectView] = useState<ObjectView | null>(null);
  const [inlineIndex, setInlineIndex] = useState<number | null>(null);
  /** Índice de página da árvore (objeto Page N); Conteúdo usa /Contents sem zerar o objeto. */
  const [selectedPageIndex, setSelectedPageIndex] = useState<number | null>(null);
  const [pageStream, setPageStream] = useState<{ content: string; tokens?: ObjectView["tokens"] } | null>(null);
  const [centerPanel, setCenterPanel] = useState<CenterPanel>({ kind: "idle", text: "Selecione um PDF e abra no inspetor." });
  const [activeTreeKey, setActiveTreeKey] = useState<string | null>(null);
  const [treeOpenKeys, setTreeOpenKeys] = useState<Set<string>>(() => new Set());
  const treePaneRef = useRef<HTMLDivElement | null>(null);
  const treeSelectTimer = useRef<number | null>(null);
  const [statusNote, setStatusNote] = useState("");
  const [panelError, setPanelError] = useState("");
  const [busy, setBusy] = useState(false);
  const [imageUrl, setImageUrl] = useState<string | null>(null);
  const [zoom, setZoom] = useState<number | "fit">(100);
  const [searchQ, setSearchQ] = useState("");
  const [searchHits, setSearchHits] = useState<Array<Record<string, unknown>>>([]);
  const [showWarnings, setShowWarnings] = useState(false);
  const [showProps, setShowProps] = useState(false);
  const [diffA, setDiffA] = useState("");
  const [diffB, setDiffB] = useState("");
  const [showDiffPick, setShowDiffPick] = useState(false);
  const selectionRef = useRef(0);
  const imageUrlRef = useRef<string | null>(null);
  const [layout, setLayout] = useState<InspectorLayout>(() => loadInspectorLayout());
  const layoutRowRef = useRef<HTMLDivElement | null>(null);

  const { running, currentJobId, result, error, progress, progressLabel, runAnalysis, reset } = useForensicJob();
  const { saving, saveMessage, save: saveDerivativeArtifact, clearMessage } = useDerivativeSave();
  const { status: runtimeStatus } = useTechniqueRuntime("pdf_inspector");
  const runtimeOk = runtimeStatus?.available ?? null;

  const clearWorkspace = useCallback(() => {
    selectionRef.current += 1;
    setBootstrap(null);
    setObjectView(null);
    setInlineIndex(null);
    setSelectedPageIndex(null);
    setPageStream(null);
    setCenterPanel({ kind: "idle", text: "Documento fechado." });
    setSearchHits([]);
    setPanelError("");
    setStatusNote("");
    if (imageUrlRef.current) {
      URL.revokeObjectURL(imageUrlRef.current);
      imageUrlRef.current = null;
    }
    setImageUrl(null);
  }, []);

  const clearArtifacts = useCallback(() => {
    reset();
    clearWorkspace();
  }, [reset, clearWorkspace]);

  const applyEvidence = useCallback(
    (_id: string) => {
      clearArtifacts();
    },
    [clearArtifacts],
  );

  const { embedded, showEvidencePicker, evidenceId, selectionSource, onSelectEvidence } =
    useGroupAwareEvidence(caseId!, applyEvidence);

  const params = useMemo(() => (password ? { password } : {}), [password]);
  const hexKeep = { evidence: evidenceId, source: selectionSource === "derivative" ? "derivative" : null };

  const pwdParams = useMemo((): Record<string, string> => {
    return password ? { password } : {};
  }, [password]);

  const leftRoots: TreeNode[] = useMemo(() => {
    if (!bootstrap) return [];
    if (leftTab === "tree") {
      return bootstrap.hierarchy ? [bootstrap.hierarchy as TreeNode] : [];
    }
    const group = (bootstrap.tree?.children || []).find((c) => c.id === leftTab);
    return group?.children || [];
  }, [bootstrap, leftTab]);

  const visibleTreeItems = useMemo(
    () => flattenVisible(leftRoots, treeOpenKeys),
    [leftRoots, treeOpenKeys],
  );
  const [treeRootsSeen, setTreeRootsSeen] = useState(leftRoots);
  if (treeRootsSeen !== leftRoots) {
    setTreeRootsSeen(leftRoots);
    setTreeOpenKeys(defaultOpenKeys(leftRoots));
  }

  async function inspectorGet<T = unknown>(path: string, query?: Record<string, string | number>): Promise<T | null> {
    if (!evidenceId) return null;
    setBusy(true);
    setPanelError("");
    try {
      const res = await api.get(`/pdf-inspector/${evidenceId}${path}`, {
        params: { ...pwdParams, ...query },
      });
      return res.data as T;
    } catch (e: unknown) {
      const detail =
        (e as { response?: { data?: { detail?: string } } })?.response?.data?.detail ||
        "Falha na consulta ao inspetor";
      setPanelError(String(detail));
      return null;
    } finally {
      setBusy(false);
    }
  }

  async function loadBootstrapFromJob(jobId: string) {
    const res = await api.get(`/analysis/${jobId}/result/file`, {
      params: { filename: "inspector_bootstrap.json" },
      responseType: "json",
    });
    const data = res.data as Bootstrap;
    setBootstrap(data);
    const pages = data.summary?.pages ?? "—";
    const objects = data.summary?.objects ?? "—";
    setCenterPanel({
      kind: "idle",
      text: `${data.summary?.filename || "documento"}\n${pages} página(s), ${objects} objeto(s).`,
    });
    setStatusNote(data.summary?.filename || "");
    if (data.recovered) setShowWarnings(true);
    // Volta do painel hexadecimal: reabre o objeto que estava na tela.
    const wanted = /^(\d+)-(\d+)$/.exec(new URLSearchParams(window.location.search).get("obj") || "");
    if (wanted) void showObject(Number(wanted[1]), Number(wanted[2]));
    const ends = Object.keys(data.stored?.ends || {});
    if (ends.length >= 2) {
      setDiffA(ends[0]);
      setDiffB(ends[ends.length - 1]);
    }
  }

  async function process() {
    if (!evidenceId || !runtimeOk) return;
    setPanelError("");
    try {
      await runAnalysis(evidenceId, "pdf_inspector", params, {
        onArtifactsLoaded: async (jobId) => {
          await loadBootstrapFromJob(jobId);
        },
      });
    } catch {
      /* hook */
    }
  }

  useResumeStoredAnalysis(
    Boolean(evidenceId && runtimeOk === true),
    "pdf_inspector",
    evidenceId,
    params as Record<string, unknown>,
    () => {
      void process();
    },
  );

  function setImageFromBlob(blob: Blob) {
    if (imageUrlRef.current) URL.revokeObjectURL(imageUrlRef.current);
    const url = URL.createObjectURL(blob);
    imageUrlRef.current = url;
    setImageUrl(url);
  }

  async function loadImagePreview(num: number, gen: number) {
    if (!evidenceId) return;
    try {
      const res = await api.get(`/pdf-inspector/${evidenceId}/object/${num}/${gen}/image`, {
        params: pwdParams,
        responseType: "blob",
      });
      setImageFromBlob(res.data);
    } catch {
      if (imageUrlRef.current) {
        URL.revokeObjectURL(imageUrlRef.current);
        imageUrlRef.current = null;
      }
      setImageUrl(null);
      setPanelError("A miniatura não pôde ser gerada. Use Salvar → stream gravado (derivado).");
    }
  }

  async function loadInlineImage(index: number) {
    if (!evidenceId) return;
    try {
      const res = await api.get(`/pdf-inspector/${evidenceId}/inline/${index}/image`, {
        params: pwdParams,
        responseType: "blob",
      });
      setImageFromBlob(res.data);
    } catch {
      setImageUrl(null);
      setPanelError("Miniatura inline indisponível.");
    }
  }

  async function loadPageStream(index: number) {
    const body = await inspectorGet<{ content?: string; tokens?: ObjectView["tokens"] }>(`/page/${index}`);
    if (!body) return null;
    const stream = { content: body.content || "", tokens: body.tokens };
    setPageStream(stream);
    return stream;
  }

  async function showObject(num: number, gen: number, pageIndex: number | null = null) {
    const req = ++selectionRef.current;
    const body = await inspectorGet<ObjectView>(`/object/${num}/${gen}`);
    if (req !== selectionRef.current || !body) return;
    setInlineIndex(null);
    setSelectedPageIndex(pageIndex);
    if (pageIndex == null) setPageStream(null);
    setObjectView(body);
    setStatusNote(`Objeto ${num} ${gen}  ${body.kind || ""}${body.file_offset == null ? "" : `, gravado em ${body.file_offset}`}`);
    // Abas por página: permanecem se ainda houver página selecionada.
    if (pageIndex != null && centerMode === "paint_flow") {
      await openPaintFlow(pageIndex);
      return;
    }
    if (pageIndex != null && centerMode === "hidden") {
      await openHidden(pageIndex);
      return;
    }
    if (pageIndex == null && (centerMode === "paint_flow" || centerMode === "hidden")) {
      setCenterMode("text");
    }
    setCenterPanel({ kind: "object" });
    if (centerMode === "image" && body.is_image) await loadImagePreview(num, gen);
    // Conteúdo da página = stream /Contents; não substitui o objeto Page selecionado.
    if (pageIndex != null && centerMode === "content") {
      await loadPageStream(pageIndex);
    }
  }

  async function showPageOnly(index: number) {
    /** Página sem referência indireta na árvore: só stream (sem dicionário Page). */
    const req = ++selectionRef.current;
    const stream = await loadPageStream(index);
    if (req !== selectionRef.current || !stream) return;
    setSelectedPageIndex(index);
    setObjectView(null);
    setInlineIndex(null);
    if (centerMode === "paint_flow") {
      await openPaintFlow(index);
      return;
    }
    if (centerMode === "hidden") {
      await openHidden(index);
      return;
    }
    setCenterPanel({ kind: "page", content: stream.content, tokens: stream.tokens });
    setStatusNote(`Página ${index + 1}`);
  }

  async function openPaintFlow(pageIndex: number) {
    const req = ++selectionRef.current;
    const data = await inspectorGet<PaintFlowAnalysis>(
      `/page/${pageIndex}/paint-flow`,
      { view: "layers" },
    );
    if (req !== selectionRef.current || !data) return;
    setSelectedPageIndex(pageIndex);
    setCenterMode("paint_flow");
    setCenterPanel({
      kind: "paint_flow",
      title: `Fluxo de desenho · página ${pageIndex + 1}`,
      pageIndex,
      data,
    });
    setStatusNote(
      `Fluxo de desenho · pág. ${pageIndex + 1} · ${data.run_count} camada(s)`,
    );
  }

  async function openHidden(pageIndex: number) {
    const req = ++selectionRef.current;
    const data = await inspectorGet<HiddenAnalysis>(`/page/${pageIndex}/hidden`);
    if (req !== selectionRef.current || !data) return;
    setSelectedPageIndex(pageIndex);
    setCenterMode("hidden");
    setCenterPanel({
      kind: "hidden",
      title: `Conteúdo oculto · página ${pageIndex + 1}`,
      pageIndex,
      data,
    });
    setStatusNote(
      `Oculto · pág. ${pageIndex + 1} · ${data.item_count} elemento(s)`,
    );
  }

  async function showInline(index: number) {
    const req = ++selectionRef.current;
    const body = await inspectorGet<ObjectView>(`/inline/${index}`);
    if (req !== selectionRef.current || !body) return;
    setInlineIndex(index);
    setSelectedPageIndex(null);
    setPageStream(null);
    setObjectView(body);
    setCenterMode("image");
    setCenterPanel({ kind: "object" });
    setStatusNote(`Imagem inline ${index + 1}`);
    await loadInlineImage(index);
  }

  async function selectCenterMode(mode: CenterMode) {
    if (mode === "paint_flow") {
      if (selectedPageIndex == null) return;
      await openPaintFlow(selectedPageIndex);
      return;
    }
    if (mode === "hidden") {
      if (selectedPageIndex == null) return;
      await openHidden(selectedPageIndex);
      return;
    }
    setCenterMode(mode);
    // Troca de aba sempre redesenha a partir do objeto ativo (ou stream de página associado).
    if (mode === "content" && selectedPageIndex != null) {
      await loadPageStream(selectedPageIndex);
      if (objectView) setCenterPanel({ kind: "object" });
    } else if (objectView) {
      setCenterPanel({ kind: "object" });
      if (mode === "image" && objectView.is_image && objectView.num != null && inlineIndex == null) {
        await loadImagePreview(objectView.num, objectView.gen ?? 0);
      }
    } else if (selectedPageIndex != null && mode === "content") {
      const stream = await loadPageStream(selectedPageIndex);
      if (stream) setCenterPanel({ kind: "page", content: stream.content, tokens: stream.tokens });
    }
  }

  function toggleTreeKey(key: string) {
    setTreeOpenKeys((prev) => {
      const next = new Set(prev);
      if (next.has(key)) next.delete(key);
      else next.add(key);
      return next;
    });
  }

  function focusTreePane() {
    treePaneRef.current?.focus();
  }

  function scheduleTreeSelect(node: TreeNode, key: string) {
    setActiveTreeKey(key);
    if (treeSelectTimer.current != null) window.clearTimeout(treeSelectTimer.current);
    treeSelectTimer.current = window.setTimeout(() => {
      treeSelectTimer.current = null;
      void onTreeSelect(node, key);
    }, 120);
  }

  function onTreeKeyDown(e: ReactKeyboardEvent<HTMLDivElement>) {
    if (!isTreeArrow(e.key)) return;
    e.preventDefault();
    const result = applyTreeArrow(e.key, visibleTreeItems, activeTreeKey, treeOpenKeys);
    setTreeOpenKeys(result.openKeys);
    if (!result.activeKey) return;
    const item = visibleTreeItems.find((row) => row.key === result.activeKey)
      || flattenVisible(leftRoots, result.openKeys).find((row) => row.key === result.activeKey);
    if (!item) {
      setActiveTreeKey(result.activeKey);
      return;
    }
    if (result.select) scheduleTreeSelect(item.node, item.key);
    else setActiveTreeKey(item.key);
  }

  async function onTreeSelect(node: TreeNode, key: string) {
    if (treeSelectTimer.current != null) {
      window.clearTimeout(treeSelectTimer.current);
      treeSelectTimer.current = null;
    }
    focusTreePane();
    setActiveTreeKey(key);
    if (node.inline != null) {
      await showInline(node.inline);
      return;
    }
    // Página com objeto: sempre seleciona o dicionário Page; Conteúdo carrega /Contents à parte.
    if (node.kind === "page" && typeof node.num === "number") {
      await showObject(node.num, node.gen ?? 0, node.page ?? null);
      return;
    }
    if (node.kind === "page" && node.page != null && node.num == null) {
      await showPageOnly(node.page);
      return;
    }
    if (typeof node.num === "number") {
      await showObject(node.num, node.gen ?? 0, null);
      return;
    }
    if (node.kind === "page" && node.page != null) await showPageOnly(node.page);
  }

  async function showEntry(row: StoredRow) {
    if (!bootstrap?.stored?.sections) return;
    const group = bootstrap.stored.sections[row.section];
    if (!group) return;
    const title = `${revName(group)} · XREF @${group.offset} · objeto ${row.number} ${row.generation}`;
    const req = ++selectionRef.current;
    setObjectView(null);
    setInlineIndex(null);
    setSelectedPageIndex(null);
    setPageStream(null);
    if (centerMode === "paint_flow" || centerMode === "hidden") setCenterMode("text");
    const body = await inspectorGet<Record<string, unknown>>(`/entry/${row.section}/${row.slot}`);
    if (req !== selectionRef.current || !body) return;
    setCenterPanel({ kind: "entry", title, data: body });
    setStatusNote(title);
  }

  async function fileHex(offset = 0) {
    const req = ++selectionRef.current;
    setObjectView(null);
    const data = await inspectorGet<{ start: number; stop: number; size: number; hex: string }>("/hex", { offset });
    if (req !== selectionRef.current || !data) return;
    setCenterPanel({ kind: "hexfile", ...data });
    setStatusNote(`HEX integral · byte ${data.start}`);
  }

  async function runAnalysisKey(key: string) {
    if (key === "hex") {
      await fileHex(0);
      return;
    }
    if (key === "diff") {
      setShowDiffPick(true);
      return;
    }
    if (key === "report") {
      await materializeAndSave("report", {}, "relatório JSON");
      return;
    }
    const req = ++selectionRef.current;
    setObjectView(null);
    const data = await inspectorGet<{ title?: string; result?: unknown }>(`/analysis/${key}`);
    if (req !== selectionRef.current || !data) return;
    setCenterPanel({
      kind: "forensic",
      title: data.title || key,
      data: data.result ?? data,
    });
    setStatusNote(data.title || key);
  }

  async function runDiff() {
    if (!diffA || !diffB || diffA === diffB) {
      setPanelError("Selecione revisões diferentes.");
      return;
    }
    setShowDiffPick(false);
    const req = ++selectionRef.current;
    setObjectView(null);
    const data = await inspectorGet<RevisionVisual>(`/diff/${diffA}/${diffB}/visual`);
    if (req !== selectionRef.current || !data) return;
    setCenterPanel({
      kind: "revision_visual",
      title: `Revisões R${diffA} → R${diffB} (páginas alteradas)`,
      data: {
        ...data,
        revision_before: data.revision_before ?? Number(diffA),
        revision_after: data.revision_after ?? Number(diffB),
      },
    });
    setStatusNote(
      data.changed_count
        ? `${data.changed_count} página(s) com alteração visual`
        : "Nenhuma página com diferença visual (pode haver só mudança de metadados/objetos)",
    );
  }

  async function doSearch() {
    const data = await inspectorGet<{ hits?: Array<Record<string, unknown>> }>("/search", { q: searchQ });
    if (data?.hits) setSearchHits(data.hits);
  }

  async function materializeAndSave(
    exportKind: ExportKind,
    fields: {
      num?: number;
      gen?: number;
      section?: number;
      revision?: number;
      inline_index?: number;
      revision_before?: number;
      revision_after?: number;
      page_index?: number;
    },
    label: string,
  ) {
    if (!evidenceId) return;
    if (!currentJobId) {
      setPanelError("Abra o inspetor (job) antes de salvar na custódia.");
      return;
    }
    clearMessage();
    setBusy(true);
    setPanelError("");
    try {
      const res = await api.post<{ artifact_filename: string }>(`/pdf-inspector/${evidenceId}/materialize`, {
        job_id: currentJobId,
        export_kind: exportKind,
        password: password || "",
        ...fields,
      });
      const filename = res.data.artifact_filename;
      const effective: Record<string, unknown> = { export_kind: exportKind };
      for (const [k, v] of Object.entries(fields)) {
        if (v !== undefined && v !== null) effective[k] = v;
      }
      await saveDerivativeArtifact(currentJobId, filename, label, effective);
    } catch (e: unknown) {
      const detail =
        (e as { response?: { data?: { detail?: string } } })?.response?.data?.detail ||
        (e instanceof Error ? e.message : "Falha ao materializar");
      setPanelError(String(detail));
    } finally {
      setBusy(false);
    }
  }

  async function saveInlineExport(kind: "inline_png" | "inline_stored") {
    if (inlineIndex == null) return;
    const label =
      kind === "inline_png"
        ? `inline-${inlineIndex}-png`
        : `inline-${inlineIndex}-bin`;
    await materializeAndSave(kind, { inline_index: inlineIndex }, label);
  }

  async function saveObjectExport(kind: "object_text" | "object_stored" | "stream_raw" | "stream_decoded") {
    if (inlineIndex != null) {
      setPanelError(
        "Imagem inline: use «PNG reconstruído» ou «bytes brutos» no menu Salvar (não é XObject do extract).",
      );
      return;
    }
    if (!objectView || objectView.num == null) return;
    const fields = { num: objectView.num, gen: objectView.gen ?? 0 };
    const labels: Record<typeof kind, string> = {
      object_text: `objeto-${fields.num}-${fields.gen}`,
      object_stored: `objeto-${fields.num}-${fields.gen}-gravado`,
      stream_raw: `objeto-${fields.num}-${fields.gen}-stream-gravado`,
      stream_decoded: `objeto-${fields.num}-${fields.gen}-stream-decodificado`,
    };
    await materializeAndSave(kind, fields, labels[kind]);
  }

  useEffect(() => {
    if (centerMode === "image" && objectView?.is_image && objectView.num != null && inlineIndex == null) {
      void loadImagePreview(objectView.num, objectView.gen ?? 0);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [centerMode]);

  useEffect(() => {
    if (!activeTreeKey || !treePaneRef.current) return;
    const row = Array.from(treePaneRef.current.querySelectorAll<HTMLElement>("[data-tree-key]")).find(
      (el) => el.dataset.treeKey === activeTreeKey,
    );
    row?.scrollIntoView({ block: "nearest" });
  }, [activeTreeKey, treeOpenKeys, leftTab]);

  useEffect(() => {
    return () => {
      if (treeSelectTimer.current != null) window.clearTimeout(treeSelectTimer.current);
    };
  }, []);

  if (!caseId) return null;

  const stored = bootstrap?.stored;
  const sections = stored?.sections || [];
  const storedRows = stored?.rows || [];
  const xrefRows = bootstrap?.xref || [];
  const warnings = bootstrap?.warnings || [];
  const ends = stored?.ends || {};

  const historyFor = (num: number | undefined) => {
    if (num == null || !sections.length) return null;
    const items = storedRows.filter((r) => r.number === num);
    if (!items.length) return null;
    return items;
  };

  function renderCenterBody(): ReactNode {
    if (centerPanel.kind === "idle") {
      return <pre style={preStyle}>{centerPanel.text}</pre>;
    }
    if (centerPanel.kind === "page") {
      if (centerPanel.tokens?.length) {
        return (
          <pre style={preStyle}>
            {centerPanel.tokens.map((t, i) =>
              t.t === "op" ? (
                <span key={i} style={{ color: "#1d4ed8", fontWeight: 600 }} title={t.d}>
                  {t.v}{" "}
                </span>
              ) : (
                <span key={i}>{t.v}</span>
              ),
            )}
          </pre>
        );
      }
      return <pre style={preStyle}>{centerPanel.content}</pre>;
    }
    if (centerPanel.kind === "hexfile") {
      const d = centerPanel;
      return (
        <div>
          <div style={{ display: "flex", flexWrap: "wrap", gap: 6, marginBottom: 8, fontSize: "0.8rem" }}>
            <span>
              Bytes [{d.start}, {d.stop}) de {d.size}
            </span>
            <button type="button" style={btn} disabled={!d.start} onClick={() => void fileHex(Math.max(0, d.start - 4096))}>
              Anterior
            </button>
            <button type="button" style={btn} disabled={d.stop >= d.size} onClick={() => void fileHex(d.stop)}>
              Próximo
            </button>
            <button type="button" style={btn} onClick={() => void fileHex(Math.max(0, d.size - 4096))}>
              Fim
            </button>
          </div>
          <pre style={preStyle}>{d.hex}</pre>
        </div>
      );
    }
    if (centerPanel.kind === "paint_flow") {
      return (
        <PaintFlowPanel
          evidenceId={evidenceId!}
          title={centerPanel.title}
          pageIndex={centerPanel.pageIndex}
          data={centerPanel.data}
          pwdParams={pwdParams}
          jobId={currentJobId}
          saving={saving || busy}
          onSaveJson={() =>
            void materializeAndSave(
              "paint_flow_json",
              { page_index: centerPanel.pageIndex },
              `paint-flow-p${centerPanel.pageIndex + 1}-json`,
            )
          }
          onSavePng={() =>
            void materializeAndSave(
              "paint_flow_png",
              { page_index: centerPanel.pageIndex },
              `paint-flow-p${centerPanel.pageIndex + 1}-png`,
            )
          }
        />
      );
    }
    if (centerPanel.kind === "hidden") {
      return (
        <HiddenPanel
          evidenceId={evidenceId!}
          title={centerPanel.title}
          pageIndex={centerPanel.pageIndex}
          data={centerPanel.data}
          pwdParams={pwdParams}
          jobId={currentJobId}
          saving={saving || busy}
          onSaveJson={() =>
            void materializeAndSave(
              "hidden_json",
              { page_index: centerPanel.pageIndex },
              `oculto-p${centerPanel.pageIndex + 1}-json`,
            )
          }
          onSaveOverlay={() =>
            void materializeAndSave(
              "hidden_overlay_png",
              { page_index: centerPanel.pageIndex },
              `oculto-p${centerPanel.pageIndex + 1}-overlay`,
            )
          }
          onSaveReconstruct={() =>
            void materializeAndSave(
              "hidden_reconstruct_png",
              { page_index: centerPanel.pageIndex },
              `oculto-p${centerPanel.pageIndex + 1}-reconstrucao`,
            )
          }
        />
      );
    }
    if (centerPanel.kind === "revision_visual") {
      return (
        <RevisionVisualPanel
          evidenceId={evidenceId!}
          title={centerPanel.title}
          data={centerPanel.data}
          pwdParams={pwdParams}
          jobId={currentJobId}
          saving={saving || busy}
          onReplaceData={(next) =>
            setCenterPanel({
              kind: "revision_visual",
              title:
                next.mode === "object"
                  ? `Revisões R${next.revision_before} → R${next.revision_after} (por objeto)`
                  : `Revisões R${next.revision_before} → R${next.revision_after} (páginas alteradas)`,
              data: next,
            })
          }
          onSaveDiff={(pageIndex) =>
            void materializeAndSave(
              "revision_page_diff",
              {
                revision_before: centerPanel.data.revision_before,
                revision_after: centerPanel.data.revision_after,
                page_index: pageIndex,
              },
              `diff-R${centerPanel.data.revision_before}-R${centerPanel.data.revision_after}-p${pageIndex + 1}`,
            )
          }
          onSaveTrio={(pageIndex) =>
            void materializeAndSave(
              "revision_page_trio",
              {
                revision_before: centerPanel.data.revision_before,
                revision_after: centerPanel.data.revision_after,
                page_index: pageIndex,
              },
              `trio-R${centerPanel.data.revision_before}-R${centerPanel.data.revision_after}-p${pageIndex + 1}`,
            )
          }
          onSaveOverlay={(pageIndex) =>
            void materializeAndSave(
              "revision_page_overlay",
              {
                revision_before: centerPanel.data.revision_before,
                revision_after: centerPanel.data.revision_after,
                page_index: pageIndex,
              },
              `overlay-R${centerPanel.data.revision_before}-R${centerPanel.data.revision_after}-p${pageIndex + 1}`,
            )
          }
        />
      );
    }
    if (centerPanel.kind === "forensic" || centerPanel.kind === "entry") {
      const title = centerPanel.title;
      const data = centerPanel.data;
      return (
        <div>
          <h3 style={{ margin: "0 0 8px", fontSize: "0.95rem" }}>{title}</h3>
          {centerPanel.kind === "entry" && (
            <EntryActions
              data={centerPanel.data}
              saving={saving || busy}
              onHex={(off) => void fileHex(off)}
              onSaveStored={(num, gen, section) =>
                void materializeAndSave(
                  "object_stored",
                  { num, gen, section },
                  `xref-${section}-objeto-${num}-${gen}`,
                )
              }
              onSaveStream={(num, gen, section) =>
                void materializeAndSave(
                  "stream_raw",
                  { num, gen, section },
                  `xref-${section}-objeto-${num}-${gen}-stream`,
                )
              }
            />
          )}
          {typeof data === "object" && data !== null ? (
            Object.entries(data as Record<string, unknown>).map(([k, v]) => <DetailTree key={k} name={k} value={v} />)
          ) : (
            <pre style={preStyle}>{String(data)}</pre>
          )}
        </div>
      );
    }
    // object modes — Conteúdo de Page usa pageStream (/Contents), sem exigir zerar objectView
    if (centerMode === "content" && selectedPageIndex != null && pageStream) {
      if (pageStream.tokens?.length) {
        return (
          <pre style={preStyle}>
            {pageStream.tokens.map((t, i) =>
              t.t === "op" ? (
                <span key={i} style={{ color: "#1d4ed8", fontWeight: 600 }} title={t.d}>
                  {t.v}{" "}
                </span>
              ) : (
                <span key={i}>{t.v}</span>
              ),
            )}
          </pre>
        );
      }
      return <pre style={preStyle}>{pageStream.content || "Não há stream de conteúdo."}</pre>;
    }

    const body = objectView;
    if (!body) return <pre style={preStyle}>Selecione um objeto.</pre>;
    if (centerMode === "image" && (body.is_image || inlineIndex != null)) {
      if (!imageUrl) {
        return <pre style={preStyle}>A miniatura não pôde ser gerada. Use Salvar → stream gravado (derivado).</pre>;
      }
      return (
        <img
          alt="objeto"
          src={imageUrl}
          style={{
            display: "block",
            maxWidth: zoom === "fit" ? "100%" : undefined,
            width: zoom === "fit" ? "100%" : undefined,
            transform: zoom === "fit" ? undefined : `scale(${Number(zoom) / 100})`,
            transformOrigin: "top left",
          }}
        />
      );
    }
    if (centerMode === "stored") {
      return (
        <pre style={preStyle}>
          {body.stored_hex ||
            "A xref gravada não tem um deslocamento solto para este objeto. Ele pode estar comprimido num stream."}
        </pre>
      );
    }
    if (centerMode === "hex") {
      return <pre style={preStyle}>{body.hex || "Este objeto não é um stream."}</pre>;
    }
    if (centerMode === "content") {
      if (body.tokens?.length) {
        return (
          <pre style={preStyle}>
            {body.tokens.map((t, i) =>
              t.t === "op" ? (
                <span key={i} style={{ color: "#1d4ed8", fontWeight: 600 }} title={t.d}>
                  {t.v}{" "}
                </span>
              ) : (
                <span key={i}>{t.v}</span>
              ),
            )}
          </pre>
        );
      }
      return <pre style={preStyle}>{body.content || body.stream || "Não há stream de conteúdo."}</pre>;
    }
    if (centerMode === "stream") {
      return <pre style={preStyle}>{(body.stream || "") + "\n\n" + (body.content || body.text || "")}</pre>;
    }
    return (
      <pre style={preStyle}>
        {`Objeto ${body.num ?? ""} ${body.gen ?? ""} (${body.kind})\n${body.stream || ""}\n\n${body.text || ""}`}
      </pre>
    );
  }

  const parametersPanel = (
    <div style={{ display: "flex", flexDirection: "column", gap: "0.65rem", marginTop: "0.35rem" }}>
      <label style={{ fontSize: "0.85rem", color: "#374151" }}>
        Senha do PDF (opcional)
        <input type="password" value={password} onChange={(e) => setPassword(e.target.value)} style={inputStyle} />
      </label>
      <ProcessButton
        onClick={process}
        disabled={!evidenceId || runtimeOk === false}
        running={running}
        progress={progress}
        progressLabel={progressLabel}
        label="Abrir no inspetor"
      />
      {result && (
        <div style={{ fontSize: "0.8rem", color: "#4b5563" }}>
          Páginas: {String(result.page_count ?? bootstrap?.summary?.pages ?? "—")} · Objetos:{" "}
          {String(result.object_count ?? bootstrap?.summary?.objects ?? "—")}
          {bootstrap?.recovered ? " · reconstrução qpdf" : ""}
        </div>
      )}
      {evidenceId && caseId && (!embedded || objectView?.file_offset != null) ? (
        <p style={{ margin: 0, display: "flex", gap: "0.75rem", flexWrap: "wrap" }}>
          {!embedded ? (
            <HexJumpLink caseId={caseId} evidenceId={evidenceId} origin="Inspetor PDF" keep={hexKeep} />
          ) : null}
          {objectView?.file_offset != null ? (
            <HexJumpLink
              caseId={caseId}
              evidenceId={evidenceId}
              offset={objectView.file_offset}
              length={objectView.stored_length ?? 1}
              origin="Inspetor PDF"
              keep={{ ...hexKeep, obj: objectView.num != null ? `${objectView.num}-${objectView.gen ?? 0}` : null }}
            >
              {objectView.num != null ? `Ver nos bytes do objeto ${objectView.num} ${objectView.gen ?? 0}` : "Ver nos bytes"}
            </HexJumpLink>
          ) : null}
        </p>
      ) : null}
    </div>
  );

  const workspace = !bootstrap ? (
    <div style={{ fontSize: "0.85rem", color: "#6b7280" }}>
      Selecione um PDF e clique em “Abrir no inspetor”. A experiência espelha o inspetor legado (árvore hierarchy, XREF
      gravada, modos de objeto e forense).
    </div>
  ) : (
    <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
      {/* menu forense + ferramentas */}
      <div style={{ display: "flex", flexWrap: "wrap", gap: 6, alignItems: "center" }}>
        {FORENSIC_ACTIONS.map((a) => (
          <button key={a.key} type="button" style={btn} disabled={busy} onClick={() => void runAnalysisKey(a.key)}>
            {a.label}
          </button>
        ))}
        <button type="button" style={btn} onClick={() => setShowProps(true)}>
          Propriedades
        </button>
        <button type="button" style={btn} onClick={() => setShowWarnings(true)}>
          Avisos
        </button>
        <button
          type="button"
          style={btn}
          disabled={saving || busy || !currentJobId}
          onClick={() => void materializeAndSave("bootstrap", {}, "bootstrap estrutural")}
        >
          Salvar bootstrap
        </button>
        <input
          value={searchQ}
          onChange={(e) => setSearchQ(e.target.value)}
          placeholder="Buscar objeto, tipo ou texto"
          style={{ ...inputStyle, width: 200, margin: 0, display: "inline-block" }}
          onKeyDown={(e) => e.key === "Enter" && void doSearch()}
        />
        <button type="button" style={btn} onClick={() => void doSearch()}>
          Localizar
        </button>
      </div>

      {searchHits.length > 0 && (
        <div style={{ ...pane, maxHeight: 100, overflow: "auto", padding: 6, fontSize: "0.78rem" }}>
          {searchHits.map((h, i) => (
            <div
              key={i}
              style={{ cursor: "pointer" }}
              onClick={() => {
                const num = Number(h.number ?? h.num);
                const gen = Number(h.generation ?? h.gen ?? 0);
                if (!Number.isNaN(num)) void showObject(num, gen);
              }}
            >
              {JSON.stringify(h)}
            </div>
          ))}
        </div>
      )}

      <div style={{ display: "flex", flexDirection: "column", gap: 0 }}>
        <div
          ref={layoutRowRef}
          style={{
            display: "flex",
            flexDirection: "row",
            alignItems: "stretch",
            height: layout.height,
            minHeight: LAYOUT_MIN_HEIGHT,
            maxHeight: "85vh",
            gap: 0,
          }}
        >
          {/* LEFT */}
          <div style={{ ...pane, width: `${layout.leftPct}%`, flex: "0 0 auto", minWidth: 160 }}>
            <div style={paneTabs}>
              {(
                [
                  ["tree", "Árvore"],
                  ["pages", "Páginas"],
                  ["fonts", "Fontes"],
                  ["images", "Imagens"],
                ] as const
              ).map(([id, label]) => (
                <button key={id} type="button" style={leftTab === id ? tabActive : tab} onClick={() => setLeftTab(id)}>
                  {label}
                </button>
              ))}
            </div>
            <div
              ref={treePaneRef}
              role="tree"
              tabIndex={0}
              aria-label="Árvore de objetos. Setas cima e baixo navegam; esquerda recolhe; direita expande."
              onKeyDown={onTreeKeyDown}
              onMouseDown={focusTreePane}
              style={{ ...paneBody, outline: "none" }}
            >
              {leftRoots.map((n, i) => (
                <TreeList
                  key={n.id || n.label || i}
                  node={n}
                  depth={0}
                  activeKey={activeTreeKey}
                  onSelect={onTreeSelect}
                  pathKey={`root-${i}`}
                  openKeys={treeOpenKeys}
                  onToggle={toggleTreeKey}
                />
              ))}
              {!leftRoots.length && <span style={{ color: "#9ca3af" }}>(vazio)</span>}
            </div>
          </div>

          <PanelResizeHandle
            orientation="vertical"
            title="Arrastar para ajustar largura · duplo-clique restaura"
            onDoubleClick={() => setLayout((prev) => persistInspectorLayout({ ...prev, leftPct: DEFAULT_LAYOUT.leftPct }))}
            onDelta={(dx) => {
              const rowW = layoutRowRef.current?.clientWidth || 1;
              const dPct = (dx / rowW) * 100;
              setLayout((prev) => {
                const leftPct = clamp(prev.leftPct + dPct, LAYOUT_MIN_SIDE_PCT, 48);
                const maxLeft = 100 - prev.rightPct - LAYOUT_MIN_CENTER_PCT;
                return persistInspectorLayout({ ...prev, leftPct: Math.min(leftPct, maxLeft) });
              });
            }}
          />

          {/* CENTER */}
          <div style={{ ...pane, flex: "1 1 0", minWidth: 220 }}>
            <div style={paneTabs}>
              {(
                [
                  ["text", "Objeto"],
                  ["hex", "HEX"],
                  ["content", "Conteúdo"],
                  ["paint_flow", "Fluxo"],
                  ["hidden", "Oculto"],
                  ["stream", "Stream"],
                  ["image", "Imagem"],
                  ["stored", "Gravado"],
                ] as const
              ).map(([id, label]) => {
                const pageOnly = id === "paint_flow" || id === "hidden";
                const disabled = pageOnly && selectedPageIndex == null;
                return (
                  <button
                    key={id}
                    type="button"
                    style={centerMode === id ? tabActive : tab}
                    disabled={disabled || busy}
                    title={
                      pageOnly && selectedPageIndex == null
                        ? "Selecione uma página na Árvore ou em Páginas"
                        : id === "paint_flow" && selectedPageIndex != null
                          ? `Fluxo de desenho · página ${selectedPageIndex + 1}`
                          : id === "hidden" && selectedPageIndex != null
                            ? `Conteúdo oculto · página ${selectedPageIndex + 1}`
                            : undefined
                    }
                    onClick={() => void selectCenterMode(id)}
                  >
                    {label}
                  </button>
                );
              })}
              <div style={{ position: "relative", display: "inline-block" }}>
                <details>
                  <summary style={{ ...btn, listStyle: "none", cursor: "pointer" }}>
                    {saving ? "Salvando…" : "Salvar na custódia"}
                  </summary>
                  <div style={dropdown}>
                    {inlineIndex != null ? (
                      <>
                        <button
                          type="button"
                          style={menuItem}
                          disabled={saving || busy}
                          onClick={() => void saveInlineExport("inline_png")}
                        >
                          PNG reconstruído (inline)
                        </button>
                        <button
                          type="button"
                          style={menuItem}
                          disabled={saving || busy}
                          onClick={() => void saveInlineExport("inline_stored")}
                        >
                          Bytes brutos (inline)
                        </button>
                      </>
                    ) : (
                      <>
                        <button
                          type="button"
                          style={menuItem}
                          disabled={saving || busy}
                          onClick={() => void saveObjectExport("object_text")}
                        >
                          Objeto (texto)
                        </button>
                        <button
                          type="button"
                          style={menuItem}
                          disabled={saving || busy}
                          onClick={() => void saveObjectExport("object_stored")}
                        >
                          Trecho gravado
                        </button>
                        <button
                          type="button"
                          style={menuItem}
                          disabled={saving || busy}
                          onClick={() => void saveObjectExport("stream_raw")}
                        >
                          Stream gravado
                        </button>
                        <button
                          type="button"
                          style={menuItem}
                          disabled={saving || busy}
                          onClick={() => void saveObjectExport("stream_decoded")}
                        >
                          Stream decodificado
                        </button>
                      </>
                    )}
                    <button
                      type="button"
                      style={menuItem}
                      disabled={saving || busy || !currentJobId}
                      onClick={() => void materializeAndSave("report", {}, "relatório JSON")}
                    >
                      Relatório JSON
                    </button>
                  </div>
                </details>
              </div>
              <label style={{ fontSize: "0.75rem", display: "flex", alignItems: "center", gap: 4 }}>
                Zoom
                <select
                  value={String(zoom)}
                  onChange={(e) => setZoom(e.target.value === "fit" ? "fit" : Number(e.target.value))}
                  style={{ fontSize: "0.75rem" }}
                >
                  {["fit", "25", "50", "75", "100", "150", "200", "300", "400"].map((z) => (
                    <option key={z} value={z}>
                      {z === "fit" ? "Ajustar" : z}
                    </option>
                  ))}
                </select>
              </label>
              <button
                type="button"
                style={{ ...btn, marginLeft: "auto", fontSize: "0.72rem" }}
                title="Restaurar larguras e altura padrão"
                onClick={() => setLayout(persistInspectorLayout({ ...DEFAULT_LAYOUT }))}
              >
                Layout
              </button>
            </div>
            <div style={paneBody}>{renderCenterBody()}</div>
            <div style={refsBar}>
              {objectView && (
                <>
                  <RefLine
                    title="Referências deste objeto:"
                    rows={objectView.refs_to || []}
                    onOpen={(n, g) => void showObject(n, g)}
                  />
                  <RefLine
                    title="Usado por:"
                    rows={objectView.refs_from || []}
                    onOpen={(n, g) => void showObject(n, g)}
                  />
                  {objectView.notes?.length ? <div>{objectView.notes.join(" ")}</div> : null}
                  {historyFor(objectView.num) && (
                    <div style={{ display: "flex", flexWrap: "wrap", gap: 4, alignItems: "center" }}>
                      <span>Histórico · objeto {objectView.num}:</span>
                      {historyFor(objectView.num)!.map((row) => {
                        const group = sections[row.section];
                        return (
                          <button key={`${row.section}:${row.slot}`} type="button" style={btn} onClick={() => void showEntry(row)}>
                            {group ? revName(group) : "?"} · XREF @{group?.offset} · {row.change || row.kind}
                          </button>
                        );
                      })}
                    </div>
                  )}
                </>
              )}
            </div>
          </div>

          <PanelResizeHandle
            orientation="vertical"
            title="Arrastar para ajustar largura · duplo-clique restaura"
            onDoubleClick={() =>
              setLayout((prev) => persistInspectorLayout({ ...prev, rightPct: DEFAULT_LAYOUT.rightPct }))
            }
            onDelta={(dx) => {
              const rowW = layoutRowRef.current?.clientWidth || 1;
              const dPct = (dx / rowW) * 100;
              setLayout((prev) => {
                const rightPct = clamp(prev.rightPct - dPct, LAYOUT_MIN_SIDE_PCT, 48);
                const maxRight = 100 - prev.leftPct - LAYOUT_MIN_CENTER_PCT;
                return persistInspectorLayout({ ...prev, rightPct: Math.min(rightPct, maxRight) });
              });
            }}
          />

          {/* RIGHT XREF */}
          <div style={{ ...pane, width: `${layout.rightPct}%`, flex: "0 0 auto", minWidth: 180 }}>
            <div style={paneTabs}>
              <span style={{ fontSize: "0.8rem", fontWeight: 600, padding: "0 4px" }}>
                XREF ({sections.length})
              </span>
              <button type="button" style={xrefView === "stored" ? tabActive : tab} onClick={() => setXrefView("stored")}>
                Gravada
              </button>
              <button
                type="button"
                style={xrefView === "interpreted" ? tabActive : tab}
                onClick={() => setXrefView("interpreted")}
              >
                Interpretada
              </button>
            </div>
            <div style={{ display: "flex", gap: 4, padding: 6 }}>
              <input
                value={xrefFilter}
                onChange={(e) => setXrefFilter(e.target.value)}
                placeholder="ID, tipo ou referência"
                style={{ ...inputStyle, margin: 0, flex: 1 }}
              />
              {xrefView === "stored" && (
                <button type="button" style={btn} onClick={() => setFoldAll((v) => !v)}>
                  {foldAll ? "Expandir" : "Recolher"}
                </button>
              )}
            </div>
            <div style={paneBody}>
              {xrefView === "interpreted" ? (
                <table style={tableStyle}>
                  <thead>
                    <tr>
                      <th>ID</th>
                      <th>Tipo</th>
                      <th>Usos</th>
                    </tr>
                  </thead>
                  <tbody>
                    {xrefRows
                      .filter((row) => {
                        const blob = `${row.num} ${row.gen} ${row.kind}`.toLowerCase();
                        return !xrefFilter || blob.includes(xrefFilter.toLowerCase());
                      })
                      .map((row) => (
                        <tr
                          key={`${row.num}-${row.gen}`}
                          style={{ cursor: "pointer" }}
                          onClick={() => void showObject(row.num, row.gen)}
                        >
                          <td>
                            {row.num} {row.gen}
                          </td>
                          <td>{row.kind}</td>
                          <td>{row.used_by}</td>
                        </tr>
                      ))}
                  </tbody>
                </table>
              ) : (
                <StoredXrefPanel
                  sections={sections}
                  rows={storedRows}
                  ends={ends}
                  linearized={!!stored?.linearized}
                  recovered={!!bootstrap.recovered}
                  filter={xrefFilter}
                  foldAll={foldAll}
                  saving={saving || busy}
                  onEntry={(row) => void showEntry(row)}
                  onHex={(off) => void fileHex(off)}
                  onSaveRevision={(rev) =>
                    void materializeAndSave("revision", { revision: rev }, `revisao-${rev}`)
                  }
                  onTrailer={(section) => {
                    setCenterPanel({
                      kind: "forensic",
                      title: `XREF @${section.offset} · ${revName(section)}`,
                      data: {
                        meta: `${section.role || section.kind} · /Prev ${section.prev ?? "—"} · /XRefStm ${section.supplement ?? "—"}`,
                        trailer: section.trailer || "Dicionário não confirmado.",
                      },
                    });
                  }}
                />
              )}
            </div>
          </div>
        </div>

        <PanelResizeHandle
          orientation="horizontal"
          title="Arrastar para ajustar altura · duplo-clique restaura"
          onDoubleClick={() => setLayout((prev) => persistInspectorLayout({ ...prev, height: DEFAULT_LAYOUT.height }))}
          onDelta={(_dx, dy) => {
            setLayout((prev) =>
              persistInspectorLayout({
                ...prev,
                height: clamp(prev.height + dy, LAYOUT_MIN_HEIGHT, Math.round(window.innerHeight * 0.9)),
              }),
            );
          }}
        />
      </div>

      <div style={{ fontSize: "0.78rem", color: "#6b7280" }}>
        {statusNote || "—"}
        {busy || saving ? " · consultando…" : ""}
        {currentJobId ? ` · job ${currentJobId.slice(0, 8)}…` : ""}
      </div>
      {saveMessage && <MessageBox type={saveMessage.type} text={saveMessage.text} />}
      {panelError && <MessageBox type="err" text={panelError} />}

      {showWarnings && (
        <Modal title="Avisos de interpretação" onClose={() => setShowWarnings(false)}>
          <pre style={preStyle}>
            {warnings.length
              ? warnings.join("\n\n")
              : bootstrap.recovered
                ? "Leitura com reconstrução qpdf; sem avisos adicionais listados."
                : "Nenhum aviso de interpretação."}
          </pre>
        </Modal>
      )}
      {showProps && bootstrap.summary && (
        <Modal title="Propriedades" onClose={() => setShowProps(false)}>
          <pre style={preStyle}>
            {[
              `Arquivo: ${bootstrap.summary.filename}`,
              `Tamanho: ${bootstrap.summary.file_size}`,
              `PDF: ${bootstrap.summary.pdf_version}`,
              `Páginas: ${bootstrap.summary.pages}`,
              ...Object.entries(bootstrap.summary.info || {}).map(([k, v]) => `${k}: ${v}`),
              "",
              `Segurança: ${JSON.stringify(bootstrap.security || {}, null, 2)}`,
            ].join("\n")}
          </pre>
        </Modal>
      )}
      {showDiffPick && (
        <Modal title="Comparar revisões" onClose={() => setShowDiffPick(false)}>
          <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
            <select value={diffA} onChange={(e) => setDiffA(e.target.value)}>
              {Object.keys(ends).map((id) => (
                <option key={id} value={id}>
                  Revisão {id}
                </option>
              ))}
            </select>
            <span>→</span>
            <select value={diffB} onChange={(e) => setDiffB(e.target.value)}>
              {Object.keys(ends).map((id) => (
                <option key={id} value={id}>
                  Revisão {id}
                </option>
              ))}
            </select>
            <button type="button" style={btnPrimary} onClick={() => void runDiff()}>
              Comparar
            </button>
          </div>
          {Object.keys(ends).length < 2 && <p style={{ color: "#b45309" }}>Não há duas revisões com limites confirmados.</p>}
        </Modal>
      )}
    </div>
  );

  return (
    <TechniquePageShell
      caseId={caseId}
      techniqueId="pdf_inspector"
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
      runtimeOk={runtimeOk}
      runtimeReason={runtimeStatus?.reason || ""}
      parametersPanel={parametersPanel}
      resultPanel={workspace}
    />
  );
}

/* ---------- subcomponents ---------- */

function PaintFlowPanel({
  evidenceId,
  title,
  pageIndex,
  data: initialData,
  pwdParams,
  jobId,
  saving,
  onSaveJson,
  onSavePng,
}: {
  evidenceId: string;
  title: string;
  pageIndex: number;
  data: PaintFlowAnalysis;
  pwdParams: Record<string, string>;
  jobId: string | null;
  saving: boolean;
  onSaveJson: () => void;
  onSavePng: () => void;
}) {
  const [data, setData] = useState(initialData);
  const [view, setView] = useState<PaintFlowView>(paintFlowViewOf(initialData.view));
  const [overlayUrl, setOverlayUrl] = useState<string | null>(null);
  const [loadErr, setLoadErr] = useState("");
  const [viewBusy, setViewBusy] = useState(false);
  const [overlayBusy, setOverlayBusy] = useState(false);
  const [activeOrd, setActiveOrd] = useState<number | null>(null);
  const [visibleOrds, setVisibleOrds] = useState<Set<number>>(
    () => new Set((initialData.runs || []).map((r) => r.ord)),
  );
  const urlRef = useRef<string | null>(null);

  useEffect(() => {
    setData(initialData);
    setView(paintFlowViewOf(initialData.view));
    setVisibleOrds(new Set((initialData.runs || []).map((r) => r.ord)));
  }, [initialData]);

  useEffect(() => {
    return () => {
      if (urlRef.current) URL.revokeObjectURL(urlRef.current);
    };
  }, []);

  const visibleKey = useMemo(() => {
    const runs = data.runs || [];
    if (!runs.length) return "";
    const all = runs.every((r) => visibleOrds.has(r.ord));
    if (all) return "all";
    if (visibleOrds.size === 0) return "none";
    return [...visibleOrds].sort((a, b) => a - b).join(",");
  }, [data.runs, visibleOrds]);

  useEffect(() => {
    let cancelled = false;
    async function load() {
      setLoadErr("");
      setOverlayBusy(true);
      try {
        const params: Record<string, string> = { ...pwdParams, view };
        if (visibleKey === "none") params.visible = "";
        else if (visibleKey !== "all") params.visible = visibleKey;
        const res = await api.get(`/pdf-inspector/${evidenceId}/page/${pageIndex}/paint-flow.png`, {
          params,
          responseType: "blob",
        });
        if (cancelled) return;
        if (urlRef.current) URL.revokeObjectURL(urlRef.current);
        const url = URL.createObjectURL(res.data);
        urlRef.current = url;
        setOverlayUrl(url);
      } catch (e: unknown) {
        if (cancelled) return;
        const detail =
          (e as { response?: { data?: { detail?: string } } })?.response?.data?.detail ||
          "Falha ao renderizar overlay do fluxo";
        setLoadErr(String(detail));
        setOverlayUrl(null);
      } finally {
        if (!cancelled) setOverlayBusy(false);
      }
    }
    void load();
    return () => {
      cancelled = true;
    };
  }, [evidenceId, pageIndex, pwdParams, view, visibleKey]);

  async function switchView(next: PaintFlowView) {
    if (next === view) return;
    setViewBusy(true);
    setLoadErr("");
    try {
      const res = await api.get<PaintFlowAnalysis>(
        `/pdf-inspector/${evidenceId}/page/${pageIndex}/paint-flow`,
        { params: { ...pwdParams, view: next } },
      );
      setData(res.data);
      setView(next);
      setActiveOrd(null);
      setVisibleOrds(new Set((res.data.runs || []).map((r) => r.ord)));
    } catch (e: unknown) {
      const detail =
        (e as { response?: { data?: { detail?: string } } })?.response?.data?.detail ||
        "Falha ao alternar visão";
      setLoadErr(String(detail));
    } finally {
      setViewBusy(false);
    }
  }

  const runs = data.runs || [];

  function toggleOrd(ord: number, on: boolean) {
    setVisibleOrds((prev) => {
      const next = new Set(prev);
      if (on) next.add(ord);
      else next.delete(ord);
      return next;
    });
  }

  function setAllVisible(on: boolean) {
    if (on) setVisibleOrds(new Set(runs.map((r) => r.ord)));
    else setVisibleOrds(new Set());
  }

  const viewLabel =
    view === "layers" ? "camadas" : view === "grouped" ? "agrupada" : "detalhada";
  const visibleCount = runs.filter((r) => visibleOrds.has(r.ord)).length;
  const allVisible = runs.length > 0 && visibleCount === runs.length;
  const noneVisible = visibleCount === 0;
  const masterCheckboxRef = useRef<HTMLInputElement | null>(null);

  useEffect(() => {
    const el = masterCheckboxRef.current;
    if (el) el.indeterminate = !allVisible && !noneVisible && runs.length > 0;
  }, [allVisible, noneVisible, runs.length]);

  return (
    <div>
      <h3 style={{ margin: "0 0 6px", fontSize: "0.95rem" }}>{title}</h3>
      <div style={{ fontSize: "0.78rem", color: "#6b7280", marginBottom: 8 }}>
        Visão {viewLabel} · {data.run_count}{" "}
        {view === "layers" ? "camada(s)" : "etapa(s)"}
        {data.raw_run_count != null ? ` · ${data.raw_run_count} runs` : ""}
        {data.grouped_run_count != null ? ` · ${data.grouped_run_count} agrupadas` : ""}
        {data.layer_count != null ? ` · ${data.layer_count} camadas` : ""}
        {` · overlay ${visibleCount}/${runs.length}`}
      </div>
      {data.disclaimer && <div style={{ ...alertStyle, marginBottom: 8 }}>{data.disclaimer}</div>}
      {data.method && (
        <div style={{ fontSize: "0.75rem", color: "#6b7280", marginBottom: 8 }}>{data.method}</div>
      )}
      <div style={{ display: "flex", flexWrap: "wrap", gap: 6, marginBottom: 8 }}>
        <button
          type="button"
          style={view === "layers" ? tabActive : btn}
          disabled={viewBusy}
          onClick={() => void switchView("layers")}
        >
          Camadas
        </button>
        <button
          type="button"
          style={view === "grouped" ? tabActive : btn}
          disabled={viewBusy}
          onClick={() => void switchView("grouped")}
        >
          Agrupado
        </button>
        <button
          type="button"
          style={view === "raw" ? tabActive : btn}
          disabled={viewBusy}
          onClick={() => void switchView("raw")}
        >
          Detalhado
        </button>
        <button type="button" style={btn} disabled={saving || !jobId} onClick={onSaveJson}>
          {saving ? "Salvando…" : "Salvar JSON"}
        </button>
        <button type="button" style={btn} disabled={saving || !jobId} onClick={onSavePng}>
          {saving ? "Salvando…" : "Salvar PNG overlay"}
        </button>
      </div>
      {loadErr && <MessageBox type="err" text={loadErr} />}
      <div
        style={{
          display: "grid",
          gridTemplateColumns: "minmax(280px, 1.1fr) minmax(260px, 1fr)",
          gap: 10,
          alignItems: "start",
        }}
      >
        <div style={{ border: "1px solid #e5e7eb", borderRadius: 6, overflow: "auto", maxHeight: 420 }}>
          <table style={tableStyle}>
            <thead>
              <tr>
                <th title="Desenhar hachura no overlay">
                  <label
                    style={{ display: "inline-flex", alignItems: "center", gap: 4, cursor: runs.length ? "pointer" : "default" }}
                    onClick={(e) => e.stopPropagation()}
                  >
                    <input
                      ref={masterCheckboxRef}
                      type="checkbox"
                      checked={allVisible}
                      disabled={!runs.length}
                      aria-label="Marcar ou desmarcar todas as camadas no overlay"
                      onChange={(e) => setAllVisible(e.target.checked)}
                    />
                    Ver
                  </label>
                </th>
                <th>#</th>
                <th>{view === "layers" ? "Camada" : "Tipo"}</th>
                <th>Recurso</th>
                <th>Rótulo sugerido</th>
                <th>Amostra</th>
                {view === "layers" ? <th>Membros</th> : null}
              </tr>
            </thead>
            <tbody>
              {runs.map((run) => {
                const rgb = run.color || [120, 120, 120];
                const active = activeOrd === run.ord;
                const shown = visibleOrds.has(run.ord);
                return (
                  <tr
                    key={run.ord}
                    style={{
                      cursor: "pointer",
                      background: active ? "#f3f4f6" : undefined,
                      opacity: shown ? 1 : 0.55,
                    }}
                    onClick={() => setActiveOrd(run.ord)}
                    title={run.flags?.join(", ") || undefined}
                  >
                    <td onClick={(e) => e.stopPropagation()}>
                      <input
                        type="checkbox"
                        checked={shown}
                        aria-label={`Mostrar camada ${run.ord} no overlay`}
                        onChange={(e) => toggleOrd(run.ord, e.target.checked)}
                      />
                    </td>
                    <td>
                      <span
                        style={{
                          display: "inline-block",
                          minWidth: 18,
                          padding: "0 4px",
                          borderRadius: 3,
                          color: "#fff",
                          background: `rgb(${rgb[0]},${rgb[1]},${rgb[2]})`,
                          fontWeight: 600,
                          textAlign: "center",
                        }}
                      >
                        {run.ord}
                      </span>
                    </td>
                    <td>{run.layer_key || run.kind}</td>
                    <td>
                      {run.resource || "—"}
                      {run.basefont ? ` (${run.basefont})` : ""}
                    </td>
                    <td>{run.suggested_label || "—"}</td>
                    <td style={{ maxWidth: 160, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                      {run.sample || "—"}
                    </td>
                    {view === "layers" ? (
                      <td style={{ whiteSpace: "nowrap" }}>
                        {run.raw_count ?? "—"}
                        {run.member_kinds?.length
                          ? ` (${run.member_kinds.join(", ")})`
                          : ""}
                      </td>
                    ) : null}
                  </tr>
                );
              })}
              {!runs.length && (
                <tr>
                  <td colSpan={view === "layers" ? 7 : 6} style={{ color: "#9ca3af" }}>
                    Nenhuma etapa identificada
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
        <div style={{ border: "1px solid #e5e7eb", borderRadius: 6, padding: 6 }}>
          <div style={{ fontSize: "0.75rem", fontWeight: 600, marginBottom: 4 }}>
            Overlay numerado
            {overlayBusy ? " · atualizando…" : ""}
          </div>
          {overlayUrl ? (
            <ZoomableImageViewer
              src={overlayUrl}
              alt={`Fluxo de desenho p${pageIndex + 1}`}
              label={`Página ${pageIndex + 1}`}
              height={380}
              showResetButton
            />
          ) : (
            <div style={{ fontSize: "0.75rem", color: "#9ca3af" }}>Carregando overlay…</div>
          )}
          {activeOrd != null && (
            <div style={{ fontSize: "0.75rem", marginTop: 6, color: "#4b5563" }}>
              Etapa {activeOrd} selecionada
              {!visibleOrds.has(activeOrd) ? " (oculta no overlay)" : ""}
              {runs.find((r) => r.ord === activeOrd)?.bbox_px ||
              (runs.find((r) => r.ord === activeOrd)?.member_bboxes_px?.length ?? 0) > 0
                ? ""
                : " (sem bbox estimado — só listada)"}
            </div>
          )}
        </div>
      </div>
      {data.summary_text && (
        <details style={{ marginTop: 10 }}>
          <summary style={{ cursor: "pointer", fontSize: "0.85rem" }}>Texto estruturado</summary>
          <pre style={{ ...preStyle, marginTop: 6 }}>{data.summary_text}</pre>
        </details>
      )}
    </div>
  );
}

function HiddenPanel({
  evidenceId,
  title,
  pageIndex,
  data: initialData,
  pwdParams,
  jobId,
  saving,
  onSaveJson,
  onSaveOverlay,
  onSaveReconstruct,
}: {
  evidenceId: string;
  title: string;
  pageIndex: number;
  data: HiddenAnalysis;
  pwdParams: Record<string, string>;
  jobId: string | null;
  saving: boolean;
  onSaveJson: () => void;
  onSaveOverlay: () => void;
  onSaveReconstruct: () => void;
}) {
  const [data, setData] = useState(initialData);
  const [viewMode, setViewMode] = useState<"overlay" | "reconstruct">("overlay");
  const [overlayUrl, setOverlayUrl] = useState<string | null>(null);
  const [loadErr, setLoadErr] = useState("");
  const [overlayBusy, setOverlayBusy] = useState(false);
  const [activeOrd, setActiveOrd] = useState<number | null>(null);
  const [visibleOrds, setVisibleOrds] = useState<Set<number>>(
    () => new Set((initialData.items || []).map((r) => r.ord)),
  );
  const urlRef = useRef<string | null>(null);

  useEffect(() => {
    setData(initialData);
    setVisibleOrds(new Set((initialData.items || []).map((r) => r.ord)));
  }, [initialData]);

  useEffect(() => {
    return () => {
      if (urlRef.current) URL.revokeObjectURL(urlRef.current);
    };
  }, []);

  const items = data.items || [];
  const visibleKey = useMemo(() => {
    if (!items.length) return "";
    const all = items.every((r) => visibleOrds.has(r.ord));
    if (all) return "all";
    if (visibleOrds.size === 0) return "none";
    return [...visibleOrds].sort((a, b) => a - b).join(",");
  }, [items, visibleOrds]);

  useEffect(() => {
    let cancelled = false;
    async function load() {
      setLoadErr("");
      setOverlayBusy(true);
      try {
        const params: Record<string, string> = { ...pwdParams, mode: viewMode };
        if (visibleKey === "none") params.visible = "";
        else if (visibleKey !== "all" && visibleKey !== "") params.visible = visibleKey;
        const res = await api.get(`/pdf-inspector/${evidenceId}/page/${pageIndex}/hidden.png`, {
          params,
          responseType: "blob",
        });
        if (cancelled) return;
        if (urlRef.current) URL.revokeObjectURL(urlRef.current);
        const url = URL.createObjectURL(res.data);
        urlRef.current = url;
        setOverlayUrl(url);
      } catch (e: unknown) {
        if (cancelled) return;
        const detail =
          (e as { response?: { data?: { detail?: string } } })?.response?.data?.detail ||
          "Falha ao renderizar conteúdo oculto";
        setLoadErr(String(detail));
        setOverlayUrl(null);
      } finally {
        if (!cancelled) setOverlayBusy(false);
      }
    }
    void load();
    return () => {
      cancelled = true;
    };
  }, [evidenceId, pageIndex, pwdParams, viewMode, visibleKey]);

  function toggleOrd(ord: number, on: boolean) {
    setVisibleOrds((prev) => {
      const next = new Set(prev);
      if (on) next.add(ord);
      else next.delete(ord);
      return next;
    });
  }

  function setAllVisible(on: boolean) {
    if (on) setVisibleOrds(new Set(items.map((r) => r.ord)));
    else setVisibleOrds(new Set());
  }

  const visibleCount = items.filter((r) => visibleOrds.has(r.ord)).length;
  const allVisible = items.length > 0 && visibleCount === items.length;
  const noneVisible = visibleCount === 0;
  const masterCheckboxRef = useRef<HTMLInputElement | null>(null);

  useEffect(() => {
    const el = masterCheckboxRef.current;
    if (el) el.indeterminate = !allVisible && !noneVisible && items.length > 0;
  }, [allVisible, noneVisible, items.length]);

  return (
    <div>
      <h3 style={{ margin: "0 0 6px", fontSize: "0.95rem" }}>{title}</h3>
      <div style={{ fontSize: "0.78rem", color: "#6b7280", marginBottom: 8 }}>
        {data.item_count} elemento(s) · vista {visibleCount}/{items.length}
        {data.truncated ? " · lista truncada" : ""}
      </div>
      {data.disclaimer && <div style={{ ...alertStyle, marginBottom: 8 }}>{data.disclaimer}</div>}
      {data.method && (
        <div style={{ fontSize: "0.75rem", color: "#6b7280", marginBottom: 8 }}>{data.method}</div>
      )}
      {(data.off_layers || []).length > 0 && (
        <div style={{ fontSize: "0.75rem", color: "#6b7280", marginBottom: 8 }}>
          Camadas OCG desligadas:{" "}
          {(data.off_layers || []).map((L) => L.name || String(L.xref)).join(", ")}
        </div>
      )}
      <div style={{ display: "flex", flexWrap: "wrap", gap: 6, marginBottom: 8 }}>
        <button
          type="button"
          style={viewMode === "overlay" ? tabActive : btn}
          onClick={() => setViewMode("overlay")}
        >
          Overlay
        </button>
        <button
          type="button"
          style={viewMode === "reconstruct" ? tabActive : btn}
          onClick={() => setViewMode("reconstruct")}
        >
          Reconstruir
        </button>
        <button type="button" style={btn} disabled={saving || !jobId} onClick={onSaveJson}>
          {saving ? "Salvando…" : "Salvar JSON"}
        </button>
        <button type="button" style={btn} disabled={saving || !jobId} onClick={onSaveOverlay}>
          {saving ? "Salvando…" : "Salvar overlay"}
        </button>
        <button type="button" style={btn} disabled={saving || !jobId} onClick={onSaveReconstruct}>
          {saving ? "Salvando…" : "Salvar reconstrução"}
        </button>
      </div>
      {loadErr && <MessageBox type="err" text={loadErr} />}
      <div
        style={{
          display: "grid",
          gridTemplateColumns: "minmax(280px, 1.1fr) minmax(260px, 1fr)",
          gap: 10,
          alignItems: "start",
        }}
      >
        <div style={{ border: "1px solid #e5e7eb", borderRadius: 6, overflow: "auto", maxHeight: 420 }}>
          <table style={tableStyle}>
            <thead>
              <tr>
                <th>
                  <label style={{ display: "inline-flex", alignItems: "center", gap: 4 }}>
                    <input
                      ref={masterCheckboxRef}
                      type="checkbox"
                      checked={allVisible}
                      disabled={!items.length}
                      aria-label="Marcar ou desmarcar todos"
                      onChange={(e) => setAllVisible(e.target.checked)}
                    />
                    Ver
                  </label>
                </th>
                <th>#</th>
                <th>Tipo</th>
                <th>Mecanismo</th>
                <th>Amostra</th>
              </tr>
            </thead>
            <tbody>
              {items.map((item) => {
                const rgb = item.color || [120, 120, 120];
                const active = activeOrd === item.ord;
                const shown = visibleOrds.has(item.ord);
                return (
                  <tr
                    key={item.ord}
                    style={{
                      cursor: "pointer",
                      background: active ? "#f3f4f6" : undefined,
                      opacity: shown ? 1 : 0.55,
                    }}
                    onClick={() => setActiveOrd(item.ord)}
                    title={item.hint || item.mechanisms?.join(", ") || undefined}
                  >
                    <td onClick={(e) => e.stopPropagation()}>
                      <input
                        type="checkbox"
                        checked={shown}
                        aria-label={`Mostrar elemento ${item.ord}`}
                        onChange={(e) => toggleOrd(item.ord, e.target.checked)}
                      />
                    </td>
                    <td>
                      <span
                        style={{
                          display: "inline-block",
                          minWidth: 18,
                          padding: "0 4px",
                          borderRadius: 3,
                          color: "#fff",
                          background: `rgb(${rgb[0]},${rgb[1]},${rgb[2]})`,
                          fontWeight: 600,
                          textAlign: "center",
                        }}
                      >
                        {item.ord}
                      </span>
                    </td>
                    <td>{item.kind || "—"}</td>
                    <td>{item.mechanism_label || "—"}</td>
                    <td style={{ maxWidth: 180, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                      {item.sample || "—"}
                    </td>
                  </tr>
                );
              })}
              {!items.length && (
                <tr>
                  <td colSpan={5} style={{ color: "#9ca3af" }}>
                    Nenhum conteúdo oculto detectado nesta página
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
        <div style={{ border: "1px solid #e5e7eb", borderRadius: 6, padding: 6 }}>
          <div style={{ fontSize: "0.75rem", fontWeight: 600, marginBottom: 4 }}>
            {viewMode === "reconstruct" ? "Reconstrução" : "Overlay numerado"}
            {overlayBusy ? " · atualizando…" : ""}
          </div>
          {overlayUrl ? (
            <ZoomableImageViewer
              src={overlayUrl}
              alt={`Oculto p${pageIndex + 1}`}
              label={`Página ${pageIndex + 1}`}
              height={380}
              showResetButton
            />
          ) : (
            <div style={{ fontSize: "0.75rem", color: "#9ca3af" }}>Carregando…</div>
          )}
          {activeOrd != null && (
            <div style={{ fontSize: "0.75rem", marginTop: 6, color: "#4b5563" }}>
              Elemento {activeOrd} selecionado
              {!visibleOrds.has(activeOrd) ? " (oculto na vista)" : ""}
              {items.find((r) => r.ord === activeOrd)?.bbox_px
                ? ""
                : " (sem posição na página visível — só listado)"}
              {items.find((r) => r.ord === activeOrd)?.hint
                ? ` · ${items.find((r) => r.ord === activeOrd)?.hint}`
                : ""}
            </div>
          )}
        </div>
      </div>
      {data.summary_text && (
        <details style={{ marginTop: 10 }}>
          <summary style={{ cursor: "pointer", fontSize: "0.85rem" }}>Texto estruturado</summary>
          <pre style={{ ...preStyle, marginTop: 6 }}>{data.summary_text}</pre>
        </details>
      )}
    </div>
  );
}

type VisualSide = "before" | "after" | "diff" | "overlay";

function RevisionVisualPanel({
  evidenceId,
  title,
  data,
  pwdParams,
  jobId,
  saving,
  onReplaceData,
  onSaveDiff,
  onSaveTrio,
  onSaveOverlay,
}: {
  evidenceId: string;
  title: string;
  data: RevisionVisual;
  pwdParams: Record<string, string>;
  jobId: string | null;
  saving: boolean;
  onReplaceData: (next: RevisionVisual) => void;
  onSaveDiff: (pageIndex: number) => void;
  onSaveTrio: (pageIndex: number) => void;
  onSaveOverlay: (pageIndex: number) => void;
}) {
  const pages = data.changed_pages || [];
  const objectMode = data.mode === "object";
  const [cursor, setCursor] = useState(0);
  const [urls, setUrls] = useState<Partial<Record<VisualSide, string>>>({});
  const [loadErr, setLoadErr] = useState("");
  const [modeBusy, setModeBusy] = useState(false);
  const [fullscreenSide, setFullscreenSide] = useState<VisualSide | null>(null);
  const urlsRef = useRef<Partial<Record<VisualSide, string>>>({});

  const current = pages[cursor];
  const revA = data.revision_before;
  const revB = data.revision_after;
  const bothSides = current?.status === "changed" || current?.status === "object_changed";
  const canSaveDiff = bothSides && !objectMode;
  const canSaveTrio = bothSides && !objectMode;
  const canSaveOverlay = bothSides && objectMode;
  const highlightSide: VisualSide = objectMode ? "overlay" : "diff";

  useEffect(() => {
    return () => {
      for (const u of Object.values(urlsRef.current)) {
        if (u) URL.revokeObjectURL(u);
      }
    };
  }, []);

  useEffect(() => {
    if (!current) {
      setUrls({});
      return;
    }
    let cancelled = false;
    const page = current;
    const isObject = objectMode;
    async function load() {
      setLoadErr("");
      const next: Partial<Record<VisualSide, string>> = {};
      const highlight: VisualSide = isObject ? "overlay" : "diff";
      const sides: VisualSide[] =
        page.status === "only_before"
          ? ["before"]
          : page.status === "only_after"
            ? ["after"]
            : ["before", "after", highlight];
      try {
        for (const side of sides) {
          const res = await api.get(
            `/pdf-inspector/${evidenceId}/diff/${revA}/${revB}/page/${page.index}`,
            { params: { ...pwdParams, side }, responseType: "blob" },
          );
          if (cancelled) return;
          next[side] = URL.createObjectURL(res.data);
        }
        for (const u of Object.values(urlsRef.current)) {
          if (u) URL.revokeObjectURL(u);
        }
        urlsRef.current = next;
        setUrls(next);
      } catch (e: unknown) {
        if (cancelled) return;
        const detail =
          (e as { response?: { data?: { detail?: string } } })?.response?.data?.detail ||
          "Falha ao renderizar páginas";
        setLoadErr(String(detail));
        setUrls({});
      }
    }
    void load();
    return () => {
      cancelled = true;
    };
  }, [evidenceId, revA, revB, current, pwdParams, objectMode]);

  useEffect(() => {
    if (fullscreenSide == null) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setFullscreenSide(null);
      if (e.key === "ArrowLeft" && cursor > 0) setCursor((c) => c - 1);
      if (e.key === "ArrowRight" && cursor < pages.length - 1) setCursor((c) => c + 1);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [fullscreenSide, cursor, pages.length]);

  useEffect(() => {
    if (fullscreenSide == null || !current) return;
    const hasBoth = current.status === "changed" || current.status === "object_changed";
    const ok =
      !(fullscreenSide === highlightSide && !hasBoth) &&
      !(fullscreenSide === "before" && current.status === "only_after") &&
      !(fullscreenSide === "after" && current.status === "only_before") &&
      !(fullscreenSide === "diff" && objectMode) &&
      !(fullscreenSide === "overlay" && !objectMode);
    if (!ok) {
      setFullscreenSide(
        current.status === "only_after"
          ? "after"
          : current.status === "only_before"
            ? "before"
            : highlightSide,
      );
    }
  }, [current, fullscreenSide, highlightSide, objectMode]);

  // reset cursor when mode/data identity changes
  useEffect(() => {
    setCursor(0);
  }, [data.mode, data.revision_before, data.revision_after]);

  const statusLabel =
    current?.status === "only_before"
      ? "Só na revisão anterior"
      : current?.status === "only_after"
        ? "Só na revisão posterior"
        : current?.status === "object_changed"
          ? "Objeto(s) da página mudaram (Δ pixel baixo)"
          : "Conteúdo alterado";

  const sideLabel = (side: VisualSide) =>
    side === "before"
      ? `R${revA}`
      : side === "after"
        ? `R${revB}`
        : side === "overlay"
          ? "Overlay (tipado + Δ pixel)"
          : "Diferença (pixel)";

  const availableSides = (["before", "after", highlightSide] as const).filter((side) => {
    if (!current) return false;
    if (side === highlightSide && !(current.status === "changed" || current.status === "object_changed"))
      return false;
    if (side === "before" && current.status === "only_after") return false;
    if (side === "after" && current.status === "only_before") return false;
    return true;
  });

  async function switchMode(mode: "pixel" | "object") {
    setModeBusy(true);
    setLoadErr("");
    try {
      const res = await api.get<RevisionVisual>(
        `/pdf-inspector/${evidenceId}/diff/${revA}/${revB}/visual`,
        { params: { ...pwdParams, mode } },
      );
      const next: RevisionVisual = {
        ...res.data,
        revision_before: res.data.revision_before ?? revA,
        revision_after: res.data.revision_after ?? revB,
      };
      setCursor(0);
      setFullscreenSide(null);
      onReplaceData(next);
    } catch (e: unknown) {
      const detail =
        (e as { response?: { data?: { detail?: string } } })?.response?.data?.detail ||
        "Falha na comparação";
      setLoadErr(String(detail));
    } finally {
      setModeBusy(false);
    }
  }

  return (
    <div>
      <h3 style={{ margin: "0 0 6px", fontSize: "0.95rem" }}>{title}</h3>
      <div style={{ fontSize: "0.78rem", color: "#6b7280", marginBottom: 8 }}>
        Modo: {data.mode === "object" ? "por objeto" : "pixel"} · {data.pages_before} pág. (R{revA}) →{" "}
        {data.pages_after} pág. (R{revB}) · {data.changed_count} página(s)
        {data.changed_object_count != null ? ` · ${data.changed_object_count} objeto(s) no diff` : ""}
      </div>
      <div style={{ display: "flex", flexWrap: "wrap", gap: 6, marginBottom: 8 }}>
        <button
          type="button"
          style={data.mode !== "object" ? tabActive : btn}
          disabled={modeBusy || saving}
          onClick={() => void switchMode("pixel")}
        >
          Comparar por pixel
        </button>
        <button
          type="button"
          style={data.mode === "object" ? tabActive : btn}
          disabled={modeBusy || saving}
          onClick={() => void switchMode("object")}
        >
          {modeBusy && data.mode !== "object" ? "Mapeando…" : "Comparar por objeto"}
        </button>
      </div>
      {data.method && <div style={{ ...alertStyle, marginBottom: 8 }}>{data.method}</div>}
      {data.mode === "object" && (
        <div
          style={{
            fontSize: "0.75rem",
            color: "#4b5563",
            marginBottom: 8,
            display: "flex",
            flexWrap: "wrap",
            gap: 12,
            alignItems: "center",
          }}
        >
          <span>
            <span
              style={{
                display: "inline-block",
                width: 10,
                height: 10,
                background: "#dc2828",
                marginRight: 4,
                verticalAlign: "middle",
              }}
            />
            {data.overlay_legend?.typed || "BBox tipado (annot / imagem / form)"}
          </span>
          <span>
            <span
              style={{
                display: "inline-block",
                width: 10,
                height: 10,
                background: "#e69614",
                marginRight: 4,
                verticalAlign: "middle",
              }}
            />
            {data.overlay_legend?.pixel_visual ||
              "Região visual do Δ pixel (Contents/Page — não é operador)"}
          </span>
        </div>
      )}
      {data.mode === "object" && (data.unmapped_objects?.length ?? 0) > 0 && (
        <div style={{ ...alertStyle, marginBottom: 8 }}>
          {data.unmapped_objects!.length} objeto(s) alterado(s) sem vínculo a página (ex.: /Info, metadados):{" "}
          {data.unmapped_objects!.slice(0, 12).join(", ")}
          {data.unmapped_objects!.length > 12 ? "…" : ""}
        </div>
      )}
      {!pages.length ? (
        <pre style={preStyle}>
          Nenhuma página com diferença visual acima do limiar. Alterações podem ser só de metadados/XREF —
          veja o diff de objetos abaixo.
        </pre>
      ) : (
        <>
          <div style={{ display: "flex", flexWrap: "wrap", gap: 6, alignItems: "center", marginBottom: 8 }}>
            <button type="button" style={btn} disabled={cursor <= 0} onClick={() => setCursor((c) => c - 1)}>
              Anterior
            </button>
            <span style={{ fontSize: "0.8rem" }}>
              Página {current.page} ({cursor + 1}/{pages.length}) · {statusLabel}
              {current.diff_ratio != null ? ` · Δ ${(current.diff_ratio * 100).toFixed(2)}%` : ""}
              {current.bbox_count != null ? ` · ${current.bbox_count} bbox` : ""}
              {current.typed_bbox_count != null || current.pixel_bbox_count != null
                ? ` (tipado ${current.typed_bbox_count ?? 0} · Δ ${current.pixel_bbox_count ?? 0})`
                : ""}
              {current.changed_objects?.length
                ? ` · objs ${current.changed_objects.slice(0, 6).join(", ")}${current.changed_objects.length > 6 ? "…" : ""}`
                : ""}
            </span>
            <button
              type="button"
              style={btn}
              disabled={cursor >= pages.length - 1}
              onClick={() => setCursor((c) => c + 1)}
            >
              Próxima
            </button>
            {!objectMode && (
              <>
                <button
                  type="button"
                  style={btn}
                  disabled={saving || !jobId || !canSaveDiff}
                  title={!jobId ? "Abra o inspetor (job) antes" : undefined}
                  onClick={() => onSaveDiff(current.index)}
                >
                  {saving ? "Salvando…" : "Salvar diferença"}
                </button>
                <button
                  type="button"
                  style={btn}
                  disabled={saving || !jobId || !canSaveTrio}
                  title={!jobId ? "Abra o inspetor (job) antes" : undefined}
                  onClick={() => onSaveTrio(current.index)}
                >
                  {saving ? "Salvando…" : "Salvar trio (Rₐ|Rᵦ|diff)"}
                </button>
              </>
            )}
            {objectMode && (
              <button
                type="button"
                style={btn}
                disabled={saving || !jobId || !canSaveOverlay}
                title={!jobId ? "Abra o inspetor (job) antes" : undefined}
                onClick={() => onSaveOverlay(current.index)}
              >
                {saving ? "Salvando…" : "Salvar overlay"}
              </button>
            )}
          </div>
          {loadErr && <MessageBox type="err" text={loadErr} />}
          <div
            style={{
              display: "grid",
              gridTemplateColumns: urls[highlightSide] ? "1fr 1fr 1fr" : "1fr 1fr",
              gap: 8,
              alignItems: "start",
            }}
          >
            {availableSides.map((side) => {
              const url = urls[side];
              const label = sideLabel(side);
              return (
                <div key={side} style={{ border: "1px solid #e5e7eb", borderRadius: 6, padding: 6 }}>
                  <div style={{ fontSize: "0.75rem", fontWeight: 600, marginBottom: 4 }}>{label}</div>
                  {url ? (
                    <button
                      type="button"
                      onClick={() => setFullscreenSide(side)}
                      style={{
                        display: "block",
                        width: "100%",
                        padding: 0,
                        border: "none",
                        background: "transparent",
                        cursor: "zoom-in",
                      }}
                      title="Ampliar"
                    >
                      <img src={url} alt={label} style={{ width: "100%", height: "auto", display: "block" }} />
                    </button>
                  ) : (
                    <div style={{ fontSize: "0.75rem", color: "#9ca3af" }}>Carregando…</div>
                  )}
                </div>
              );
            })}
          </div>
        </>
      )}
      {data.object_diff != null && (
        <div style={{ marginTop: 12 }}>
          <div style={{ display: "flex", flexWrap: "wrap", gap: 6, alignItems: "center", marginBottom: 6 }}>
            <button
              type="button"
              style={btnPrimary}
              disabled={modeBusy || saving || data.mode === "object"}
              onClick={() => void switchMode("object")}
            >
              {modeBusy ? "Mapeando objetos→páginas…" : "Inferir páginas a partir dos objetos"}
            </button>
            <span style={{ fontSize: "0.75rem", color: "#6b7280" }}>
              Usa o diff lógico (N G) e monta before/after/overlay só nas páginas afetadas
            </span>
          </div>
          <details>
            <summary style={{ cursor: "pointer", fontSize: "0.85rem" }}>Diff de objetos (técnico)</summary>
            <div style={{ marginTop: 6 }}>
              {typeof data.object_diff === "object" ? (
                Object.entries(data.object_diff as Record<string, unknown>).map(([k, v]) => (
                  <DetailTree key={k} name={k} value={v} />
                ))
              ) : (
                <pre style={preStyle}>{String(data.object_diff)}</pre>
              )}
            </div>
          </details>
        </div>
      )}
      {fullscreenSide != null && current && urls[fullscreenSide] && (
        <div
          role="dialog"
          aria-modal="true"
          style={{
            position: "fixed",
            inset: 0,
            zIndex: 80,
            background: "rgba(0,0,0,0.85)",
            display: "flex",
            flexDirection: "column",
            padding: 12,
          }}
        >
          <div
            style={{
              display: "flex",
              flexWrap: "wrap",
              gap: 8,
              alignItems: "center",
              marginBottom: 8,
              color: "#fff",
            }}
          >
            <strong style={{ fontSize: "0.9rem" }}>
              Página {current.page} · {sideLabel(fullscreenSide)}
            </strong>
            <button type="button" style={btn} disabled={cursor <= 0} onClick={() => setCursor((c) => c - 1)}>
              Página ant.
            </button>
            <button
              type="button"
              style={btn}
              disabled={cursor >= pages.length - 1}
              onClick={() => setCursor((c) => c + 1)}
            >
              Página prox.
            </button>
            {availableSides.map((side) => (
              <button
                key={side}
                type="button"
                style={fullscreenSide === side ? tabActive : btn}
                onClick={() => setFullscreenSide(side)}
              >
                {sideLabel(side)}
              </button>
            ))}
            {!objectMode && (
              <>
                <button
                  type="button"
                  style={btn}
                  disabled={saving || !jobId || !canSaveDiff}
                  onClick={() => onSaveDiff(current.index)}
                >
                  Salvar diferença
                </button>
                <button
                  type="button"
                  style={btn}
                  disabled={saving || !jobId || !canSaveTrio}
                  onClick={() => onSaveTrio(current.index)}
                >
                  Salvar trio
                </button>
              </>
            )}
            {objectMode && (
              <button
                type="button"
                style={btn}
                disabled={saving || !jobId || !canSaveOverlay}
                onClick={() => onSaveOverlay(current.index)}
              >
                Salvar overlay
              </button>
            )}
            <button type="button" style={{ ...btn, marginLeft: "auto" }} onClick={() => setFullscreenSide(null)}>
              Fechar (Esc)
            </button>
          </div>
          <div style={{ flex: 1, minHeight: 0 }}>
            <ZoomableImageViewer
              src={urls[fullscreenSide]!}
              alt={sideLabel(fullscreenSide)}
              label={sideLabel(fullscreenSide)}
              height="calc(100vh - 88px)"
              showResetButton
            />
          </div>
        </div>
      )}
    </div>
  );
}

function RefLine({
  title,
  rows,
  onOpen,
}: {
  title: string;
  rows: Array<{ num: number; gen: number; kind?: string }>;
  onOpen: (n: number, g: number) => void;
}) {
  return (
    <div style={{ display: "flex", flexWrap: "wrap", gap: 4, alignItems: "center" }}>
      <span>{title}</span>
      {!rows.length && <span>(nenhuma)</span>}
      {rows.map((r, i) => (
        <button key={`${r.num}-${r.gen}-${i}`} type="button" style={btn} title={r.kind} onClick={() => onOpen(r.num, r.gen)}>
          {r.num} {r.gen}
        </button>
      ))}
    </div>
  );
}

function EntryActions({
  data,
  saving,
  onHex,
  onSaveStored,
  onSaveStream,
}: {
  data: Record<string, unknown>;
  saving: boolean;
  onHex: (offset: number) => void;
  onSaveStored: (num: number, gen: number, section: number) => void;
  onSaveStream: (num: number, gen: number, section: number) => void;
}) {
  const notes = (data.notes as string[]) || [];
  const offset = data.offset as number | undefined;
  const physical = !!data.physical;
  const num = data.num as number | undefined;
  const gen = (data.gen as number) ?? 0;
  const section = data.section as number | undefined;
  const hasStream = !!data.has_stream;
  return (
    <div style={{ marginBottom: 8, display: "flex", flexDirection: "column", gap: 6 }}>
      {notes.map((n, i) => (
        <div key={i} style={alertStyle}>
          {n}
        </div>
      ))}
      {offset != null && (
        <button type="button" style={btn} onClick={() => onHex(offset)}>
          {physical ? "Byte" : "Referência física"} {offset} · 0x{offset.toString(16)}
        </button>
      )}
      {physical && num != null && section != null && (
        <div style={{ display: "flex", flexWrap: "wrap", gap: 6 }}>
          <button
            type="button"
            style={btn}
            disabled={saving}
            onClick={() => onSaveStored(num, gen, section)}
          >
            Salvar objeto físico na custódia
          </button>
          {hasStream && (
            <button
              type="button"
              style={btn}
              disabled={saving}
              onClick={() => onSaveStream(num, gen, section)}
            >
              Salvar stream físico na custódia
            </button>
          )}
        </div>
      )}
    </div>
  );
}

function StoredXrefPanel({
  sections,
  rows,
  ends,
  linearized,
  recovered,
  filter,
  foldAll,
  saving,
  onEntry,
  onHex,
  onSaveRevision,
  onTrailer,
}: {
  sections: StoredSection[];
  rows: StoredRow[];
  ends: Record<string, number>;
  linearized: boolean;
  recovered: boolean;
  filter: string;
  foldAll: boolean;
  saving: boolean;
  onEntry: (row: StoredRow) => void;
  onHex: (offset: number) => void;
  onSaveRevision: (revision: number) => void;
  onTrailer: (section: StoredSection) => void;
}) {
  const revisions = new Set(sections.map((s) => s.revision).filter((r) => r != null));
  const f = filter.trim().toLowerCase();
  if (!sections.length) {
    return <div>Sem XREF física confirmada. Veja Avisos e o HEX integral.</div>;
  }
  return (
    <div style={{ fontSize: "0.75rem" }}>
      <div style={{ color: "#6b7280", marginBottom: 6 }}>
        {sections.length} seções · {revisions.size} revisões na cadeia
        {linearized ? " · /Linearized declarado" : ""}
        {recovered ? " · leitura reparada" : ""}
      </div>
      {sections.map((section) => {
        const entries = rows.slice(section.start, section.start + section.count).filter((row) => {
          const position = row.container == null ? row.offset : `ObjStm ${row.container}:${row.index}`;
          return (
            !f ||
            `${row.number} ${row.generation} ${row.kind} ${row.change} ${position} ${section.role} ${section.offset}`
              .toLowerCase()
              .includes(f)
          );
        });
        const count = f ? `${entries.length}/${section.count}` : section.count;
        return (
          <details key={section.id} open={!foldAll || !!f} style={{ marginBottom: 8 }}>
            <summary style={{ cursor: "pointer", fontWeight: 600 }}>
              XREF {section.id + 1} · {revName(section)} · {section.kind} · {count} entradas
            </summary>
            <div style={{ color: "#6b7280", marginTop: 4 }}>
              {section.role || (section.revision === 1 ? "Base da cadeia" : "Incremental")} · @{section.offset} (0x
              {section.offset.toString(16)})
            </div>
            <div style={{ color: "#6b7280" }}>
              /Prev {section.prev ?? "—"} · /XRefStm {section.supplement ?? "—"}
              {section.complete ? "" : " · incompleta"}
            </div>
            <div style={{ display: "flex", flexWrap: "wrap", gap: 4, margin: "6px 0" }}>
              <button type="button" style={btn} onClick={() => onTrailer(section)}>
                Trailer
              </button>
              <button type="button" style={btn} onClick={() => onHex(section.offset)}>
                HEX
              </button>
              {section.revision != null && ends[String(section.revision)] != null && (
                <button
                  type="button"
                  style={btn}
                  disabled={saving}
                  onClick={() => onSaveRevision(section.revision as number)}
                >
                  Salvar R{section.revision} na custódia
                </button>
              )}
            </div>
            <table style={tableStyle}>
              <thead>
                <tr>
                  <th>ID</th>
                  <th>Byte / ObjStm</th>
                  <th>Estado</th>
                </tr>
              </thead>
              <tbody>
                {entries.map((row) => (
                  <tr
                    key={`${section.id}-${row.slot}`}
                    style={{ cursor: "pointer" }}
                    title={`${row.kind}${row.active ? " · vigente na cadeia" : ""}`}
                    onClick={() => onEntry(row)}
                  >
                    <td>
                      {row.number} {row.generation}
                    </td>
                    <td>{row.container != null ? `${row.container}:${row.index}` : (row.offset ?? "—")}</td>
                    <td>{row.change || row.kind}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </details>
        );
      })}
    </div>
  );
}

function Modal({ title, onClose, children }: { title: string; onClose: () => void; children: ReactNode }) {
  return (
    <div style={modalBackdrop} onClick={onClose}>
      <div style={modalBox} onClick={(e) => e.stopPropagation()}>
        <div style={{ display: "flex", justifyContent: "space-between", marginBottom: 8 }}>
          <strong>{title}</strong>
          <button type="button" style={btn} onClick={onClose}>
            Fechar
          </button>
        </div>
        {children}
      </div>
    </div>
  );
}

/* ---------- styles ---------- */

const inputStyle: CSSProperties = {
  display: "block",
  width: "100%",
  marginTop: 4,
  padding: "0.4rem 0.55rem",
  border: "1px solid #d1d5db",
  borderRadius: 6,
  fontSize: "0.85rem",
};

const btn: CSSProperties = {
  border: "1px solid #d1d5db",
  background: "#fff",
  borderRadius: 6,
  padding: "0.28rem 0.5rem",
  fontSize: "0.75rem",
  cursor: "pointer",
};

const btnPrimary: CSSProperties = { ...btn, background: "#111827", color: "#fff", borderColor: "#111827" };

const tinyBtn: CSSProperties = { ...btn, padding: "0 6px", minWidth: 18, lineHeight: "18px" };

const labelBtn: CSSProperties = {
  border: "none",
  background: "transparent",
  textAlign: "left",
  cursor: "pointer",
  padding: "2px 4px",
  borderRadius: 4,
  fontSize: "0.8rem",
};

const tab: CSSProperties = { ...btn, borderRadius: 4, background: "#f9fafb" };
const tabActive: CSSProperties = { ...tab, background: "#e5e7eb", fontWeight: 600 };

const pane: CSSProperties = {
  border: "1px solid #e5e7eb",
  borderRadius: 8,
  background: "#fff",
  display: "flex",
  flexDirection: "column",
  minHeight: 0,
  overflow: "hidden",
};

const paneTabs: CSSProperties = {
  display: "flex",
  flexWrap: "wrap",
  gap: 4,
  padding: 6,
  borderBottom: "1px solid #e5e7eb",
  background: "#f9fafb",
  alignItems: "center",
};

const paneBody: CSSProperties = { padding: 8, overflow: "auto", flex: 1 };

const preStyle: CSSProperties = {
  margin: 0,
  whiteSpace: "pre-wrap",
  wordBreak: "break-word",
  fontFamily: "ui-monospace, SFMono-Regular, Menlo, monospace",
  fontSize: "0.74rem",
};

const refsBar: CSSProperties = {
  borderTop: "1px solid #e5e7eb",
  padding: 8,
  fontSize: "0.75rem",
  background: "#f9fafb",
  display: "flex",
  flexDirection: "column",
  gap: 4,
  maxHeight: 120,
  overflow: "auto",
};

const tableStyle: CSSProperties = { width: "100%", borderCollapse: "collapse", fontSize: "0.72rem" };

const dropdown: CSSProperties = {
  position: "absolute",
  zIndex: 20,
  background: "#fff",
  border: "1px solid #d1d5db",
  borderRadius: 6,
  padding: 4,
  display: "flex",
  flexDirection: "column",
  minWidth: 200,
};

const menuItem: CSSProperties = { ...btn, border: "none", textAlign: "left", width: "100%" };

const alertStyle: CSSProperties = {
  background: "#fffbeb",
  border: "1px solid #fcd34d",
  borderRadius: 4,
  padding: "4px 6px",
  color: "#92400e",
  fontSize: "0.78rem",
};

const modalBackdrop: CSSProperties = {
  position: "fixed",
  inset: 0,
  background: "rgba(0,0,0,0.35)",
  display: "flex",
  alignItems: "center",
  justifyContent: "center",
  zIndex: 50,
};

const modalBox: CSSProperties = {
  background: "#fff",
  borderRadius: 8,
  padding: 16,
  maxWidth: 640,
  width: "90%",
  maxHeight: "80vh",
  overflow: "auto",
};
