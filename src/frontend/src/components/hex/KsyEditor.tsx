import { useEffect, useRef } from "react";

const LINE = 20;
const PADDING = 8;

interface Props {
  value: string;
  onChange: (text: string) => void;
  /** Linha apontada pelo servidor, contada a partir de 1. */
  errorLine: number | null;
  readOnly: boolean;
  onSave: () => void;
}

/** Texto do template com número de linha, na altura do texto: quem rola é a aba. Tab recua dois espaços; Esc e depois Tab sai do campo. */
export default function KsyEditor({ value, onChange, errorLine, readOnly, onSave }: Props) {
  const gutter = useRef<HTMLDivElement>(null);
  const leaving = useRef(false);
  const lines = value.split("\n").length;

  useEffect(() => {
    if (errorLine) gutter.current?.children[errorLine - 1]?.scrollIntoView?.({ block: "center" });
  }, [errorLine]);

  const onKeyDown = (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if ((e.ctrlKey || e.metaKey) && (e.key === "Enter" || e.key.toLowerCase() === "s")) {
      e.preventDefault();
      if (!readOnly) onSave();
      return;
    }
    if (e.key === "Tab" && !e.shiftKey && !leaving.current && !readOnly) {
      e.preventDefault();
      const el = e.currentTarget;
      const at = el.selectionStart;
      el.setRangeText("  ", at, el.selectionEnd, "end");
      onChange(el.value);
    }
    leaving.current = e.key === "Escape";
  };

  return (
    <div className="ksy">
      <div className="ln" ref={gutter} aria-hidden="true">
        {Array.from({ length: lines }, (_, i) => (
          <div key={i} className={errorLine === i + 1 ? "er" : ""}>
            {i + 1}
          </div>
        ))}
      </div>
      <textarea
        wrap="off"
        style={{ height: Math.max(8, lines + 1) * LINE + 2 * PADDING }}
        spellCheck={false}
        autoCapitalize="off"
        aria-label="Texto do template"
        aria-invalid={errorLine != null}
        readOnly={readOnly}
        value={value}
        onChange={(e) => onChange(e.target.value)}
        onKeyDown={onKeyDown}
      />
    </div>
  );
}
