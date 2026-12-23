import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  applyTemplate,
  approveTemplate,
  createTemplate,
  listTemplateModels,
  listTemplates,
  newTemplateVersion,
  returnTemplate,
  submitTemplate,
  toHexError,
  updateTemplate,
  type HexNode,
  type HexTemplate,
  type OverlayField,
  type PathItem,
  type TemplateModelFile,
} from "./hexApi";
import type { ByteCache } from "./hexData";
import { hx } from "./hexFormat";
import { buildSegments, segmentAt } from "./segments";
import { FIELD_CATEGORIES, decodeKsy, fromKsy, ksyName, recordSize, suggestType, toKsy, type TplField, type TplTable } from "./templateModel";
import type { TreeModel } from "./treeModel";

export const STATUS_TEXT: Record<HexTemplate["status"], string> = {
  draft: "Rascunho",
  submitted: "Enviado",
  approved: "Aprovado",
  returned: "Devolvido",
};

interface Options {
  evidenceId: string;
  userId: string | null;
  isAdmin: boolean;
  tree: TreeModel | null;
  bytes: ByteCache | null;
  say: (text: string) => void;
  /** Chamado quando outro template passa a valer: leva bytes, árvore e inspetor ao primeiro campo dele. */
  onReveal?: (node: HexNode) => void;
}

/** Ids negativos para não colidir com os nós do leitor; cor por posição do campo no registro. */
function remap(nodes: HexNode[], row: HexTemplate | undefined): HexNode[] {
  const approved = row?.status === "approved";
  const childCount = new Map<number, number>();
  nodes.forEach((n) => n.parent_id != null && childCount.set(n.parent_id, (childCount.get(n.parent_id) ?? 0) + 1));
  const position = new Map<number, number>();
  return nodes.map((n) => {
    const leaf = !childCount.get(n.id) && n.parent_id != null;
    const index = n.parent_id == null ? 0 : (position.get(n.parent_id) ?? 0);
    if (n.parent_id != null) position.set(n.parent_id, index + 1);
    const root = n.parent_id == null && row;
    return {
      ...n,
      ...(root ? { label: `Template: ${row.name}`, display: n.display || STATUS_TEXT[row.status] } : {}),
      id: -n.id,
      parent_id: n.parent_id == null ? null : -n.parent_id,
      children_count: childCount.get(n.id) ?? 0,
      category: leaf ? FIELD_CATEGORIES[index % FIELD_CATEGORIES.length] : n.category,
      help: [n.help, approved ? "Lido por template aprovado." : "Lido por template não aprovado."].filter(Boolean).join(" "),
      spec_ref: "",
    };
  });
}

export function firstField(nodes: HexNode[]): HexNode | null {
  const parents = new Set(nodes.map((n) => n.parent_id));
  let best: HexNode | null = null;
  for (const n of nodes) {
    if (n.parent_id == null || parents.has(n.id) || !n.ranges.length) continue;
    if (!best || n.ranges[0][0] < best.ranges[0][0]) best = n;
  }
  return best ?? nodes.find((n) => n.parent_id == null && n.ranges.length) ?? null;
}

export function useHexTemplates({ evidenceId, userId, isAdmin, tree, bytes, say, onReveal }: Options) {
  const [templates, setTemplates] = useState<HexTemplate[]>([]);
  const [listError, setListError] = useState("");
  const [activeId, setActiveId] = useState<string | null>(null);
  const activeRef = useRef<string | null>(null);
  const [editingId, setEditingId] = useState<string | null>(null);
  const [applied, setApplied] = useState<HexNode[]>([]);
  const [applyError, setApplyError] = useState("");
  const [banner, setBanner] = useState<string | null>(null);
  const [stopReason, setStopReason] = useState("");
  const [importError, setImportError] = useState("");
  const [models, setModels] = useState<TemplateModelFile[]>([]);
  const [busy, setBusy] = useState(false);
  const queue = useRef<Promise<unknown>>(Promise.resolve());

  const byId = useMemo(() => new Map(templates.map((t) => [t.id, t])), [templates]);
  const active = activeId ? byId.get(activeId) ?? null : null;
  const editing = editingId ? byId.get(editingId) ?? null : null;
  const mine = (t: HexTemplate) => t.author_id === userId;

  const refresh = useCallback(async () => {
    try {
      const list = await listTemplates();
      setTemplates(list);
      setListError("");
      return list;
    } catch (err) {
      setListError(toHexError(err).message);
      return null;
    }
  }, []);

  useEffect(() => {
    void refresh();
    // Sem os modelos a aba continua útil: a lista só não aparece.
    listTemplateModels().then(setModels, () => undefined);
  }, [refresh]);

  // Trocar de evidência desliga o template aplicado.
  useEffect(() => {
    activeRef.current = null;
    setActiveId(null);
    setApplied([]);
    setBanner(null);
    setStopReason("");
    setApplyError("");
  }, [evidenceId]);

  useEffect(() => {
    tree?.setExtra(applied.length ? applied : null);
  }, [tree, applied]);

  /** Aplica o template e devolve o primeiro campo lido por ele (ou a raiz), para levar a seleção até lá. */
  const apply = useCallback(
    async (id: string | null, list?: HexTemplate[]): Promise<HexNode | null> => {
      const switched = id !== activeRef.current;
      activeRef.current = id;
      setActiveId(id);
      setApplyError("");
      setStopReason("");
      if (!id) {
        setApplied([]);
        setBanner(null);
        return null;
      }
      const row = (list ?? templates).find((t) => t.id === id);
      try {
        const res = await applyTemplate(evidenceId, id);
        const mapped = remap(res.nodes, row);
        // Já registra na árvore: quem navega logo em seguida precisa achar os pais do campo.
        tree?.setExtra(mapped.length ? mapped : null);
        setApplied(mapped);
        setBanner(res.banner);
        setStopReason(res.partial ? res.stop_reason || "A leitura parou antes do fim do template." : "");
        const first = firstField(mapped);
        if (first && switched) onReveal?.(first);
        return first;
      } catch (err) {
        setApplied([]);
        setBanner(null);
        setApplyError(toHexError(err).message);
        return null;
      }
    },
    [evidenceId, templates, tree, onReveal],
  );

  const index = useMemo(() => new Map(applied.map((n) => [n.id, n])), [applied]);

  // Campos podem se sobrepor (segmento e seção de um executável): vale o menor em cada byte.
  const segments = useMemo(() => {
    const kids = new Set(applied.map((n) => n.parent_id));
    return buildSegments(
      applied.filter((n) => n.parent_id != null && !kids.has(n.id) && n.ranges.length).map((n) => ({ ranges: n.ranges, value: n })),
    );
  }, [applied]);

  const pathOf = useCallback(
    (node: HexNode): PathItem[] => {
      const out: PathItem[] = [];
      for (let n: HexNode | undefined = node; n; n = n.parent_id != null ? index.get(n.parent_id) : undefined) {
        out.unshift({ id: n.id, name: n.label });
      }
      return out;
    },
    [index],
  );

  const leafAt = useCallback((o: number): HexNode | null => segmentAt(segments, o), [segments]);

  const fieldAt = useCallback(
    (o: number): OverlayField | null => {
      const node = leafAt(o);
      if (!node) return null;
      return {
        id: node.id,
        name: node.label,
        ranges: node.ranges,
        category: node.category,
        status: node.status,
        display: node.display,
        has_finding: false,
        path: pathOf(node),
        unit: null,
      };
    },
    [leafAt, pathOf],
  );

  /** Grava em fila. Aprovado não muda: cria versão nova em rascunho. */
  const save = useCallback(
    (row: HexTemplate, name: string, source: string): Promise<HexTemplate | null> => {
      const job = queue.current.then(async () => {
        setBusy(true);
        try {
          let saved: HexTemplate;
          if (row.status === "approved" || !mine(row)) {
            saved = await newTemplateVersion(row.id, name.replace(/ v\d+$/, "") + ` v${row.version + 1}`, source);
            say("Aprovado não muda. Criei uma versão nova, em rascunho");
          } else saved = await updateTemplate(row.id, name, source);
          const list = await refresh();
          setEditingId(saved.id);
          if (activeId === row.id || activeId === saved.id) await apply(saved.id, list ?? undefined);
          return saved;
        } catch (err) {
          say(toHexError(err).message);
          return null;
        } finally {
          setBusy(false);
        }
      });
      queue.current = job.catch(() => undefined);
      return job;
    },
    [activeId, apply, refresh, say, userId],
  );

  const create = useCallback(
    async (start: number) => {
      const count = templates.filter(mine).length + 1;
      const name = `Meu template ${count}`;
      try {
        const row = await createTemplate(name, toKsy(name, { start, rep: 1, le: true, fields: [] }));
        const list = await refresh();
        setEditingId(row.id);
        await apply(row.id, list ?? undefined);
        return row;
      } catch (err) {
        say(toHexError(err).message);
        return null;
      }
    },
    [templates, refresh, apply, say, userId],
  );

  /** Cria a partir de um .ksy pronto e já usa no arquivo aberto. O erro fica na aba, com a linha. */
  const createFrom = useCallback(
    async (name: string, source: string) => {
      setImportError("");
      try {
        const row = await createTemplate(name, source);
        const list = await refresh();
        setEditingId(row.id);
        await apply(row.id, list ?? undefined);
        say("Template criado em rascunho e aplicado a este arquivo");
      } catch (err) {
        setImportError(`${name}: ${toHexError(err).message}`);
      }
    },
    [refresh, apply, say],
  );

  const importFile = useCallback(
    async (file: File) => {
      if (file.size > 512 * 1024) {
        setImportError(`${file.name}: acima de 512 KB`);
        return;
      }
      const source = decodeKsy(new Uint8Array(await file.arrayBuffer()));
      await createFrom(ksyName(source, file.name), source);
    },
    [createFrom],
  );

  /** Fluxo principal: seleção vira campo; lacuna até ela vira intervalo_N. */
  const fieldFromSelection = useCallback(
    async (sel: [number, number]) => {
      let row = editing && (mine(editing) || editing.status === "approved") ? editing : null;
      const table = row ? fromKsy(row.source) : null;
      if (!row || !table || (activeId !== row.id && table.fields.length)) {
        row = await create(sel[0]);
        if (!row) return;
      }
      const current = fromKsy(row.source) ?? { start: sel[0], rep: 1, le: true, fields: [] };
      const [a, b] = sel;
      const n = b - a + 1;
      if (!current.fields.length) current.start = a;
      const end = current.start + recordSize(current);
      if (a < end) {
        await apply(row.id);
        say(`Este trecho já pertence ao template ou vem antes dele. Selecione adiante de ${hx(end, 5)}`);
        return;
      }
      if (a > end) current.fields.push({ id: `intervalo_${current.fields.length + 1}`, ty: "bytes", n: a - end });
      let ty: TplField["ty"] = "bytes";
      if (bytes && n <= 64) {
        await bytes.ensure(a, a + n).catch(() => undefined);
        const sample = bytes.slice(a, n);
        if (sample && sample.length === n) ty = suggestType(sample);
      }
      current.fields.push({ id: `campo_${current.fields.length + 1}`, ty, n });
      const saved = await save(row, row.name, toKsy(row.name, current));
      if (saved) {
        if (activeId !== saved.id) await apply(saved.id);
        say("Campo criado. Dê um nome a ele");
      }
    },
    [editing, activeId, create, apply, save, bytes, say, userId],
  );

  const transition = useCallback(
    async (kind: "submit" | "approve" | "return", reason = "") => {
      if (!editing) return;
      try {
        if (kind === "submit") await submitTemplate(editing.id);
        else if (kind === "approve") await approveTemplate(editing.id);
        else await returnTemplate(editing.id, reason);
        const list = await refresh();
        if (activeId === editing.id) await apply(editing.id, list ?? undefined);
        say(kind === "submit" ? "Enviado ao administrador" : kind === "approve" ? "Template aprovado" : "Template devolvido ao autor");
      } catch (err) {
        say(toHexError(err).message);
      }
    },
    [editing, activeId, refresh, apply, say],
  );

  const table: TplTable | null = editing ? fromKsy(editing.source) : null;

  return {
    templates,
    listError,
    active,
    activeId,
    editing,
    editingId,
    setEditingId,
    table,
    applied,
    banner,
    applyError,
    stopReason,
    importError,
    models,
    createFrom,
    importFile,
    busy,
    isAdmin,
    mine,
    apply,
    save,
    create,
    fieldFromSelection,
    transition,
    leafAt,
    fieldAt,
    pathOf,
  };
}

export type TemplatesState = ReturnType<typeof useHexTemplates>;
