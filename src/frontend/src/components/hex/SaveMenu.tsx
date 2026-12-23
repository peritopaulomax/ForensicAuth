import { useEffect, useRef, useState } from "react";
import type { ExportRequest } from "./hexApi";

export interface SaveItem {
  label: string;
  hint?: string;
  /** Nulo: opção indisponível agora. */
  request: ExportRequest | null;
}

/** "Salvar em derivados": a única saída do painel que grava no caso, com registro na custódia. */
export default function SaveMenu({ items, busy, readOnly, onSave }: { items: SaveItem[]; busy: boolean; readOnly: boolean; onSave: (request: ExportRequest) => void }) {
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const close = (e: Event) => {
      if (e instanceof KeyboardEvent ? e.key === "Escape" : !ref.current?.contains(e.target as Node)) setOpen(false);
    };
    window.addEventListener("pointerdown", close);
    window.addEventListener("keydown", close);
    return () => {
      window.removeEventListener("pointerdown", close);
      window.removeEventListener("keydown", close);
    };
  }, [open]);
  return (
    <div className="hx-save" ref={ref}>
      <button
        type="button"
        className="b pri"
        aria-haspopup="menu"
        aria-expanded={open}
        disabled={busy || readOnly}
        title={readOnly ? "Caso fechado: não grava" : "Grava no caso e registra na custódia"}
        onClick={() => setOpen((v) => !v)}
      >
        {busy ? "Salvando…" : "Salvar em derivados ▾"}
      </button>
      {open ? (
        <div role="menu" className="mn">
          {items.map((item) => (
            <button
              key={item.label}
              type="button"
              role="menuitem"
              disabled={!item.request}
              onClick={() => {
                setOpen(false);
                if (item.request) onSave(item.request);
              }}
            >
              {item.label}
              {item.hint ? <span>{item.hint}</span> : null}
            </button>
          ))}
        </div>
      ) : null}
    </div>
  );
}
