import type { CoverageSummary, HexInfo, Status } from "./hexApi";
import { N, pct } from "./hexFormat";

interface Props {
  info: HexInfo | null;
  evidences: { id: string; name: string }[];
  currentId: string;
  backHref: string;
  /** Texto no lugar da cobertura quando não há estrutura para mostrar. */
  note?: string;
  onEvidence: (id: string) => void;
  onCoverage: (status: Status) => void;
}

const PIECES: { status: Status[]; color: string; label: string }[] = [
  { status: ["field"], color: "#6aa5f5", label: "Campos interpretados" },
  { status: ["opaque", "padding"], color: "#8595ad", label: "Conteúdo não detalhado" },
  { status: ["invalid"], color: "#d9534f", label: "Valor inválido" },
  { status: ["unreferenced"], color: "#f0a35e", label: "Sem referência" },
  { status: ["unknown"], color: "#ff7a6e", label: "Não identificado" },
];

function coverageText(cov: CoverageSummary): string {
  const size = cov.file_size;
  const unknown = cov.bytes.unknown || 0;
  const unref = cov.bytes.unreferenced || 0;
  const invalid = cov.bytes.invalid || 0;
  if (!unknown && !unref && !invalid) return "Tudo identificado";
  const parts = [];
  if (unknown) parts.push(`${pct(unknown, size)} não identificado`);
  if (unref) parts.push(`${pct(unref, size)} sem referência`);
  if (invalid) parts.push(`${pct(invalid, size)} com valor inválido`);
  return parts.join(" · ");
}

export default function HexHeader({ info, evidences, currentId, backHref, note, onEvidence, onCoverage }: Props) {
  const cov = info?.coverage_summary;
  return (
    <header>
      <a className="hx-back" href={backHref} title="Voltar ao caso">
        ← Caso
      </a>
      <h1>Painel hexadecimal</h1>
      <select aria-label="Arquivo" value={currentId} onChange={(e) => onEvidence(e.target.value)}>
        {evidences.length ? null : <option value={currentId}>{info?.filename ?? "…"}</option>}
        {evidences.map((item) => (
          <option key={item.id} value={item.id}>
            {item.name}
          </option>
        ))}
      </select>
      {info ? (
        <span className="mut m" title={info.sha256}>
          {N(info.file_size)} bytes · SHA-256 {info.sha256.slice(0, 8)}…
        </span>
      ) : null}
      <span className="ro">Somente leitura</span>
      <div className="hx-cov">
        {cov ? (
          <>
            <div className="hx-covb">
              {PIECES.map((piece) => {
                const bytes = piece.status.reduce((s, k) => s + (cov.bytes[k] || 0), 0);
                if (!bytes) return null;
                const label = `${piece.label}: ${pct(bytes, cov.file_size)}`;
                return (
                  <button
                    type="button"
                    key={piece.label}
                    title={label}
                    aria-label={label}
                    style={{ width: `${(bytes / cov.file_size) * 100}%`, background: piece.color }}
                    onClick={() => onCoverage(piece.status[0])}
                  />
                );
              })}
            </div>
            <span>{coverageText(cov)}</span>
          </>
        ) : (
          <span className="mut">{note ?? (info && !info.index_ready ? "Estrutura em preparação" : "")}</span>
        )}
      </div>
    </header>
  );
}
