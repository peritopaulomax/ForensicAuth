import { useEffect, useRef, useState } from "react";
import type { CoverageSummary, HexInfo, Status } from "./hexApi";
import HexFileChooser from "./HexFileChooser";
import type { HexFile } from "./hexFiles";
import { N, pct } from "./hexFormat";

export interface HexBack {
  /** Nome da tela de origem; "Caso" quando o painel foi aberto por link direto. */
  label: string;
  href: string;
  onClick: () => void;
}

export interface HexFilesState {
  files: HexFile[];
  loading: boolean;
  error: string;
}

interface Props {
  info: HexInfo | null;
  files: HexFilesState;
  currentId: string;
  back: HexBack;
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

/** Quanto a leitura parcial examinou; null quando o índice não informa. */
export function examinedText(info: Pick<HexInfo, "examined_until" | "file_size">): string | null {
  if (info.examined_until == null || !info.file_size) return null;
  return `interpretada até o byte ${N(info.examined_until)} (${pct(info.examined_until, info.file_size)} do arquivo)`;
}

export function coverageText(cov: CoverageSummary, info?: Pick<HexInfo, "partial" | "examined_until" | "file_size"> | null): string {
  const size = cov.file_size;
  const unknown = cov.bytes.unknown || 0;
  const unref = cov.bytes.unreferenced || 0;
  const invalid = cov.bytes.invalid || 0;
  if (info?.partial) {
    const examined = examinedText({ ...info, file_size: info.file_size || size });
    return `Leitura parcial${examined ? ` · ${examined}` : ""}`;
  }
  if (!unknown && !unref && !invalid) {
    // Conteúdo opaco (mídia comprimida) tem lugar conhecido, mas não foi interpretado.
    const opaque = cov.bytes.opaque || 0;
    return opaque ? `Estrutura identificada · ${pct(opaque, size)} de conteúdo não detalhado` : "Tudo identificado";
  }
  const parts = [];
  if (unknown) parts.push(`${pct(unknown, size)} não identificado`);
  if (unref) parts.push(`${pct(unref, size)} sem referência`);
  if (invalid) parts.push(`${pct(invalid, size)} com valor inválido`);
  return parts.join(" · ");
}

export function BackLink({ back }: { back: HexBack }) {
  return (
    <a
      className="hx-back"
      href={back.href}
      title={`Voltar para ${back.label}`}
      onClick={(e) => {
        if (e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
        e.preventDefault();
        back.onClick();
      }}
    >
      ← {back.label}
    </a>
  );
}

export default function HexHeader({ info, files, currentId, back, note, onEvidence, onCoverage }: Props) {
  const cov = info?.coverage_summary;
  const [choosing, setChoosing] = useState(false);
  const wrapRef = useRef<HTMLSpanElement>(null);
  useEffect(() => {
    if (!choosing) return;
    const away = (e: MouseEvent) => {
      if (!wrapRef.current?.contains(e.target as Node)) setChoosing(false);
    };
    document.addEventListener("mousedown", away);
    return () => document.removeEventListener("mousedown", away);
  }, [choosing]);
  const current = files.files.find((f) => f.id === currentId);
  const name = current ? `${current.label ? `${current.label} · ` : ""}${current.name}` : info?.filename ?? "…";
  return (
    <header>
      <BackLink back={back} />
      <h1>Painel hexadecimal</h1>
      <span className="hx-fw" ref={wrapRef}>
        <button
          type="button"
          className="hx-file"
          aria-haspopup="dialog"
          aria-expanded={choosing}
          title={`${name} — trocar de arquivo`}
          onClick={() => setChoosing((v) => !v)}
        >
          {name} ▾
        </button>
        {choosing ? (
          <HexFileChooser
            files={files.files}
            loading={files.loading}
            error={files.error}
            currentId={currentId}
            onClose={() => setChoosing(false)}
            onPick={(file) => {
              setChoosing(false);
              if (file.id !== currentId) onEvidence(file.id);
            }}
          />
        ) : null}
      </span>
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
            <span data-testid="hex-coverage-text">{coverageText(cov, info)}</span>
          </>
        ) : (
          <span className="mut">{note ?? (info && !info.index_ready ? "Estrutura em preparação" : "")}</span>
        )}
      </div>
    </header>
  );
}
