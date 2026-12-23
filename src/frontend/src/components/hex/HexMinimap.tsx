import { useEffect, useRef } from "react";
import { clamp } from "./hexFormat";

export interface MapBlock {
  start: number;
  length: number;
  color: string;
}

interface Props {
  size: number;
  cols: number;
  topRow: number;
  visibleRows: number;
  cur: number;
  structure: MapBlock[];
  entropy: { values: number[]; block: number } | null;
  findings: [number, number][];
  hits: [number, number][];
  marks: [number, number][];
  onJump: (offset: number) => void;
}

/** Mapa do arquivo: estrutura, entropia, achados, ocorrências e janela visível. */
export default function HexMinimap({ size, cols, topRow, visibleRows, cur, structure, entropy, findings, hits, marks, onJump }: Props) {
  const ref = useRef<HTMLCanvasElement>(null);
  const down = useRef(false);

  useEffect(() => {
    const c = ref.current;
    if (!c || !c.clientHeight || size <= 0) return;
    const w = c.clientWidth;
    const h = c.clientHeight;
    const ratio = window.devicePixelRatio || 1;
    c.width = w * ratio;
    c.height = h * ratio;
    const x = c.getContext("2d");
    if (!x) return;
    x.scale(ratio, ratio);
    const css = getComputedStyle(c);
    const col = (name: string) => {
      const value = name.startsWith("var(") ? name.slice(4, -1) : name;
      return value.startsWith("--") ? css.getPropertyValue(value).trim() || "#999" : value;
    };
    const y = (o: number) => (o / size) * h;
    x.fillStyle = col("--pn");
    x.fillRect(0, 0, w, h);
    for (const block of structure) {
      x.fillStyle = col(block.color);
      x.fillRect(4, y(block.start), 34, Math.max(1.5, y(block.length)));
    }
    if (entropy) {
      x.fillStyle = col("--ac");
      x.globalAlpha = 0.65;
      entropy.values.forEach((e, i) => {
        x.fillRect(42, y(i * entropy.block), (e / 8) * 30, Math.max(1, y(entropy.block) + 0.4));
      });
      x.globalAlpha = 1;
    }
    x.fillStyle = col("--red");
    for (const [start, length] of findings) x.fillRect(78, y(start), 9, Math.max(4, y(length)));
    x.fillStyle = col("--amb");
    for (const [start] of hits.slice(0, 2000)) x.fillRect(73, y(start), 4, 2);
    for (const [a, b] of marks) x.fillRect(0, y(a), 4, Math.max(4, y(b - a)));
    const top = topRow * cols;
    const span = visibleRows * cols;
    x.strokeStyle = col("--sel");
    x.lineWidth = 2;
    x.strokeRect(1, y(top) + 1, w - 2, Math.max(8, y(span) - 2));
    x.fillStyle = col("--sel");
    x.fillRect(0, y(cur) - 1, w, 2);
  });

  const jump = (e: React.PointerEvent<HTMLCanvasElement>) => {
    const rect = e.currentTarget.getBoundingClientRect();
    onJump(Math.floor(clamp((e.clientY - rect.top) / rect.height, 0, 1) * Math.max(0, size - 1)));
  };

  return (
    <canvas
      ref={ref}
      className="hx-mm"
      aria-label="Mapa do arquivo"
      onPointerDown={(e) => {
        down.current = true;
        e.currentTarget.setPointerCapture(e.pointerId);
        jump(e);
      }}
      onPointerMove={(e) => down.current && jump(e)}
      onPointerUp={() => (down.current = false)}
    />
  );
}
