import { useEffect, useMemo, useRef, useState } from "react";
import { groupHexFiles, type HexFile } from "./hexFiles";
import { N } from "./hexFormat";

interface Props {
  files: HexFile[];
  currentId: string | null;
  loading: boolean;
  error: string;
  onPick: (file: HexFile) => void;
  /** Sem `onClose`, o seletor ocupa a tela (nenhum arquivo aberto ainda). */
  onClose?: () => void;
  /** Tipo que aparece primeiro e aberto, por exemplo `documento` vindo do card do grupo. */
  preferType?: string | null;
}

/** Seletor de arquivo do caso: busca, grupos por tipo, rótulo e derivados. Setas, Enter e Esc. */
export default function HexFileChooser({ files, currentId, loading, error, onPick, onClose, preferType }: Props) {
  const [query, setQuery] = useState("");
  const [active, setActive] = useState(0);
  const inputRef = useRef<HTMLInputElement>(null);
  const listRef = useRef<HTMLDivElement>(null);

  const groups = useMemo(() => {
    const out = groupHexFiles(files, query);
    if (!preferType) return out;
    return [...out.filter((g) => g.type === preferType), ...out.filter((g) => g.type !== preferType)];
  }, [files, query, preferType]);
  const flat = useMemo(() => groups.flatMap((g) => g.files), [groups]);

  useEffect(() => {
    inputRef.current?.focus();
  }, []);
  useEffect(() => {
    const current = flat.findIndex((f) => f.id === currentId);
    setActive(query ? 0 : Math.max(0, current));
  }, [query, flat, currentId]);
  useEffect(() => {
    listRef.current?.querySelector<HTMLElement>(`[data-i="${active}"]`)?.scrollIntoView({ block: "nearest" });
  }, [active]);

  const onKey = (e: React.KeyboardEvent) => {
    if (e.key === "ArrowDown") {
      e.preventDefault();
      setActive((i) => Math.min(flat.length - 1, i + 1));
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      setActive((i) => Math.max(0, i - 1));
    } else if (e.key === "Enter") {
      e.preventDefault();
      if (flat[active]) onPick(flat[active]);
    } else if (e.key === "Escape" && onClose) {
      e.preventDefault();
      onClose();
    }
  };

  let index = -1;
  return (
    <div
      className={`hx-chooser${onClose ? " pop" : ""}`}
      role="dialog"
      aria-label="Escolher arquivo do caso"
      onKeyDown={onKey}
    >
      <input
        ref={inputRef}
        type="search"
        placeholder="Buscar por nome, rótulo, grupo ou SHA-256"
        aria-label="Buscar arquivo"
        value={query}
        onChange={(e) => setQuery(e.target.value)}
      />
      <div className="hx-chooser-list" ref={listRef} role="listbox" aria-label="Arquivos do caso">
        {loading ? <p className="mut">Carregando arquivos do caso…</p> : null}
        {error ? <p className="hx-banner err">{error}</p> : null}
        {!loading && !flat.length ? (
          <p className="mut">{files.length ? `Nenhum arquivo corresponde a "${query}".` : "O caso não tem arquivos."}</p>
        ) : null}
        {groups.map((group) => (
          <section key={group.type} aria-label={group.title}>
            <h3>
              {group.title} <span className="mut">({group.files.length})</span>
            </h3>
            {group.files.map((file) => {
              index += 1;
              const i = index;
              return (
                <button
                  type="button"
                  key={file.id}
                  role="option"
                  data-i={i}
                  aria-selected={i === active}
                  className={`${i === active ? "act" : ""}${file.id === currentId ? " cur" : ""}`}
                  onMouseEnter={() => setActive(i)}
                  onClick={() => onPick(file)}
                >
                  <span className="lb">{file.label || "—"}</span>
                  <span className="nm" title={file.name}>
                    {file.name}
                    {file.derived ? (
                      <span className="dv" title={file.parent ? `Derivado de ${file.parent}` : "Derivado"}>
                        derivado{file.parent ? ` de ${file.parent}` : ""}
                      </span>
                    ) : null}
                  </span>
                  <span className="mut gp">{file.group}</span>
                  <span className="mut m">{N(file.size)} B</span>
                  {file.id === currentId ? <span className="mut">aberto</span> : <span />}
                </button>
              );
            })}
          </section>
        ))}
      </div>
    </div>
  );
}
