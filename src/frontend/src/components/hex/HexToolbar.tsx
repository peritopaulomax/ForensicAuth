import type { RefObject } from "react";
import type { ColorMode } from "./HexGrid";

export type SearchMode = "hex" | "txt" | "num" | "fld";

const PLACEHOLDER: Record<SearchMode, string> = {
  hex: "4F 67 67 ??",
  txt: "texto",
  num: "312",
  fld: "nome ou valor",
};

interface Props {
  goRef: RefObject<HTMLInputElement>;
  searchRef: RefObject<HTMLInputElement>;
  canBack: boolean;
  canForward: boolean;
  onBack: () => void;
  onForward: () => void;
  onGo: (text: string) => void;
  searchMode: SearchMode;
  onSearchMode: (mode: SearchMode) => void;
  query: string;
  onQuery: (text: string) => void;
  onSearch: () => void;
  onStep: (delta: number) => void;
  hitText: string;
  searching: { progress: number } | null;
  onCancelSearch: () => void;
  colorMode: ColorMode;
  onColorMode: (mode: ColorMode) => void;
  cols: number;
  onCols: (cols: number) => void;
  templateLabel: string;
  templates: { id: string; label: string }[];
  templateId: string | null;
  onTemplate: (id: string | null) => void;
  onCreateField: () => void;
  onMark: () => void;
  onProof: () => void;
  onCopyRef: () => void;
  readOnlyCase: boolean;
}

const Icon = ({ d }: { d: string }) => (
  <svg width="15" height="15" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.6" aria-hidden="true">
    <path d={d} />
  </svg>
);

export default function HexToolbar(p: Props) {
  return (
    <div className="hx-bar">
      <div className="g">
        <button type="button" className="b" title="Voltar (Alt+←)" aria-label="Voltar" disabled={!p.canBack} onClick={p.onBack}>
          ←
        </button>
        <button type="button" className="b" title="Avançar (Alt+→)" aria-label="Avançar" disabled={!p.canForward} onClick={p.onForward}>
          →
        </button>
        <input
          ref={p.goRef}
          className="hx-go"
          placeholder="Ir para (Ctrl+G)"
          title="0x1A0, 416, 50%, +16, -16, fim-1, 7,5s"
          aria-label="Ir para"
          onKeyDown={(e) => {
            if (e.key === "Enter") p.onGo((e.target as HTMLInputElement).value);
          }}
        />
      </div>
      <div className="g">
        <select aria-label="Tipo de busca" value={p.searchMode} onChange={(e) => p.onSearchMode(e.target.value as SearchMode)}>
          <option value="hex">Bytes</option>
          <option value="txt">Texto</option>
          <option value="num">Número</option>
          <option value="fld">Campo</option>
        </select>
        <input
          ref={p.searchRef}
          className="hx-q"
          placeholder={PLACEHOLDER[p.searchMode]}
          aria-label="Buscar"
          value={p.query}
          onChange={(e) => p.onQuery(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter") p.onSearch();
          }}
        />
        <button type="button" className="b" title="Anterior (Shift+F3)" aria-label="Ocorrência anterior" onClick={() => p.onStep(-1)}>
          ↑
        </button>
        <button type="button" className="b" title="Próxima (F3)" aria-label="Próxima ocorrência" onClick={() => p.onStep(1)}>
          ↓
        </button>
        {p.searching ? (
          <span className="hx-hc mut">
            Buscando {Math.round(p.searching.progress * 100)}%{" "}
            <button type="button" className="b" style={{ height: 24 }} onClick={p.onCancelSearch}>
              Cancelar
            </button>
          </span>
        ) : (
          <span className="hx-hc mut">{p.hitText}</span>
        )}
      </div>
      <div className="g">
        <label className="mut" htmlFor="hx-cm">
          Cor
        </label>
        <select id="hx-cm" value={p.colorMode} onChange={(e) => p.onColorMode(e.target.value as ColorMode)}>
          <option value="fld">por campo</option>
          <option value="st">por situação</option>
          <option value="cls">por classe de byte</option>
          <option value="no">sem cor</option>
        </select>
        <label className="mut" htmlFor="hx-cols">
          Colunas
        </label>
        <select id="hx-cols" value={p.cols} onChange={(e) => p.onCols(Number(e.target.value))}>
          {[8, 16, 24, 32].map((n) => (
            <option key={n} value={n}>
              {n}
            </option>
          ))}
        </select>
      </div>
      <div className="g">
        <label className="mut" htmlFor="hx-tp">
          Template
        </label>
        <select
          id="hx-tp"
          style={{ maxWidth: 230 }}
          value={p.templateId ?? "auto"}
          onChange={(e) => p.onTemplate(e.target.value === "auto" ? null : e.target.value)}
        >
          <option value="auto">{p.templateLabel}</option>
          {p.templates.map((t) => (
            <option key={t.id} value={t.id}>
              {t.label}
            </option>
          ))}
        </select>
        <button type="button" className="b pri" onClick={p.onCreateField}>
          <Icon d="M8 3v10M3 8h10" /> Criar campo da seleção
        </button>
      </div>
      <div className="g">
        <button type="button" className="b" title={p.readOnlyCase ? "Caso fechado: não grava" : "Tecla B"} onClick={p.onMark} disabled={p.readOnlyCase}>
          <Icon d="M4 2h8v12l-4-3-4 3z" /> Marcar trecho
        </button>
        <button type="button" className="b" onClick={p.onProof} disabled={p.readOnlyCase} title={p.readOnlyCase ? "Caso fechado: não grava" : undefined}>
          <Icon d="M2 3h12v10H2zM5 6h6M5 9h4" /> Quadro de prova
        </button>
        <button type="button" className="b" title="Tecla C" onClick={p.onCopyRef}>
          <Icon d="M5 5h8v9H5zM3 11V2h7" /> Copiar referência
        </button>
      </div>
    </div>
  );
}
