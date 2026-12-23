/**
 * Painel hexadecimal forense — somente leitura.
 * Uma seleção governa árvore, bytes, minimapa e achados.
 */
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useParams, useSearchParams } from "react-router-dom";
import TechniquePageShell from "@/components/TechniquePageShell";
import { useGroupAwareEvidence } from "@/hooks/useGroupAwareEvidence";
import api from "@/services/api";
import { listCaseEvidences } from "@/services/evidence";

interface HexInfo {
  filename: string;
  file_size: number;
  sha256: string;
  format: string;
  index_ready: boolean;
}

interface HexNode {
  id: number;
  parent_id: number | null;
  name: string;
  label: string;
  ranges: number[][];
  display: string;
  status: string;
  spec_ref: string;
  children_count: number;
}

interface CoverageRegion {
  start: number;
  length: number;
  status: string;
}

interface Finding {
  code: string;
  message: string;
  ranges: number[][];
}

interface Annotation {
  thread_id: string;
  title: string;
  note: string;
  nature: string;
  revision: number;
  ranges: number[][];
  deleted?: boolean;
}

interface TemplateRow {
  id: string;
  name: string;
  version: number;
  sha256: string;
  status: string;
  banner: string | null;
}

const STATUS_COLOR: Record<string, string> = {
  field: "#dbeafe",
  opaque: "#e5e7eb",
  padding: "#fef3c7",
  unreferenced: "#fde68a",
  unknown: "#e5e7eb",
  invalid: "#fecaca",
};

const ENCODINGS = ["utf-8", "ascii", "latin-1", "windows-1252", "utf-16le"] as const;
const WIDTHS = [8, 16, 24, 32];

function parseGoto(text: string, size: number, current: number): number | null {
  const raw = text.trim().toLowerCase();
  if (!raw) return null;
  if (raw === "fim") return Math.max(0, size - 1);
  const endMinus = raw.match(/^fim-(\d+)$/);
  if (endMinus) return Math.max(0, size - Number(endMinus[1]));
  if (raw.endsWith("%")) {
    const pct = Number(raw.slice(0, -1));
    if (!Number.isFinite(pct)) return null;
    return Math.min(size - 1, Math.max(0, Math.floor((size * pct) / 100)));
  }
  if (raw.startsWith("+")) return Math.min(size - 1, current + Number(raw.slice(1)));
  if (raw.startsWith("-")) return Math.max(0, current - Number(raw.slice(1)));
  if (raw.startsWith("0x")) return Number.parseInt(raw, 16);
  if (/^[0-9]+$/.test(raw)) return Number(raw);
  if (/^[0-9a-f]+$/.test(raw)) return Number.parseInt(raw, 16);
  return null;
}

function statusAt(regions: CoverageRegion[], offset: number): string {
  let lo = 0;
  let hi = regions.length - 1;
  while (lo <= hi) {
    const mid = (lo + hi) >> 1;
    const region = regions[mid];
    if (offset < region.start) hi = mid - 1;
    else if (offset >= region.start + region.length) lo = mid + 1;
    else return region.status;
  }
  return "unknown";
}

function decodeText(bytes: Uint8Array, encoding: string): string {
  try {
    if (encoding === "latin-1" || encoding === "windows-1252") {
      return Array.from(bytes, (b) => (b >= 32 && b !== 127 ? String.fromCharCode(b) : ".")).join("");
    }
    return new TextDecoder(encoding, { fatal: false }).decode(bytes).replace(/\0/g, ".");
  } catch {
    return Array.from(bytes, (b) => (b >= 32 && b < 127 ? String.fromCharCode(b) : ".")).join("");
  }
}

export default function HexInspectorAnalysis() {
  const { caseId } = useParams<{ caseId: string }>();
  const [params] = useSearchParams();
  const applyEvidence = useCallback(() => undefined, []);
  const { evidenceId } = useGroupAwareEvidence(caseId || "", applyEvidence);
  const selectedId = evidenceId || params.get("evidence");
  const initialOffset = Number(params.get("offset") || 0);
  const searchRef = useRef<HTMLInputElement>(null);
  const gotoRef = useRef<HTMLInputElement>(null);

  const [info, setInfo] = useState<HexInfo | null>(null);
  const [offset, setOffset] = useState(Number.isFinite(initialOffset) ? initialOffset : 0);
  const [selectedByte, setSelectedByte] = useState(Number.isFinite(initialOffset) ? initialOffset : 0);
  const [width, setWidth] = useState(16);
  const visibleRows = 32;
  const [encoding, setEncoding] = useState<(typeof ENCODINGS)[number]>("latin-1");
  const [bytes, setBytes] = useState<Uint8Array>(new Uint8Array());
  const [nodes, setNodes] = useState<HexNode[]>([]);
  const [parentId, setParentId] = useState<number | null>(null);
  const [path, setPath] = useState<HexNode[]>([]);
  const [regions, setRegions] = useState<CoverageRegion[]>([]);
  const [findings, setFindings] = useState<Finding[]>([]);
  const [coverage, setCoverage] = useState("");
  const [partial, setPartial] = useState("");
  const [query, setQuery] = useState("");
  const [searchMode, setSearchMode] = useState("hex");
  const [searchHits, setSearchHits] = useState<number[]>([]);
  const [hitIndex, setHitIndex] = useState(0);
  const [error, setError] = useState("");
  const [values, setValues] = useState<Record<string, unknown> | null>(null);
  const [proof, setProof] = useState("");
  const [stats, setStats] = useState<Record<string, unknown> | null>(null);
  const [patterns, setPatterns] = useState<string>("");
  const [annotations, setAnnotations] = useState<Annotation[]>([]);
  const [templates, setTemplates] = useState<TemplateRow[]>([]);
  const [templateSource, setTemplateSource] = useState("meta:\n  id: demo\n  endian: le\nseq:\n  - id: assinatura\n    size: 4\n");
  const [templateNote, setTemplateNote] = useState("");
  const [bottom, setBottom] = useState<"achados" | "entropia" | "histograma" | "padroes" | "comparacao" | "marcacoes" | "templates" | "log">("achados");
  const [log, setLog] = useState<string[]>([]);
  const [choices, setChoices] = useState<{ id: string; name: string }[]>([]);
  const [picked, setPicked] = useState<string | null>(null);
  const [markTitle, setMarkTitle] = useState("");
  const [compareId, setCompareId] = useState("");
  const [compareText, setCompareText] = useState("");
  const activeId = selectedId || picked;

  const note = useCallback((line: string) => {
    setLog((prev) => [`${new Date().toISOString()} ${line}`, ...prev].slice(0, 40));
  }, []);

  const loadBytes = useCallback(async (id: string, at: number, rowWidth: number, rows: number) => {
    const start = Math.max(0, at);
    const res = await api.get(`/hex-inspector/${id}/bytes`, {
      params: { offset: start, length: rowWidth * rows },
      responseType: "arraybuffer",
    });
    setBytes(new Uint8Array(res.data as ArrayBuffer));
    const valueRes = await api.get(`/hex-inspector/${id}/values`, { params: { offset: start } });
    setValues(valueRes.data);
  }, []);

  const loadNodes = useCallback(async (id: string, parent: number | null) => {
    const nodeRes = await api.get(`/hex-inspector/${id}/nodes`, {
      params: { parent: parent ?? undefined, limit: 500 },
    });
    setNodes(nodeRes.data.nodes || []);
  }, []);

  const loadStructure = useCallback(async (id: string) => {
    await loadNodes(id, null);
    setParentId(null);
    const cov = await api.get(`/hex-inspector/${id}/coverage`);
    const summary = cov.data.summary;
    setRegions(cov.data.regions || []);
    setCoverage(summary?.complete ? "Cobertura 100%" : "Análise incompleta");
    if (summary && summary.complete === false) setPartial("A cobertura não fechou o arquivo inteiro.");
    const found = await api.get(`/hex-inspector/${id}/findings`);
    setFindings(found.data.findings || []);
    const marks = await api.get(`/hex-inspector/${id}/annotations`);
    setAnnotations(marks.data.annotations || []);
  }, [loadNodes]);

  useEffect(() => {
    if (!caseId) return;
    listCaseEvidences(caseId)
      .then((rows) => setChoices(rows.map((row) => ({ id: row.id, name: row.original_filename }))))
      .catch(() => setChoices([]));
    api.get("/hex-inspector/templates")
      .then((res) => setTemplates(res.data.templates || []))
      .catch(() => setTemplates([]));
  }, [caseId]);

  useEffect(() => {
    if (!activeId) return;
    let cancelled = false;
    (async () => {
      setError("");
      try {
        const infoRes = await api.get<HexInfo>(`/hex-inspector/${activeId}/info`);
        if (cancelled) return;
        setInfo(infoRes.data);
        await loadBytes(activeId, offset, width, visibleRows);
        if (!infoRes.data.index_ready) {
          note("índice ausente; montando estrutura");
          await api.post(`/hex-inspector/${activeId}/index`);
        }
        if (!cancelled) await loadStructure(activeId);
      } catch (err: unknown) {
        if (!cancelled) setError(err instanceof Error ? err.message : "Falha ao abrir o painel");
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [activeId, loadBytes, loadStructure, note, offset, visibleRows, width]);

  const rows = useMemo(() => {
    const out: { at: number; slice: Uint8Array }[] = [];
    for (let i = 0; i < bytes.length; i += width) {
      out.push({ at: offset + i, slice: bytes.slice(i, i + width) });
    }
    return out;
  }, [bytes, offset, width]);

  async function jump(at: number) {
    if (!activeId || !info) return;
    const next = Math.max(0, Math.min(at, Math.max(0, info.file_size - 1)));
    setOffset(next);
    setSelectedByte(next);
    await loadBytes(activeId, next, width, visibleRows);
    try {
      const pathRes = await api.get(`/hex-inspector/${activeId}/nodes/at`, { params: { offset: next } });
      setPath(pathRes.data.path || []);
    } catch {
      setPath([]);
    }
    note(`offset ${next}`);
  }

  async function selectNode(node: HexNode) {
    if (!node.ranges.length) return;
    setParentId(node.id);
    if (activeId) await loadNodes(activeId, node.id);
    await jump(node.ranges[0][0]);
  }

  async function runSearch(from = 0) {
    if (!activeId || !query.trim()) return;
    const res = await api.post(`/hex-inspector/${activeId}/search`, {
      mode: searchMode,
      pattern: query.trim(),
      encoding,
      offset: from,
    });
    const hits: number[] = (res.data.hits || []).map((hit: number | { offset: number }) =>
      typeof hit === "number" ? hit : hit.offset,
    );
    setSearchHits(hits);
    setHitIndex(0);
    if (hits.length) await jump(hits[0]);
    note(`busca ${searchMode}: ${hits.length}${res.data.partial ? " parcial" : ""}`);
  }

  async function makeProof() {
    if (!activeId) return;
    try {
      const res = await api.post(`/hex-inspector/${activeId}/materialize`, null, {
        params: { offset, length: 128 },
      });
      setProof(res.data.text || "");
      setError("");
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Falha ao gerar o quadro");
    }
  }

  async function loadStats() {
    if (!activeId) return;
    const res = await api.get(`/hex-inspector/${activeId}/stats`, { params: { offset, length: bytes.length } });
    setStats(res.data);
  }

  async function loadPatterns() {
    if (!activeId) return;
    const res = await api.post(`/hex-inspector/${activeId}/patterns`, { kind: "identical", block: 64 });
    setPatterns(JSON.stringify(res.data, null, 2));
  }

  async function addMark() {
    if (!activeId || !markTitle.trim()) return;
    await api.post(`/hex-inspector/${activeId}/annotations`, {
      ranges: [[selectedByte, 1]],
      title: markTitle.trim(),
      nature: "fact",
    });
    const marks = await api.get(`/hex-inspector/${activeId}/annotations`);
    setAnnotations(marks.data.annotations || []);
    setMarkTitle("");
  }

  async function copyRef() {
    if (!info) return;
    const text = `${info.filename} SHA-256 ${info.sha256} offset ${selectedByte} tamanho 1`;
    await navigator.clipboard.writeText(text);
    note("cópia com referência");
  }

  async function applyTemplate(id: string) {
    if (!activeId) return;
    const res = await api.post(`/hex-inspector/${activeId}/templates/${id}/apply`);
    setTemplateNote(res.data.banner ? `Template ${res.data.banner}` : "Template aprovado");
    note(`template ${id}`);
  }

  useEffect(() => {
    function onKey(event: KeyboardEvent) {
      if (!info) return;
      if (event.ctrlKey && event.key.toLowerCase() === "g") {
        event.preventDefault();
        gotoRef.current?.focus();
      } else if (event.ctrlKey && event.key.toLowerCase() === "f") {
        event.preventDefault();
        searchRef.current?.focus();
      } else if (event.key === "F3") {
        event.preventDefault();
        const next = event.shiftKey ? hitIndex - 1 : hitIndex + 1;
        const clamped = Math.max(0, Math.min(searchHits.length - 1, next));
        setHitIndex(clamped);
        if (searchHits[clamped] != null) void jump(searchHits[clamped]);
      } else if (event.altKey && event.key === "ArrowRight") {
        void jump(offset + width * visibleRows);
      } else if (event.altKey && event.key === "ArrowLeft") {
        void jump(Math.max(0, offset - width * visibleRows));
      } else if (event.key === "b" && !(event.target instanceof HTMLInputElement)) {
        setBottom("marcacoes");
      } else if (event.key === "c" && !(event.target instanceof HTMLInputElement)) {
        void copyRef();
      } else if (event.key === "n" && path.length) {
        const node = path[path.length - 1];
        if (node?.ranges[0]) void jump(node.ranges[0][0] + node.ranges[0][1]);
      } else if (event.key === "u") {
        const next = regions.find((region) => region.status === "unknown" && region.start > selectedByte);
        if (next) void jump(next.start);
      }
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  });

  if (!caseId) return null;

  const minimap = regions.slice(0, 400);

  return (
    <TechniquePageShell
      caseId={caseId}
      techniqueId="hex_inspector"
      mediaType="audio"
      evidenceId={activeId}
      showEvidencePicker={false}
      running={false}
      error={error || null}
      progress={0}
      progressLabel=""
      saveMessage={null}
      runtimeOk
      runtimeReason=""
      onSelectEvidence={() => undefined}
      resultPanel={
        <div>
          <label>
            Evidência{" "}
            <select value={activeId || ""} onChange={(e) => setPicked(e.target.value || null)}>
              <option value="">Selecione</option>
              {choices.map((item) => (
                <option key={item.id} value={item.id}>{item.name}</option>
              ))}
            </select>
          </label>
          <p style={{ fontSize: 13 }}>
            {info ? `${info.filename} · ${info.file_size} bytes · SHA-256 ${info.sha256}` : "Selecione uma evidência"}
            {" · "}
            <strong>Somente leitura</strong>
            {" · "}
            {coverage || "Estrutura em preparação"}
            {partial ? ` · ${partial}` : ""}
          </p>
          <div style={{ display: "flex", gap: 8, flexWrap: "wrap", marginBottom: 8 }}>
            <input ref={gotoRef} placeholder="Ir para: 0x10, +16, 50%, fim-1" onKeyDown={(e) => {
              if (e.key === "Enter" && info) {
                const at = parseGoto(e.currentTarget.value, info.file_size, selectedByte);
                if (at != null && at >= 0 && at < info.file_size) void jump(at);
              }
            }} />
            <select value={width} onChange={(e) => setWidth(Number(e.target.value))}>
              {WIDTHS.map((item) => <option key={item} value={item}>{item}</option>)}
            </select>
            <select value={encoding} onChange={(e) => setEncoding(e.target.value as (typeof ENCODINGS)[number])}>
              {ENCODINGS.map((item) => <option key={item} value={item}>{item}</option>)}
            </select>
            <select value={searchMode} onChange={(e) => setSearchMode(e.target.value)}>
              <option value="hex">bytes</option>
              <option value="text">texto</option>
              <option value="number">número</option>
              <option value="regex">regex</option>
              <option value="structural">estrutural</option>
            </select>
            <input ref={searchRef} value={query} onChange={(e) => setQuery(e.target.value)} placeholder="FF D8 FF ??" />
            <button type="button" onClick={() => void runSearch()}>Buscar</button>
            <button type="button" onClick={() => void makeProof()}>Quadro</button>
            <button type="button" onClick={() => void copyRef()}>Copiar referência</button>
          </div>
          <div style={{ display: "flex", height: 18, marginBottom: 8, border: "1px solid #e5e7eb" }}>
            {minimap.map((region, idx) => (
              <button
                key={idx}
                type="button"
                title={`${region.status} @ ${region.start}`}
                onClick={() => void jump(region.start)}
                style={{
                  flex: Math.max(region.length, 1),
                  border: "none",
                  background: STATUS_COLOR[region.status] || "#fff",
                  backgroundImage: region.status === "unknown" ? "repeating-linear-gradient(45deg,#d1d5db,#d1d5db 2px,#f3f4f6 2px,#f3f4f6 4px)" : undefined,
                }}
              />
            ))}
          </div>
          <div style={{ display: "grid", gridTemplateColumns: "280px 1fr 280px", gap: 12, minHeight: 420 }}>
            <section style={{ border: "1px solid #e5e7eb", borderRadius: 8, padding: 8, overflow: "auto" }}>
              <h3 style={{ marginTop: 0 }}>Estrutura</h3>
              {parentId != null && (
                <button type="button" onClick={() => { setParentId(null); if (activeId) void loadNodes(activeId, null); }}>
                  Nível acima
                </button>
              )}
              {nodes.map((node) => (
                <button
                  key={node.id}
                  type="button"
                  onClick={() => void selectNode(node)}
                  style={{ display: "block", width: "100%", textAlign: "left", marginBottom: 4 }}
                >
                  {node.label} · {node.status}
                  {node.children_count ? ` (${node.children_count})` : ""}
                </button>
              ))}
            </section>
            <section
              style={{ border: "1px solid #e5e7eb", borderRadius: 8, padding: 8, fontFamily: "monospace", overflow: "auto" }}
              onWheel={(event) => {
                if (!info) return;
                const delta = event.deltaY > 0 ? width : -width;
                void jump(Math.max(0, offset + delta));
              }}
            >
              {rows.map((row) => (
                <div key={row.at}>
                  <span style={{ color: "#6b7280" }}>{row.at.toString(16).padStart(8, "0")}</span>
                  {"  "}
                  {Array.from(row.slice).map((byte, idx) => {
                    const at = row.at + idx;
                    const status = statusAt(regions, at);
                    return (
                      <button
                        key={idx}
                        type="button"
                        title={`${status} · ${at}`}
                        onClick={() => void jump(at)}
                        style={{
                          border: at === selectedByte ? "1px solid #111827" : "none",
                          background: STATUS_COLOR[status] || "transparent",
                          fontFamily: "monospace",
                          cursor: "pointer",
                        }}
                      >
                        {byte.toString(16).padStart(2, "0")}
                      </button>
                    );
                  })}
                  <span style={{ marginLeft: 8 }}>{decodeText(row.slice, encoding)}</span>
                </div>
              ))}
              {searchHits.length > 0 && <p style={{ fontFamily: "sans-serif" }}>{searchHits.length} ocorrência(s)</p>}
            </section>
            <section style={{ border: "1px solid #e5e7eb", borderRadius: 8, padding: 8 }}>
              <h3 style={{ marginTop: 0 }}>Inspetor</h3>
              <p>{[...path].reverse().map((node) => node.label).join(" › ") || "Nenhum campo neste byte"}</p>
              <p>Situação: {statusAt(regions, selectedByte)}</p>
              {values && <pre style={{ whiteSpace: "pre-wrap", fontSize: 12 }}>{JSON.stringify(values, null, 2)}</pre>}
              {proof && <pre style={{ whiteSpace: "pre-wrap", fontSize: 11 }}>{proof}</pre>}
            </section>
          </div>
          <div style={{ marginTop: 12 }}>
            {(["achados", "entropia", "histograma", "padroes", "comparacao", "marcacoes", "templates", "log"] as const).map((tab) => (
              <button key={tab} type="button" onClick={() => { setBottom(tab); if (tab === "entropia" || tab === "histograma") void loadStats(); if (tab === "padroes") void loadPatterns(); }} style={{ marginRight: 6 }}>
                {tab}
              </button>
            ))}
            <div style={{ border: "1px solid #e5e7eb", borderRadius: 8, padding: 8, marginTop: 8, minHeight: 120 }}>
              {bottom === "achados" && (
                <ul>
                  {findings.slice(0, 40).map((item, idx) => (
                    <li key={idx}>
                      <button type="button" onClick={() => item.ranges[0] && void jump(item.ranges[0][0])}>
                        {item.code}: {item.message}
                      </button>
                    </li>
                  ))}
                </ul>
              )}
              {bottom === "entropia" && <pre style={{ fontSize: 12 }}>{JSON.stringify(stats?.entropy ?? stats, null, 2)}</pre>}
              {bottom === "histograma" && <pre style={{ fontSize: 12 }}>{JSON.stringify(stats?.histogram ?? {}, null, 2)}</pre>}
              {bottom === "padroes" && <pre style={{ fontSize: 12 }}>{patterns || "Carregando padrões"}</pre>}
              {bottom === "comparacao" && (
                <div>
                  <p>A comparação exige aparelho, aplicativo, versão e configuração da origem. Sem isso, o resultado fica incompleto.</p>
                  <input value={compareId} onChange={(e) => setCompareId(e.target.value)} placeholder="UUID da referência" />
                  <button type="button" onClick={() => {
                    if (!activeId || !compareId) return;
                    void api.post(`/hex-inspector/${activeId}/compare`, { reference_ids: [compareId], mode: "aligned" })
                      .then((res) => setCompareText(JSON.stringify(res.data, null, 2)));
                  }}>Comparar</button>
                  <pre style={{ fontSize: 12 }}>{compareText}</pre>
                </div>
              )}
              {bottom === "marcacoes" && (
                <div>
                  <input value={markTitle} onChange={(e) => setMarkTitle(e.target.value)} placeholder="Título da marcação" />
                  <button type="button" onClick={() => void addMark()}>Marcar byte</button>
                  <ul>
                    {annotations.filter((item) => !item.deleted).map((item) => (
                      <li key={item.thread_id}>{item.title} · {item.nature} · rev {item.revision}</li>
                    ))}
                  </ul>
                </div>
              )}
              {bottom === "templates" && (
                <div>
                  <textarea value={templateSource} onChange={(e) => setTemplateSource(e.target.value)} rows={6} style={{ width: "100%" }} />
                  <button type="button" onClick={() => {
                    void api.post("/hex-inspector/templates", { name: "rascunho", source: templateSource, license: "CC0-1.0" })
                      .then(() => api.get("/hex-inspector/templates"))
                      .then((res) => setTemplates(res.data.templates || []));
                  }}>Gravar rascunho</button>
                  <p>{templateNote}</p>
                  <ul>
                    {templates.map((item) => (
                      <li key={item.id}>
                        {item.name} v{item.version} · {item.status} {item.banner || ""}
                        <button type="button" onClick={() => void applyTemplate(item.id)}>Usar</button>
                        {item.status === "draft" && (
                          <button type="button" onClick={() => void api.post(`/hex-inspector/templates/${item.id}/submit`).then(() => api.get("/hex-inspector/templates")).then((res) => setTemplates(res.data.templates || []))}>Enviar</button>
                        )}
                        {item.status === "submitted" && (
                          <>
                            <button type="button" onClick={() => void api.post(`/hex-inspector/templates/${item.id}/approve`).then(() => api.get("/hex-inspector/templates")).then((res) => setTemplates(res.data.templates || []))}>Aprovar</button>
                            <button type="button" onClick={() => void api.post(`/hex-inspector/templates/${item.id}/return`, { reason: "devolvido pelo administrador" }).then(() => api.get("/hex-inspector/templates")).then((res) => setTemplates(res.data.templates || []))}>Devolver</button>
                          </>
                        )}
                      </li>
                    ))}
                  </ul>
                </div>
              )}
              {bottom === "log" && <pre style={{ fontSize: 12 }}>{log.join("\n")}</pre>}
            </div>
          </div>
        </div>
      }
    />
  );
}
