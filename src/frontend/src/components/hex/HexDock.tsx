import type { Finding, PathItem } from "./hexApi";
import { N, NATURE_TEXT, SEVERITY_TEXT, hx } from "./hexFormat";

export type DockTab = "ach" | "tpl" | "tmp" | "ent" | "hst" | "rep" | "cmp" | "mrk" | "bus" | "prv";

export interface DockHit {
  offset: number;
  length: number;
  path: PathItem[] | null;
}

interface Props {
  tab: DockTab;
  onTab: (tab: DockTab) => void;
  findings: Finding[] | null;
  /** Estrutura ainda em leitura: não afirmar ausência de achados. */
  preparing: boolean;
  repeats: number | null;
  hits: DockHit[];
  searchQuery: string;
  onFinding: (finding: Finding) => void;
  /** Motivo da leitura parcial; `null` quando a estrutura foi lida até o fim. */
  partialReason: string | null;
  onHit: (index: number) => void;
  pathAt: (offset: number) => PathItem[] | null;
  templates: number;
  marks: number;
  /** Conteúdo da aba ativa, quando não é Achados nem Busca. */
  pane: React.ReactNode;
}

function FindingsTab({
  findings,
  preparing,
  onFinding,
  partialReason,
}: {
  findings: Finding[] | null;
  preparing: boolean;
  onFinding: (f: Finding) => void;
  partialReason: string | null;
}) {
  if (preparing) return <span className="mut">Os achados aparecem quando a leitura da estrutura terminar.</span>;
  if (findings == null) return <span className="mut">Carregando achados…</span>;
  const partial =
    partialReason != null ? (
      <p className="mut">
        Leitura parcial{partialReason ? ` (${partialReason})` : ""}. O que não foi lido não passou pelas verificações.
      </p>
    ) : null;
  if (!findings.length) {
    if (partial) return <>Nenhuma das verificações encontrou inconsistência no que foi lido. {partial}</>;
    return <>Todos os bytes foram examinados. Nenhuma das verificações encontrou inconsistência. Isso não exclui edição prévia.</>;
  }
  return (
    <>
      {partial}
      {findings.map((q, i) => {
        const sev = SEVERITY_TEXT[q.severity] ?? q.severity;
        return (
          <div className="fd" key={`${q.code}-${i}`}>
            <span className={`sev ${q.severity === "high" ? "alta" : q.severity === "medium" ? "media" : ""}`}>{sev}</span>
            <div>
              <p>
                <b>{q.message}</b>
              </p>
              {q.possible_causes.length ? <p className="mut">Causas possíveis: {q.possible_causes.join(", ")}.</p> : null}
            </div>
            <span className="rw" style={{ margin: 0 }}>
              <span className="bd">{NATURE_TEXT[q.nature] ?? q.nature}</span>
              <span className="m mut">{q.code}</span>
              <button type="button" className="b" onClick={() => onFinding(q)}>
                Ver em {hx(q.ranges[0]?.[0] ?? q.anchor, 5)}
              </button>
            </span>
          </div>
        );
      })}
    </>
  );
}

function SearchTab({ hits, onHit, pathAt }: Pick<Props, "hits" | "onHit" | "pathAt">) {
  if (!hits.length) {
    return (
      <>
        Digite na busca acima e tecle Enter. Exemplos: <span className="m">4F 67 67 53</span> em Bytes,{" "}
        <span className="m">trecho</span> em Texto, <span className="m">312</span> em Número, <span className="m">Vendor</span> em Campo.
      </>
    );
  }
  return (
    <table>
      <thead>
        <tr>
          <th>Posição</th>
          <th>Campo</th>
          <th>Intervalo</th>
        </tr>
      </thead>
      <tbody>
        {hits.slice(0, 500).map((h, i) => {
          const path = h.path ?? pathAt(h.offset);
          return (
            <tr key={`${h.offset}-${i}`}>
              <td>
                <button type="button" className="b m" onClick={() => onHit(i)}>
                  {hx(h.offset, 6)}
                </button>
              </td>
              <td>{path ? path.slice(1).map((p) => p.name).join(" › ") : ""}</td>
              <td>{i ? `+${N(h.offset - hits[i - 1].offset)}` : ""}</td>
            </tr>
          );
        })}
      </tbody>
    </table>
  );
}

/** Doca inferior com uma peça por aba. */
export default function HexDock(p: Props) {
  const tabs: [DockTab, string][] = [
    ["ach", p.findings ? `Achados ${p.findings.length}` : "Achados"],
    ["tpl", `Templates ${p.templates}`],
    ["tmp", "Linha do tempo"],
    ["ent", "Entropia"],
    ["hst", "Histograma"],
    ["rep", p.repeats == null ? "Repetições" : `Repetições ${p.repeats}`],
    ["cmp", "Comparação"],
    ["mrk", `Marcações ${p.marks}`],
    ["bus", `Busca ${p.hits.length}`],
    ["prv", "Quadro de prova"],
  ];
  return (
    <div className="hx-dock">
      <div className="hx-tabs" role="tablist">
        {tabs.map(([key, label]) => (
          <button
            type="button"
            role="tab"
            key={key}
            aria-selected={key === p.tab}
            className={key === p.tab ? "on" : ""}
            onClick={() => p.onTab(key)}
          >
            {label}
          </button>
        ))}
      </div>
      <div className="hx-body">
        {p.tab === "ach" ? <FindingsTab findings={p.findings} preparing={p.preparing} onFinding={p.onFinding} partialReason={p.partialReason} /> : null}
        {p.tab === "bus" ? <SearchTab hits={p.hits} onHit={p.onHit} pathAt={p.pathAt} /> : null}
        {p.tab !== "ach" && p.tab !== "bus" ? p.pane : null}
      </div>
    </div>
  );
}
