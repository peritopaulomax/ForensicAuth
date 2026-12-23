import { useEffect, useMemo, useRef, useState, useSyncExternalStore } from "react";
import { search, type HexNode, type SearchHit } from "./hexApi";
import { SEVERITY_TEXT, fieldColor, hx } from "./hexFormat";
import type { TreeModel, TreeRow } from "./treeModel";

const TH = 26;

interface Props {
  evidenceId: string;
  model: TreeModel | null;
  ready: boolean;
  selectedId: number | null;
  preparing: React.ReactNode;
  /** Formatos com leitor detalhado: valores coloridos por tipo e botões de abrir e fechar tudo. */
  document?: boolean;
  onExpandAll?: () => void;
  onPick: (node: HexNode) => void;
  onPickHit: (hit: SearchHit) => void;
  findings: number;
  onFindings: () => void;
}

interface FilterRow {
  id: number;
  name: string;
  display: string;
  offset: number | null;
  depth: number;
  hit: SearchHit | null;
}

function nodeOffset(node: HexNode): number | null {
  return node.ranges.length ? node.ranges[0][0] : null;
}

export default function StructureTree({
  evidenceId,
  model,
  ready,
  selectedId,
  preparing,
  document: isDocument,
  onExpandAll,
  onPick,
  onPickHit,
  findings,
  onFindings,
}: Props) {
  const scRef = useRef<HTMLDivElement>(null);
  const [scrollTop, setScrollTop] = useState(0);
  const [height, setHeight] = useState(400);
  const [filter, setFilter] = useState("");
  const [filtered, setFiltered] = useState<FilterRow[] | null>(null);
  const [filterNote, setFilterNote] = useState("");

  const version = useSyncExternalStore(
    (fn) => (model ? model.subscribe(fn) : () => undefined),
    () => model?.version ?? 0,
  );
  const rows: TreeRow[] = useMemo(() => (model ? model.flatten() : []), [model, version]);

  useEffect(() => {
    const el = scRef.current;
    if (!el) return;
    const ro = new ResizeObserver(() => setHeight(el.clientHeight));
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  useEffect(() => {
    const text = filter.trim();
    if (!text) {
      setFiltered(null);
      setFilterNote("");
      return;
    }
    let live = true;
    const timer = setTimeout(() => {
      const handle = search(evidenceId, { mode: "field", pattern: text });
      handle.promise
        .then((res) => {
          if (!live) return;
          const hits = res.hits as SearchHit[];
          const seen = new Map<number, FilterRow>();
          const order: FilterRow[] = [];
          for (const hit of hits) {
            const path = hit.path || [];
            path.forEach((item, depth) => {
              const isHit = item.id === hit.node_id;
              const known = seen.get(item.id);
              if (known) {
                if (isHit) {
                  known.hit = hit;
                  known.display = hit.display || "";
                  known.offset = hit.offset;
                }
                return;
              }
              const row: FilterRow = {
                id: item.id,
                name: item.name,
                display: isHit ? hit.display || "" : "",
                offset: isHit ? hit.offset : null,
                depth,
                hit: isHit ? hit : null,
              };
              seen.set(item.id, row);
              order.push(row);
            });
          }
          setFiltered(order);
          setFilterNote(res.partial ? "Mostrando os primeiros resultados" : hits.length ? "" : "Nenhum campo");
        })
        .catch(() => live && setFilterNote("Não foi possível filtrar"));
    }, 300);
    return () => {
      live = false;
      clearTimeout(timer);
    };
  }, [filter, evidenceId]);

  // Mantém o campo selecionado à vista.
  useEffect(() => {
    if (selectedId == null || filtered) return;
    const el = scRef.current;
    if (!el) return;
    const i = rows.findIndex((row) => row.node?.id === selectedId);
    if (i < 0) return;
    const y = i * TH;
    if (y < el.scrollTop || y > el.scrollTop + el.clientHeight - TH) {
      el.scrollTop = Math.max(0, y - el.clientHeight / 2);
      setScrollTop(el.scrollTop);
    }
  }, [selectedId, rows, filtered]);

  const count = filtered ? filtered.length : rows.length;
  const first = Math.max(0, Math.floor(scrollTop / TH) - 3);
  const last = Math.min(count, first + Math.ceil(height / TH) + 7);

  useEffect(() => {
    if (!model || filtered) return;
    for (let i = first; i < last; i++) {
      const row = rows[i];
      if (row && !row.node) void model.loadPage(row.parent, row.index).catch(() => undefined);
    }
  }, [model, rows, first, last, filtered]);

  const body: React.ReactNode[] = [];
  for (let i = first; i < last; i++) {
    if (filtered) {
      const row = filtered[i];
      body.push(
        <div
          key={`f${row.id}`}
          className={`tr${row.id === selectedId ? " s" : ""}`}
          style={{ top: i * TH }}
          onClick={() => row.hit && onPickHit(row.hit)}
        >
          <span className="n" style={{ paddingLeft: row.depth * 13 }}>
            <span className="tw" />
            <span title={row.name}>{row.name}</span>
          </span>
          <span className="mut" title={row.display}>
            {row.display}
          </span>
          <span className="m">{row.offset != null ? hx(row.offset, 5) : ""}</span>
        </div>,
      );
      continue;
    }
    const row = rows[i];
    const node = row.node;
    if (!node) {
      body.push(
        <div key={`p${row.parent}:${row.index}`} className="tr" style={{ top: i * TH }}>
          <span className="n mut" style={{ paddingLeft: row.depth * 13 + 19 }}>
            …
          </span>
          <span />
          <span />
        </div>,
      );
      continue;
    }
    const offset = nodeOffset(node);
    const unknown = node.status === "unknown" || node.status === "unreferenced";
    body.push(
      <div
        key={node.id}
        className={`tr${node.id === selectedId ? " s" : ""}`}
        data-node={node.id}
        style={{ top: i * TH }}
        onClick={(e) => {
          if ((e.target as HTMLElement).closest("[data-tw]") && node.children_count) void model?.toggle(node.id);
          else onPick(node);
        }}
        onDoubleClick={(e) => {
          if (!(e.target as HTMLElement).closest("[data-tw]") && node.children_count) void model?.toggle(node.id);
        }}
      >
        <span className="n" style={{ paddingLeft: row.depth * 13 }}>
          <span className="tw" data-tw>
            {node.children_count ? (row.open ? "▾" : "▸") : ""}
          </span>
          <span
            className={`sw${unknown ? " unk" : ""}`}
            style={{ backgroundColor: fieldColor(node.category, node.status, null) }}
            title={unknown ? "Não identificado" : undefined}
          />
          <span title={node.label} className={isDocument ? `k-${node.type}` : undefined}>
            {node.type === "xml_element" ? `<${node.label}>` : node.label}
          </span>
          {row.depth === 0 && node.id > 0 && findings ? (
            <button
              type="button"
              className="fn"
              title="Abrir a lista de achados"
              onClick={(e) => {
                e.stopPropagation();
                onFindings();
              }}
            >
              {findings} {findings === 1 ? "achado" : "achados"}
            </button>
          ) : node.finding ? (
            <span className={`fl ${node.finding}`} title={`Achado neste item. Gravidade: ${SEVERITY_TEXT[node.finding].toLowerCase()}`} aria-label="Achado neste item">
              !
            </span>
          ) : null}
        </span>
        <span className={isDocument ? `v-${node.type}${node.children_count ? " mut" : ""}` : "mut"} title={node.display}>
          {node.display}
        </span>
        <span className="m">{offset != null ? hx(offset, 5) : ""}</span>
      </div>,
    );
  }

  return (
    <section className={`pane${isDocument ? " hx-docu" : ""}`} aria-label="Estrutura">
      <div className="h">
        <b>Estrutura</b>
        <input
          className="hx-tf"
          placeholder="Filtrar campo ou valor"
          aria-label="Filtrar estrutura"
          value={filter}
          onChange={(e) => setFilter(e.target.value)}
          disabled={!ready}
        />
        {isDocument ? (
          <>
            <button type="button" className="b" disabled={!ready} title="Abrir todos os níveis" onClick={onExpandAll}>
              Expandir
            </button>
            <button type="button" className="b" disabled={!ready} title="Fechar todos os níveis" onClick={() => model?.collapse()}>
              Recolher
            </button>
          </>
        ) : null}
      </div>
      <div className="th">
        <span>Campo</span>
        <span>Valor</span>
        <span>Posição</span>
      </div>
      {filterNote ? <div className="hx-tree-msg mut">{filterNote}</div> : null}
      <div
        className="sc"
        ref={scRef}
        tabIndex={0}
        onScroll={(e) => setScrollTop((e.target as HTMLDivElement).scrollTop)}
      >
        {ready ? (
          <>
            <div style={{ height: count * TH }} />
            {body}
          </>
        ) : (
          <div className="hx-tree-msg">{preparing}</div>
        )}
      </div>
    </section>
  );
}
