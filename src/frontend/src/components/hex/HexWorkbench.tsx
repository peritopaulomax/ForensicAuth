import { Link, useParams } from "react-router-dom";
import { useCallback, useEffect, useMemo, useRef, useState, useSyncExternalStore } from "react";
import "./hex.css";
import FieldInspector from "./FieldInspector";
import HexDock, { type DockHit, type DockTab } from "./HexDock";
import HexGrid, { type ColorMode } from "./HexGrid";
import HexHeader, { examinedText, type HexBack, type HexFilesState } from "./HexHeader";
import HexMinimap, { type MapBlock } from "./HexMinimap";
import HexToolbar, { type SearchMode } from "./HexToolbar";
import SaveMenu, { type SaveItem } from "./SaveMenu";
import StructureTree from "./StructureTree";
import { CompareTab, EntropyTab, HistogramTab, MarksTab, ProofTab, RepeatsTab, TimelineTab } from "./dock/AnalysisTabs";
import TemplateTab from "./dock/TemplateTab";
import { useHexTemplates, STATUS_TEXT } from "./useHexTemplates";
import { useAuthStore } from "@/store/authStore";
import {
  HexError,
  buildIndex,
  createAnnotation,
  deleteAnnotation,
  exportToDerivatives,
  fileStats,
  getCoverage,
  getFindings,
  getInfo,
  getNodesAt,
  getTimeAt,
  listAnnotations,
  search,
  structuralRepeats,
  toHexError,
  type Annotation,
  type CoverageRegion,
  type ExportRequest,
  type FileProfile,
  type Finding,
  type HexInfo,
  type HexNode,
  type JobHandle,
  type Nature,
  type OverlayField,
  type PathItem,
  type RepeatResult,
  type SearchBody,
  type SearchHit,
  type Status,
} from "./hexApi";
import { ByteCache, OverlayCache } from "./hexData";
import { N, T, clamp, hx, isTyping, offsetDigits, selectionOf } from "./hexFormat";
import { TreeModel } from "./treeModel";

interface Props {
  evidenceId: string;
  files: HexFilesState;
  back: HexBack;
  onEvidence: (id: string) => void;
  /** Trecho pedido na URL; sem ele a seleção inicial fica no byte 0. */
  initial?: { offset: number; length: number } | null;
}

/** Formatos com cor por tipo de valor e botões de abrir e fechar tudo. */
const DOCUMENT_FORMATS = new Set([
  "xml", "json", "pdf", "wav", "avi", "riff", "gif", "tiff", "jp2", "flac", "aac", "amr", "mpegts", "matroska", "asf", "zip", "png", "bmp",
]);
/** Destes, quantas linhas abrir de início. No RIFF, só o bloco principal; no PDF, a sequência de objetos. */
const OPEN_ROWS: Record<string, number> = { xml: 300, json: 300, wav: 4, avi: 4, riff: 4, matroska: 12 };
const EXPAND_ROWS = 3000;

type Phase = "loading" | "preparing" | "ready" | "failed";

const FORMAT_NAMES: Record<string, string> = { ogg_opus: "Ogg/Opus", mp3: "MP3", isobmff: "MP4", jpeg: "JPEG", xml: "XML", json: "JSON", pdf: "PDF", wav: "WAV", avi: "AVI", png: "PNG", bmp: "BMP" };

interface Hit {
  offset: number;
  length: number;
  path: PathItem[] | null;
  nodeId: number | null;
}

type Subscribable = { subscribe: (fn: () => void) => () => void } | null;

function useCacheVersion(a: Subscribable, b: Subscribable) {
  const ref = useRef(0);
  const subscribe = useCallback(
    (fn: () => void) => {
      const bump = () => {
        ref.current++;
        fn();
      };
      const offs = [a?.subscribe(bump), b?.subscribe(bump)];
      return () => offs.forEach((off) => off?.());
    },
    [a, b],
  );
  return useSyncExternalStore(subscribe, () => ref.current);
}

function pathOf(model: TreeModel, node: HexNode): PathItem[] {
  const out: PathItem[] = [];
  let current: HexNode | undefined = node;
  while (current) {
    out.unshift({ id: current.id, name: current.label });
    current = current.parent_id != null ? model.nodes.get(current.parent_id) : undefined;
  }
  return out;
}

function hexPattern(text: string): string {
  const s = text.replace(/\s+/g, "");
  if (!/^([0-9a-f?]{2})+$/i.test(s)) throw new Error("Use pares hexadecimais, como 4F 67 ??");
  return (s.match(/../g) || []).join(" ");
}

export default function HexWorkbench({ evidenceId, files, back, onEvidence, initial }: Props) {
  const { caseId } = useParams<{ caseId: string }>();
  const evidences = useMemo(() => files.files.map((f) => ({ id: f.id, name: f.label ? `${f.label} · ${f.name}` : f.name })), [files.files]);
  const [reload, setReload] = useState(0);
  const [phase, setPhase] = useState<Phase>("loading");
  const [info, setInfo] = useState<HexInfo | null>(null);
  const [failure, setFailure] = useState<HexError | null>(null);
  const [indexJob, setIndexJob] = useState<{ progress: number; message: string; elapsed: number } | null>(null);
  const indexHandle = useRef<JobHandle<unknown> | null>(null);
  const [regions, setRegions] = useState<CoverageRegion[]>([]);
  const [findings, setFindings] = useState<Finding[] | null>(null);
  const [profile, setProfile] = useState<FileProfile | null>(null);
  const [marks, setMarks] = useState<Annotation[]>([]);
  const [hv, setHv] = useState(-1);
  const [repeatState, setRepeatState] = useState<{ result: RepeatResult | null; error: string; progress: number | null } | null>(null);
  const repeatHandle = useRef<JobHandle<unknown> | null>(null);
  const [toast, setToast] = useState("");
  const toastTimer = useRef<number>();

  const [cols, setCols] = useState(16);
  const [colorMode, setColorMode] = useState<ColorMode>("fld");
  const [topRow, setTopRow] = useState(0);
  const [rowsVisible, setRowsVisible] = useState(20);
  const [sel, setSel] = useState<[number, number]>([0, 0]);
  const [cur, setCur] = useState(0);
  const anchorRef = useRef(0);
  const anchorOf = useCallback(() => anchorRef.current, []);
  const headRef = useRef(0);
  const [node, setNode] = useState<HexNode | null>(null);
  const [path, setPath] = useState<PathItem[]>([]);
  const [nodeLoading, setNodeLoading] = useState(false);
  const nodeAbort = useRef<AbortController | null>(null);
  const [history, setHistory] = useState<{ list: [number, number, number | null][]; at: number }>({ list: [], at: -1 });

  const [tab, setTab] = useState<DockTab>("ach");
  const [searchMode, setSearchMode] = useState<SearchMode>("hex");
  const [query, setQuery] = useState("");
  const [hits, setHits] = useState<Hit[]>([]);
  const [hitIndex, setHitIndex] = useState(-1);
  const [searching, setSearching] = useState<{ progress: number } | null>(null);
  const [hitNote, setHitNote] = useState("");
  const searchHandle = useRef<JobHandle<unknown> | null>(null);
  const size = info?.file_size ?? 0;
  const ready = phase === "ready";
  const isDocument = DOCUMENT_FORMATS.has(info?.format ?? "");
  const openRows = OPEN_ROWS[info?.format ?? ""] ?? 0;
  const [layout, setLayout] = useState({ wl: 380, wr: 300, hd: 238 });

  // Árvore mais larga, para o nome e o valor caberem.
  useEffect(() => {
    if (isDocument) setLayout((l) => (l.wl === 380 ? { ...l, wl: 420 } : l));
  }, [isDocument]);

  const goRef = useRef<HTMLInputElement>(null);
  const searchRef = useRef<HTMLInputElement>(null);
  const rootRef = useRef<HTMLDivElement>(null);

  const bytes = useMemo(() => (info ? new ByteCache(evidenceId, info.file_size) : null), [evidenceId, info?.file_size]);
  const overlay = useMemo(() => (info && ready ? new OverlayCache(evidenceId, info.file_size) : null), [evidenceId, info?.file_size, ready]);
  const tree = useMemo(() => (ready ? new TreeModel(evidenceId) : null), [evidenceId, ready]);
  const version = useCacheVersion(bytes, overlay);

  const say = useCallback((text: string) => {
    setToast(text);
    window.clearTimeout(toastTimer.current);
    toastTimer.current = window.setTimeout(() => setToast(""), 2200);
  }, []);

  const me = useAuthStore((st) => st.user);
  const revealRef = useRef<((node: HexNode) => void) | null>(null);
  const onTemplateReveal = useCallback((node: HexNode) => revealRef.current?.(node), []);
  const templates = useHexTemplates({
    evidenceId,
    userId: me?.id ?? null,
    isAdmin: me?.role === "admin",
    tree,
    bytes,
    say,
    onReveal: onTemplateReveal,
  });
  const templateAt = templates.applied.length ? templates.fieldAt : undefined;

  // Abertura: info uma vez, estrutura por job quando ainda não existe.
  useEffect(() => {
    let live = true;
    setPhase("loading");
    setFailure(null);
    setInfo(null);
    setRegions([]);
    setFindings(null);
    setProfile(null);
    setMarks([]);
    setHv(-1);
    setRepeatState(null);
    repeatHandle.current?.cancel();
    repeatHandle.current = null;
    setNode(null);
    setPath([]);
    setHits([]);
    setHitIndex(-1);
    setTopRow(0);
    setSel([0, 0]);
    setCur(0);
    setHistory({ list: [], at: -1 });
    (async () => {
      try {
        let current = await getInfo(evidenceId);
        if (!live) return;
        setInfo(current);
        if (!current.index_ready) {
          setPhase("preparing");
          const handle = buildIndex(evidenceId, (job) =>
            live && setIndexJob({ progress: job.progress, message: job.message, elapsed: job.elapsed_s }),
          );
          indexHandle.current = handle;
          await handle.promise;
          indexHandle.current = null;
          if (!live) return;
          current = await getInfo(evidenceId);
          if (!live) return;
          setInfo(current);
          if (!current.index_ready) throw new HexError("A estrutura terminou mas não ficou disponível.", "other", 500);
        }
        setIndexJob(null);
        setPhase("ready");
      } catch (err) {
        if (!live) return;
        setFailure(toHexError(err));
        setPhase("failed");
      }
    })();
    return () => {
      live = false;
      indexHandle.current?.detach();
      searchHandle.current?.cancel();
      repeatHandle.current?.cancel();
    };
  }, [evidenceId, reload]);

  // Dados do arquivo inteiro: carregados uma vez, nunca no clique.
  useEffect(() => {
    if (!ready || !tree) return;
    let live = true;
    getCoverage(evidenceId)
      .then((res) => live && setRegions(res.regions))
      .catch(() => undefined);
    getFindings(evidenceId)
      .then((list) => live && setFindings(list))
      .catch((err) => live && setFailure(toHexError(err)));
    const stats = fileStats(evidenceId);
    stats.promise.then((res) => live && setProfile(res)).catch(() => undefined);
    listAnnotations(evidenceId)
      .then((list) => live && setMarks(list.filter((m) => !m.deleted)))
      .catch(() => undefined);
    tree
      .loadPage(null, 0)
      .then(async () => {
        const root = tree.roots()[0];
        if (!root) return;
        if (openRows) await tree.expand(root.id, openRows);
        else await tree.toggle(root.id, true);
      })
      .catch((err) => live && setFailure(toHexError(err)));
    return () => {
      live = false;
      stats.cancel();
    };
  }, [ready, tree, evidenceId, openRows]);

  const expandAll = useCallback(async () => {
    const root = tree?.roots()[0];
    if (!tree || !root) return;
    try {
      const count = await tree.expand(root.id, EXPAND_ROWS);
      if (count >= EXPAND_ROWS) say(`Arquivo grande: abertos os primeiros ${N(count)} itens`);
    } catch (err) {
      say(toHexError(err).message);
    }
  }, [tree, say]);

  const scrollTo = useCallback(
    (offset: number, force = false) => {
      const row = Math.floor(offset / cols);
      setTopRow((top) => {
        if (!force && row >= top + 1 && row <= top + rowsVisible - 2) return top;
        const totalRows = Math.ceil(size / cols);
        return clamp(row - Math.floor(rowsVisible / 3), 0, Math.max(0, totalRows - rowsVisible));
      });
    },
    [cols, rowsVisible, size],
  );

  const applyNode = useCallback(
    (found: HexNode | null, foundPath: PathItem[], reveal: boolean) => {
      setNode(found);
      setPath(foundPath);
      if (reveal && tree && foundPath.length) void tree.reveal(foundPath).catch(() => undefined);
    },
    [tree],
  );

  /** Campo da posição: sem pedido se já está em memória; senão um pedido a nodes/at. */
  const resolveAt = useCallback(
    async (offset: number, reveal = true) => {
      if (!tree) return;
      const own = templates.leafAt(offset);
      if (own) {
        applyNode(own, pathOf(tree, own), reveal);
        return;
      }
      const field = overlay?.fieldAt(offset) ?? null;
      const known = field ? tree.nodes.get(field.id) : undefined;
      if (known && field) {
        applyNode(known, field.path, reveal);
        return;
      }
      nodeAbort.current?.abort();
      const ctrl = new AbortController();
      nodeAbort.current = ctrl;
      setNodeLoading(true);
      try {
        const res = await getNodesAt(evidenceId, offset, ctrl.signal);
        res.nodes.forEach((n) => tree.remember(n));
        applyNode(res.nodes[0] ?? null, res.path, reveal);
      } catch (err) {
        const e = toHexError(err);
        if (!ctrl.signal.aborted && e.kind === "changed") setFailure(e);
      } finally {
        if (nodeAbort.current === ctrl) setNodeLoading(false);
      }
    },
    [tree, overlay, evidenceId, applyNode, templates.leafAt],
  );

  const select = useCallback(
    (
      a: number,
      b: number,
      opts: { extend?: boolean; live?: boolean; scroll?: boolean; node?: HexNode; push?: boolean; cur?: number } = {},
    ) => {
      if (size <= 0) return;
      a = clamp(a, 0, size - 1);
      b = clamp(b, 0, size - 1);
      if (!opts.extend) anchorRef.current = a;
      headRef.current = b;
      const range: [number, number] = [Math.min(a, b), Math.max(a, b)];
      const at = opts.cur ?? (opts.extend ? range[0] : a);
      setSel(range);
      setCur(at);
      if (opts.scroll !== false) scrollTo(opts.extend ? b : at);
      if (opts.push !== false && !opts.live) {
        setHistory((h) => {
          const list = h.list.slice(0, h.at + 1);
          list.push([range[0], range[1], opts.node?.id ?? null]);
          while (list.length > 200) list.shift();
          return { list, at: list.length - 1 };
        });
      }
      if (opts.node && tree) {
        tree.remember(opts.node);
        applyNode(opts.node, pathOf(tree, opts.node), !opts.live);
      } else if (opts.live) {
        const field = templates.fieldAt(at) ?? overlay?.fieldAt(at);
        const known = field && tree ? tree.nodes.get(field.id) : undefined;
        if (known && field) applyNode(known, field.path, false);
      } else void resolveAt(at);
    },
    [size, scrollTo, tree, overlay, applyNode, resolveAt, templates.fieldAt],
  );

  const initialKey = initial ? `${evidenceId}:${initial.offset}:${initial.length}` : null;
  const appliedInitial = useRef<string | null>(null);
  useEffect(() => {
    if (!ready || !initial || !initialKey || appliedInitial.current === initialKey) return;
    appliedInitial.current = initialKey;
    if (initial.offset >= size) {
      say(`Offset ${N(initial.offset)} fica além do fim do arquivo (${N(size)} bytes).`);
      return;
    }
    const end = Math.min(size, initial.offset + Math.max(1, initial.length)) - 1;
    select(initial.offset, end, { scroll: false });
    scrollTo(initial.offset, true);
  }, [ready, initial, initialKey, size, select, scrollTo, say]);

  const pick = useCallback(
    (target: HexNode) => {
      if (!target.ranges.length) return;
      const [from, to] = selectionOf(target.ranges);
      select(from, to, { node: target });
    },
    [select],
  );

  revealRef.current = pick;

  const pickField = useCallback(
    (field: OverlayField) => {
      const known = tree?.nodes.get(field.id);
      if (known) pick(known);
      else {
        const [from, to] = selectionOf(field.ranges);
        select(from, to, { cur: from });
      }
    },
    [tree, pick, select],
  );

  const pickById = useCallback(
    async (id: number, offset: number) => {
      const known = tree?.nodes.get(id);
      if (known) return pick(known);
      const res = await getNodesAt(evidenceId, offset);
      res.nodes.forEach((n) => tree?.remember(n));
      const target = res.nodes.find((n) => n.id === id) ?? res.nodes[0];
      if (target) pick(target);
    },
    [tree, pick, evidenceId],
  );

  // Seleção inicial: Pre-skip no Opus, como no protótipo; início do arquivo nos demais.
  const opened = useRef<string | null>(null);
  useEffect(() => {
    if (!ready || !tree || !info || opened.current === `${evidenceId}:${reload}`) return;
    opened.current = `${evidenceId}:${reload}`;
    if (initial && initial.offset < info.file_size) return;
    if (info.summary && "pre_skip" in info.summary && info.summary.pre_skip != null) {
      const handle = search(evidenceId, { mode: "field", pattern: "Pre-skip" });
      handle.promise
        .then((res) => {
          const hit = (res.hits as SearchHit[]).find((h) => h.name === "Pre-skip");
          if (hit?.node_id != null) void pickById(hit.node_id, hit.offset);
          else select(0, 0);
        })
        .catch(() => select(0, 0));
    } else select(0, 0);
  }, [ready, tree, info, evidenceId, reload, pickById, select, initial]);

  const jumpHistory = useCallback(
    (delta: number) => {
      const target = history.list[history.at + delta];
      if (!target) return;
      setHistory((h) => ({ ...h, at: h.at + delta }));
      const [a, b, id] = target;
      const known = id != null ? tree?.nodes.get(id) : undefined;
      select(a, b, { push: false, node: known });
    },
    [history, tree, select],
  );

  const sortedHits = hits;
  const hasHit = useCallback(
    (offset: number) => {
      if (!sortedHits.length || searchMode === "fld") return false;
      let lo = 0;
      let hi = sortedHits.length - 1;
      while (lo <= hi) {
        const mid = (lo + hi) >> 1;
        const h = sortedHits[mid];
        if (offset < h.offset) hi = mid - 1;
        else if (offset >= h.offset + h.length) lo = mid + 1;
        else return true;
      }
      return false;
    },
    [sortedHits, searchMode],
  );

  const step = useCallback(
    (delta: number, absolute = false) => {
      if (!hits.length) return;
      const next = absolute ? delta : (hitIndex + delta + hits.length) % hits.length;
      setHitIndex(next);
      const h = hits[next];
      if (h.nodeId != null) void pickById(h.nodeId, h.offset);
      else select(h.offset, h.offset + h.length - 1);
    },
    [hits, hitIndex, select, pickById],
  );

  const runSearch = useCallback(() => {
    const text = query.trim();
    searchHandle.current?.cancel();
    setHits([]);
    setHitIndex(-1);
    setHitNote("");
    if (!text) return;
    let body: SearchBody;
    let length = 0;
    try {
      if (searchMode === "hex") {
        const pattern = hexPattern(text);
        body = { mode: "hex", pattern };
        length = pattern.split(" ").length;
      } else if (searchMode === "txt") {
        body = { mode: "text", pattern: text, ignore_case: true, encoding: "utf-8" };
        length = new TextEncoder().encode(text).length;
      } else if (searchMode === "num") {
        const n = Number(text.replace(/\./g, ""));
        if (!Number.isInteger(n) || n < 0 || n > 4294967295) throw new Error("Use um inteiro de 0 a 4.294.967.295");
        length = n < 65536 ? 2 : 4;
        body = { mode: "number", pattern: String(n), width: length, endian: "both" };
      } else body = { mode: "field", pattern: text };
    } catch (err) {
      say(err instanceof Error ? err.message : String(err));
      return;
    }
    setTab("bus");
    setSearching({ progress: 0 });
    const handle = search(evidenceId, body, (job) => {
      setSearching({ progress: job.progress });
      const partial = job.partial as { hits?: (number | SearchHit)[] } | null;
      if (partial?.hits) setHitNote(`${N(partial.hits.length)} até agora`);
    });
    searchHandle.current = handle;
    handle.promise
      .then((res) => {
        const list: Hit[] = res.hits.map((h) =>
          typeof h === "number"
            ? { offset: h, length, path: null, nodeId: null }
            : { offset: h.offset, length: h.length || length || 1, path: h.path ?? null, nodeId: h.node_id ?? null },
        );
        list.sort((x, y) => x.offset - y.offset);
        setHits(list);
        setHitNote(list.length ? (res.partial ? "parcial" : "") : "Nada");
        if (list.length) {
          const first = Math.max(0, list.findIndex((h) => h.offset >= cur));
          setHitIndex(first);
          const h = list[first];
          if (h.nodeId != null) void pickById(h.nodeId, h.offset);
          else select(h.offset, h.offset + h.length - 1);
        }
      })
      .catch((err) => {
        const e = toHexError(err);
        setHitNote(e.status === 499 ? "Cancelada" : "");
        if (e.status !== 499) say(e.message);
      })
      .finally(() => {
        if (searchHandle.current === handle) searchHandle.current = null;
        setSearching(null);
      });
  }, [query, searchMode, evidenceId, cur, say, select, pickById]);

  const goTo = useCallback(
    async (raw: string) => {
      const s = raw.trim().toLowerCase().replace(",", ".");
      let m: RegExpMatchArray | null;
      let o: number | null = null;
      if ((m = s.match(/^(\d+(?:\.\d+)?)s$/))) {
        try {
          const unit = await getTimeAt(evidenceId, Number(m[1]));
          if (!unit) return say("Este formato não tem mapa de tempo");
          if (Number(m[1]) > unit.time + unit.duration) return say("Tempo fora do áudio");
          return void pickById(unit.node_id, unit.offset);
        } catch (err) {
          return say(toHexError(err).message);
        }
      }
      if ((m = s.match(/^(\d+(?:\.\d+)?)%$/))) o = Math.floor((size * Number(m[1])) / 100);
      else if ((m = s.match(/^fim(?:-(\d+))?$/))) o = size - (Number(m[1]) || 1);
      else if ((m = s.match(/^([+-])(0x[0-9a-f]+|\d+)$/))) o = cur + (m[1] === "+" ? 1 : -1) * Number(m[2]);
      else if (/^0x[0-9a-f]+$|^\d+$/.test(s)) o = Number(s);
      else if (/^[0-9a-f]+$/.test(s)) o = parseInt(s, 16);
      else if (s) {
        try {
          const res = await search(evidenceId, { mode: "field", pattern: s }).promise;
          const list = res.hits as SearchHit[];
          const exact = list.find((h) => (h.name || "").toLowerCase() === s) ?? list.find((h) => (h.name || "").toLowerCase().startsWith(s));
          if (exact?.node_id != null) return void pickById(exact.node_id, exact.offset);
        } catch {
          /* cai na mensagem abaixo */
        }
      }
      if (o == null || Number.isNaN(o)) return say("Posição não reconhecida");
      if (o < 0 || o >= size + (s.endsWith("%") ? 1 : 0)) return say("Posição fora do arquivo");
      select(Math.min(o, size - 1), Math.min(o, size - 1));
      scrollTo(Math.min(o, size - 1), true);
    },
    [evidenceId, size, cur, say, select, scrollTo, pickById],
  );

  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState<{ names: string[]; again: boolean } | null>(null);
  useEffect(() => setSaved(null), [evidenceId]);
  const save = useCallback(
    async (request: ExportRequest) => {
      setSaving(true);
      try {
        const res = await exportToDerivatives(evidenceId, request);
        setSaved({ names: res.derivatives.map((d) => d.original_filename), again: res.already_saved });
      } catch (err) {
        setSaved(null);
        say(toHexError(err).message);
      } finally {
        setSaving(false);
      }
    },
    [evidenceId, say],
  );

  const nextField = useCallback(async () => {
    const field = await overlay?.findNext(cur, () => true);
    if (field) pickField(field);
  }, [overlay, cur, pickField]);

  const nextUnknown = useCallback(() => {
    const unknown = regions.filter((r) => r.status === "unknown" || r.status === "unreferenced");
    const target = unknown.find((r) => r.start > cur) ?? unknown[0];
    if (!target) return say("Nada sem identificação");
    select(target.start, target.start + target.length - 1);
  }, [regions, cur, select, say]);

  const [proofKey, setProofKey] = useState(0);
  const openTab = useCallback((next: DockTab) => {
    if (next === "tpl") setLayout((l) => (l.hd < 330 && window.innerHeight > 800 ? { ...l, hd: 340 } : l));
    setTab(next);
  }, []);

  const mark = useCallback(() => {
    openTab("mrk");
    window.setTimeout(() => rootRef.current?.querySelector<HTMLInputElement>("[aria-label='Título da marcação']")?.focus(), 0);
  }, [openTab]);

  const proof = useCallback(() => {
    setProofKey((k) => k + 1);
    openTab("prv");
  }, [openTab]);

  const createField = useCallback(() => {
    if (!ready) return say("A estrutura ainda está em preparação");
    openTab("tpl");
    void templates.fieldFromSelection(sel).then(() =>
      window.setTimeout(() => {
        const inputs = rootRef.current?.querySelectorAll<HTMLInputElement>(".tpl [data-k=id]");
        inputs?.[inputs.length - 1]?.select();
      }, 0),
    );
  }, [ready, sel, templates, openTab, say]);

  const addMark = useCallback(
    async (title: string, nature: Nature) => {
      try {
        const row = await createAnnotation(evidenceId, { ranges: [[sel[0], sel[1] - sel[0] + 1]], title, nature });
        setMarks((list) => [...list.filter((m) => m.thread_id !== row.thread_id), row]);
        return true;
      } catch (err) {
        say(toHexError(err).message);
        return false;
      }
    },
    [evidenceId, sel, say],
  );

  const removeMark = useCallback(
    async (m: Annotation) => {
      try {
        await deleteAnnotation(evidenceId, m.thread_id, m.revision);
        setMarks((list) => list.filter((x) => x.thread_id !== m.thread_id));
      } catch (err) {
        say(toHexError(err).message);
      }
    },
    [evidenceId, say],
  );

  // Repetições: um job por arquivo, só quando a aba (ou a linha do tempo) pede.
  useEffect(() => {
    if (!ready || repeatState || (tab !== "rep" && tab !== "tmp")) return;
    setRepeatState({ result: null, error: "", progress: 0 });
    const handle = structuralRepeats(evidenceId, (job) =>
      setRepeatState((st) => (st && !st.result ? { ...st, progress: job.progress } : st)),
    );
    repeatHandle.current = handle;
    handle.promise
      .then((result) => setRepeatState({ result, error: "", progress: null }))
      .catch((err) => {
        const e = toHexError(err);
        setRepeatState(e.status === 499 ? null : { result: null, error: e.message, progress: null });
      });
  }, [ready, tab, repeatState, evidenceId]);

  // Atalhos. Letras e setas não agem enquanto se digita.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const k = e.key.toLowerCase();
      if (e.ctrlKey || e.metaKey) {
        if (k === "g") {
          e.preventDefault();
          goRef.current?.select();
        }
        if (k === "f") {
          e.preventDefault();
          searchRef.current?.select();
        }
        return;
      }
      if (k === "f3") {
        e.preventDefault();
        step(e.shiftKey ? -1 : 1);
        return;
      }
      if (e.altKey) {
        if (k === "arrowleft" || k === "arrowright") {
          e.preventDefault();
          jumpHistory(k === "arrowleft" ? -1 : 1);
        }
        return;
      }
      if (isTyping(e.target)) return;
      const moves: Record<string, number> = {
        arrowleft: -1,
        arrowright: 1,
        arrowup: -cols,
        arrowdown: cols,
        pageup: -cols * 16,
        pagedown: cols * 16,
      };
      const mv = moves[k];
      const inDock = (e.target as HTMLElement | null)?.closest?.(".hx-body,.hx-tabs,.hx-bar");
      if (mv && !inDock) {
        e.preventDefault();
        const from = e.shiftKey ? headRef.current : cur;
        const n = clamp(from + mv, 0, size - 1);
        if (e.shiftKey) select(anchorRef.current, n, { extend: true, cur: Math.min(anchorRef.current, n), push: false });
        else select(n, n, { push: false });
        return;
      }
      if (k === "b") {
        e.preventDefault();
        mark();
      }
      if (k === "n") void nextField();
      if (k === "u") nextUnknown();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [cols, cur, size, select, step, jumpHistory, nextField, nextUnknown, mark]);

  const onCols = useCallback(
    (n: number) => {
      setCols(n);
      const row = Math.floor(cur / n);
      setTopRow(clamp(row - Math.floor(rowsVisible / 3), 0, Math.max(0, Math.ceil(size / n) - rowsVisible)));
    },
    [cur, rowsVisible, size],
  );

  const onCoverage = useCallback(
    (status: Status) => {
      const group = status === "opaque" ? ["opaque", "padding"] : [status];
      const list = regions.filter((r) => group.includes(r.status));
      const target = list.find((r) => r.start > cur) ?? list[0];
      if (target) select(target.start, target.start, { cur: target.start });
    },
    [regions, cur, select],
  );

  const splitter = (key: "wl" | "wr" | "hd") => (e: React.PointerEvent<HTMLDivElement>) => {
    e.preventDefault();
    const el = e.currentTarget;
    el.setPointerCapture(e.pointerId);
    const move = (m: PointerEvent) =>
      setLayout((l) => {
        if (key === "hd") return { ...l, hd: clamp(window.innerHeight - m.clientY, 40, window.innerHeight - 300) };
        if (key === "wl") return { ...l, wl: clamp(m.clientX, 200, 560) };
        return { ...l, wr: clamp(window.innerWidth - m.clientX, 220, 520) };
      });
    const up = () => {
      el.removeEventListener("pointermove", move);
      el.removeEventListener("pointerup", up);
    };
    el.addEventListener("pointermove", move);
    el.addEventListener("pointerup", up);
  };

  // Derivados para a tela.
  const field = templates.fieldAt(cur) ?? overlay?.fieldAt(cur) ?? null;
  void version;
  const inspectBytes = bytes ? bytes.slice(cur, 8) : null;
  const digits = offsetDigits(size);
  const n = sel[1] - sel[0] + 1;
  const unitTime = field?.unit?.time;
  // Item do template tem id negativo e não existe no índice: dele se salvam os bytes.
  const ownSize = node && node.id > 0 ? node.ranges.reduce((s, r) => s + r[1], 0) : 0;
  const saveItems: SaveItem[] = [
    { label: "Quadro de prova da seleção", hint: `Imagem e texto · ${N(n)} ${n === 1 ? "byte" : "bytes"} em 0x${hx(sel[0], 1)}`, request: { kind: "quadro", offset: sel[0], length: n, template_id: templates.activeId } },
    { label: "Bytes selecionados", hint: `${N(n)} ${n === 1 ? "byte" : "bytes"}, sem alteração`, request: { kind: "bytes", offset: sel[0], length: n } },
    { label: "Conteúdo do item da árvore", hint: ownSize ? `${node!.label} · arquivo de ZIP sai descomprimido; capa e miniatura saem como imagem` : "Escolha um item na árvore", request: ownSize ? { kind: "campo", node_id: node!.id } : null },
    { label: "Gráfico de entropia", request: { kind: "entropia" } },
    { label: "Histograma", hint: "Imagem e tabela", request: { kind: "histograma" } },
    { label: "Achados em tabela", request: ready ? { kind: "achados" } : null },
    { label: "Estrutura em tabela", hint: "Todos os itens, com valor, posição e explicação", request: ready ? { kind: "estrutura" } : null },
  ];
  const structure: MapBlock[] = useMemo(() => {
    const out: MapBlock[] = [];
    const root = tree?.roots()[0];
    const kids = root && tree ? tree.flatten().filter((r) => r.depth === 1 && r.node).map((r) => r.node!) : [];
    kids.forEach((k, i) => {
      if (!k.ranges.length) return;
      const unknown = k.status === "unknown" || k.status === "unreferenced";
      out.push({ start: k.ranges[0][0], length: k.ranges.reduce((s, r) => s + r[1], 0), color: unknown ? "--c-unk" : i & 1 ? "--c-page" : "--c-a1" });
    });
    for (const r of regions) {
      if (r.status === "unknown" || r.status === "unreferenced") out.push({ start: r.start, length: r.length, color: "--c-unk" });
      if (r.status === "invalid") out.push({ start: r.start, length: r.length, color: "--c-bad" });
    }
    return out;
  }, [tree, tree?.version, regions]);

  const gridMarks = useMemo(
    () => marks.flatMap((m) => m.ranges.map(([a, len]) => ({ a, b: a + len - 1 }))),
    [marks],
  );
  const fieldAtAny = useCallback((o: number) => templates.fieldAt(o) ?? overlay?.fieldAt(o) ?? null, [templates.fieldAt, overlay]);
  const rangeSelect = useCallback(
    (a: number, b: number) => {
      select(a, b);
      scrollTo(a, true);
    },
    [select, scrollTo],
  );
  let pane: React.ReactNode = null;
  if (info && bytes) {
    if (tab === "tpl") pane = <TemplateTab t={templates} bytes={bytes} version={version} size={size} selStart={sel[0]} />;
    else if (tab === "tmp")
      pane = (
        <TimelineTab evidenceId={evidenceId} sel={sel} repeats={repeatState?.result ?? null} onPick={(id, o) => void pickById(id, o)} />
      );
    else if (tab === "ent") pane = <EntropyTab profile={profile} regions={regions} onPick={rangeSelect} />;
    else if (tab === "hst")
      pane = <HistogramTab evidenceId={evidenceId} profile={profile} sel={sel} hv={hv} onHv={(v) => setHv((cur) => (cur === v ? -1 : v))} />;
    else if (tab === "rep")
      pane = (
        <RepeatsTab
          result={repeatState?.result ?? null}
          error={repeatState?.error ?? ""}
          progress={repeatState?.progress ?? null}
          bytes={bytes}
          version={version}
          onRange={rangeSelect}
        />
      );
    else if (tab === "cmp") pane = (
        <CompareTab
          evidenceId={evidenceId}
          name={info.filename}
          evidences={evidences}
          onRange={rangeSelect}
          saving={saving}
          readOnly={!!info.case_closed}
          onSave={(request) => void save(request)}
        />
      );
    else if (tab === "mrk")
      pane = (
        <MarksTab
          marks={marks}
          sel={sel}
          readOnly={!!info.case_closed}
          defaultTitle={node?.label ?? ""}
          onAdd={addMark}
          onRemove={(m) => void removeMark(m)}
          onRange={rangeSelect}
        />
      );
    else if (tab === "prv")
      pane = (
        <ProofTab
          key={proofKey}
          info={info}
          sel={sel}
          bytes={bytes}
          overlay={overlay}
          version={version}
          fieldAt={fieldAtAny}
          template={
            templates.active ? { id: templates.active.id, name: templates.active.name, approved: templates.active.status === "approved" } : null
          }
          readOnly={!!info.case_closed}
          saving={saving}
          onSave={(request) => void save(request)}
          say={say}
        />
      );
  }
  const nodeRanges = node?.ranges ?? [];
  const dockHits: DockHit[] = hits.map((h) => ({ offset: h.offset, length: h.length, path: h.path }));
  const repeats = ready ? Number((info?.summary as { repeats?: number } | undefined)?.repeats ?? 0) : null;
  const formatLabel =
    info?.format === "unknown"
      ? "sem leitor"
      : String(
          (info?.summary as { format_label?: string } | undefined)?.format_label ??
            FORMAT_NAMES[info?.format ?? ""] ??
            info?.format ??
            "formato",
        );

  const preparingView = (
    <div>
      <p style={{ margin: "0 0 8px" }}>
        <b>Estrutura em preparação.</b> Os bytes já podem ser lidos; árvore, cores e inspetor aparecem quando a leitura terminar.
      </p>
      <span className="hx-progress indet">
        <span />
      </span>{" "}
      <span className="mut">{indexJob ? `${Math.round(indexJob.elapsed)} s` : ""}</span>{" "}
      <button
        type="button"
        className="b"
        style={{ height: 26 }}
        onClick={() => {
          indexHandle.current?.cancel();
        }}
      >
        Cancelar
      </button>
    </div>
  );

  const banners: React.ReactNode[] = [];
  if (saved) {
    banners.push(
      <div className="hx-banner ok" key="saved" role="status">
        <span>
          {saved.again ? "Já estava nos derivados" : "Salvo em derivados, com registro na custódia"}: <b>{saved.names.join(", ")}</b>
        </span>
        {caseId ? <Link to={`/cases/${caseId}?tab=derivados`}>Abrir derivados</Link> : null}
        <button type="button" className="b" onClick={() => setSaved(null)}>
          Fechar
        </button>
      </div>,
    );
  }
  if (failure?.kind === "changed") {
    banners.push(
      <div className="hx-banner err" key="changed" role="alert">
        <b>Arquivo alterado.</b> {failure.message}
      </div>,
    );
  } else if (failure) {
    banners.push(
      <div className="hx-banner err" key="err" role="alert">
        {failure.status === 499 ? "A preparação da estrutura foi cancelada." : failure.message}
        <button type="button" className="b" onClick={() => setReload((r) => r + 1)}>
          Tentar de novo
        </button>
      </div>,
    );
  }
  if (info?.case_closed) {
    banners.push(
      <div className="hx-banner info" key="closed">
        Caso fechado: a leitura continua disponível; marcações e derivados não são gravados.
      </div>,
    );
  }
  if (info && info.format === "unknown") {
    banners.push(
      <div className="hx-banner warn" key="noreader">
        Formato sem leitor de estrutura. Os bytes ficam disponíveis e aparecem como não identificados.
      </div>,
    );
  }
  if (info?.partial) {
    banners.push(
      <div className="hx-banner warn" key="partial">
        Leitura parcial da estrutura{info.stop_reason ? `: ${info.stop_reason}` : ""}.{" "}
        {examinedText(info) ? `Estrutura ${examinedText(info)}. ` : ""}
        O restante não foi interpretado em detalhe: aparece como conteúdo não detalhado ou não identificado e não passou
        pelas verificações.
      </div>,
    );
  }

  const appliedRoot = templates.applied.find((x) => x.parent_id == null);
  const templateBanner =
    templates.active && appliedRoot ? (
      <div className="hx-tb" role="status">
        <span>
          Template <b>{templates.active.name}</b> aplicado em {hx(appliedRoot.ranges[0]?.[0] ?? 0, 5)}
          {templates.active.status !== "approved" ? (
            <>
              . <b>Não aprovado</b>: a marca aparece em toda saída
            </>
          ) : null}
          {templates.stopReason ? (
            <>
              . <b>Leitura incompleta</b>: {templates.stopReason}
            </>
          ) : null}
        </span>
        <button type="button" className="b" onClick={() => void templates.apply(null)}>
          Desligar
        </button>
      </div>
    ) : null;

  const style = { "--wl": `${layout.wl}px`, "--wr": `${layout.wr}px`, "--hd": `${layout.hd}px` } as React.CSSProperties;
  const blocked = failure?.kind === "changed" || (phase === "failed" && !info);

  return (
    <div className="hexwb" ref={rootRef} style={style}>
      <HexHeader
        info={info}
        files={files}
        currentId={evidenceId}
        back={back}
        note={failure?.kind === "changed" ? "Arquivo alterado" : phase === "failed" ? "Estrutura indisponível" : undefined}
        onEvidence={onEvidence}
        onCoverage={onCoverage}
      />
      <HexToolbar
        goRef={goRef}
        searchRef={searchRef}
        canBack={history.at > 0}
        canForward={history.at < history.list.length - 1}
        onBack={() => jumpHistory(-1)}
        onForward={() => jumpHistory(1)}
        onGo={(text) => void goTo(text)}
        searchMode={searchMode}
        onSearchMode={setSearchMode}
        query={query}
        onQuery={setQuery}
        onSearch={runSearch}
        onStep={(d) => step(d)}
        hitText={hits.length ? `${hitIndex + 1} de ${N(hits.length)}${hitNote ? ` (${hitNote})` : ""}` : hitNote}
        searching={searching}
        onCancelSearch={() => searchHandle.current?.cancel()}
        colorMode={colorMode}
        onColorMode={setColorMode}
        cols={cols}
        onCols={onCols}
        templateLabel={`Automático (${formatLabel})`}
        templates={templates.templates.map((x) => ({
          id: x.id,
          label: x.status === "approved" ? x.name : `${x.name} · ${STATUS_TEXT[x.status].toLowerCase()}`,
        }))}
        templateId={templates.activeId}
        onTemplate={(id) => {
          void templates.apply(id);
          if (id) templates.setEditingId(id);
        }}
        onCreateField={createField}
        onMark={mark}
        onProof={proof}
        save={<SaveMenu items={saveItems} busy={saving} readOnly={!!info?.case_closed} onSave={(request) => void save(request)} />}
        readOnlyCase={!!info?.case_closed}
      />
      {banners}
      {phase === "loading" ? <div className="hx-center">Carregando o arquivo…</div> : null}
      {info && !blocked && bytes ? (
        <>
          <div className="hx-main">
            <StructureTree
              evidenceId={evidenceId}
              model={tree}
              ready={ready}
              selectedId={node?.id ?? null}
              preparing={phase === "preparing" ? preparingView : "Estrutura indisponível."}
              document={isDocument}
              onExpandAll={() => void expandAll()}
              onPick={pick}
              onPickHit={(hit) => hit.node_id != null && void pickById(hit.node_id, hit.offset)}
              findings={findings?.length ?? 0}
              onFindings={() => openTab("ach")}
            />
            <div className="sp" onPointerDown={splitter("wl")} />
            <section className="pane" aria-label="Bytes">
              <div className="h hx-crumb">
                {path.length ? (
                  path.map((p, i) => (
                    <span key={p.id}>
                      {i ? <span className="mut">›</span> : null}
                      <button
                        type="button"
                        onClick={() => {
                          const known = tree?.nodes.get(p.id);
                          if (known) pick(known);
                        }}
                      >
                        {p.name}
                      </button>
                    </span>
                  ))
                ) : (
                  <span className="mut">{ready ? "Nenhum campo" : "Estrutura em preparação"}</span>
                )}
              </div>
              {templateBanner}
              <HexGrid
                size={size}
                cols={cols}
                topRow={topRow}
                onTopRow={setTopRow}
                onRowsVisible={setRowsVisible}
                bytes={bytes}
                overlay={overlay}
                version={version}
                sel={sel}
                anchor={anchorOf}
                nodeRanges={nodeRanges}
                hasHit={hasHit}
                marks={gridMarks}
                hv={hv}
                templateAt={templateAt}
                colorMode={colorMode}
                onSelect={(a, b, opts) => select(a, b, { ...opts, cur: opts.extend ? Math.min(a, b) : a })}
                onDragEnd={() => {
                  setHistory((h) => {
                    const list = h.list.slice(0, h.at + 1);
                    list.push([sel[0], sel[1], null]);
                    return { list, at: list.length - 1 };
                  });
                  void resolveAt(cur);
                }}
                onPickField={pickField}
              >
                <HexMinimap
                  size={size}
                  cols={cols}
                  topRow={topRow}
                  visibleRows={rowsVisible}
                  cur={cur}
                  structure={structure}
                  entropy={profile ? { values: profile.entropy, block: profile.block } : null}
                  findings={(findings ?? []).map((f) => [f.ranges[0]?.[0] ?? f.anchor, f.ranges[0]?.[1] ?? 1] as [number, number])}
                  hits={hits.map((h) => [h.offset, h.length] as [number, number])}
                  marks={gridMarks.map((m) => [m.a, m.b - m.a + 1] as [number, number])}
                  onJump={(o) => scrollTo(o, true)}
                />
              </HexGrid>
              <div className="hx-st">
                <span className="m">
                  {hx(sel[0], digits)}
                  {n > 1 ? ` a ${hx(sel[1], digits)}` : ""}
                </span>{" "}
                · {N(n)}
                {n > 1 ? " bytes" : " byte"} · {((cur / Math.max(1, size)) * 100).toFixed(1).replace(".", ",")}% do arquivo
                {unitTime != null ? ` · tempo ${T(unitTime)}` : ""}
                {field && (field.status === "unknown" || field.status === "unreferenced") ? " · não identificado" : ""}
              </div>
            </section>
            <div className="sp" onPointerDown={splitter("wr")} />
            <FieldInspector node={ready ? node : null} path={path} cur={cur} bytes={inspectBytes} loading={nodeLoading} preparing={!ready} />
          </div>
          <div className="hx-sd" onPointerDown={splitter("hd")} />
          <HexDock
            tab={tab}
            onTab={openTab}
            findings={ready ? findings : null}
            preparing={!ready}
            partialReason={info?.partial ? (info.stop_reason ?? "") : null}
            repeats={repeatState?.result ? repeatState.result.repeats.length + repeatState.result.periodic.length : repeats}
            hits={dockHits}
            searchQuery={query}
            onFinding={(f) => {
              const [start, length] = f.ranges[0] ?? [f.anchor, 1];
              select(start, start + Math.max(1, length) - 1);
            }}
            onHit={(i) => step(i, true)}
            pathAt={(o) => (templateAt?.(o) ?? overlay?.fieldAt(o))?.path ?? null}
            templates={templates.templates.length}
            marks={marks.length}
            pane={pane}
          />
        </>
      ) : null}
      {toast ? (
        <div className="hx-toast" role="status">
          {toast}
        </div>
      ) : null}
    </div>
  );
}
