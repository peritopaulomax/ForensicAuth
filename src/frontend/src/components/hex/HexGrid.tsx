import { useEffect, useRef, useState } from "react";
import type { OverlayField } from "./hexApi";
import type { ByteCache, OverlayCache } from "./hexData";
import { classColor, clamp, fieldColor, hx, offsetDigits, statusColor } from "./hexFormat";

export const RH = 24;

export type ColorMode = "fld" | "st" | "cls" | "no";

export interface Mark {
  a: number;
  b: number;
}

interface Props {
  size: number;
  cols: number;
  topRow: number;
  onTopRow: (row: number) => void;
  onRowsVisible: (rows: number) => void;
  bytes: ByteCache;
  overlay: OverlayCache | null;
  version: number;
  sel: [number, number];
  /** Byte em que a seleção atual começou (não necessariamente o menor). */
  anchor: () => number;
  nodeRanges: [number, number][];
  hasHit: (offset: number) => boolean;
  marks: Mark[];
  hv: number;
  colorMode: ColorMode;
  onSelect: (a: number, b: number, opts: { extend?: boolean; live?: boolean; scroll?: boolean }) => void;
  onDragEnd: () => void;
  onPickField: (field: OverlayField) => void;
  /** Campos de template aplicado: têm precedência sobre o leitor. */
  templateAt?: (offset: number) => OverlayField | null;
  children?: React.ReactNode;
}

function inRanges(offset: number, ranges: [number, number][]) {
  for (const [start, length] of ranges) if (offset >= start && offset < start + length) return true;
  return false;
}

export default function HexGrid(props: Props) {
  const {
    size,
    cols,
    topRow,
    onTopRow,
    onRowsVisible,
    bytes,
    overlay,
    sel,
    anchor: anchorOf,
    nodeRanges,
    hasHit,
    marks,
    hv,
    colorMode,
    onSelect,
    onDragEnd,
    onPickField,
  } = props;
  const gridRef = useRef<HTMLDivElement>(null);
  const barRef = useRef<HTMLDivElement>(null);
  const [height, setHeight] = useState(400);
  const [tip, setTip] = useState<{ x: number; y: number; field: OverlayField; offset: number } | null>(null);
  const drag = useRef<{ anchor: number; start: number; last: number } | null>(null);
  const wheelRest = useRef(0);
  const totalRows = Math.max(1, Math.ceil(size / cols));
  const visible = Math.max(1, Math.floor(height / RH));
  const maxTop = Math.max(0, totalRows - visible);
  const digits = offsetDigits(size);

  useEffect(() => {
    const el = gridRef.current;
    if (!el) return;
    const ro = new ResizeObserver(() => setHeight(el.clientHeight));
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  useEffect(() => onRowsVisible(visible), [visible, onRowsVisible]);

  useEffect(() => {
    const start = topRow * cols;
    const end = Math.min(size, (topRow + visible + 1) * cols);
    void bytes.ensure(start, end).catch(() => undefined);
    void overlay?.ensure(start, end).catch(() => undefined);
  }, [topRow, visible, cols, size, bytes, overlay]);

  // Roda do mouse rola a grade localmente, em linhas inteiras.
  useEffect(() => {
    const el = gridRef.current;
    if (!el) return;
    const onWheel = (e: WheelEvent) => {
      if (e.ctrlKey || Math.abs(e.deltaX) > Math.abs(e.deltaY)) return;
      e.preventDefault();
      const px = e.deltaMode === 1 ? e.deltaY * RH : e.deltaMode === 2 ? e.deltaY * height : e.deltaY;
      wheelRest.current += px;
      const rows = Math.trunc(wheelRest.current / RH);
      if (rows) {
        wheelRest.current -= rows * RH;
        onTopRow(clamp(topRow + rows, 0, maxTop));
      }
    };
    el.addEventListener("wheel", onWheel, { passive: false });
    return () => el.removeEventListener("wheel", onWheel);
  }, [topRow, maxTop, height, onTopRow]);

  const offsetAt = (target: EventTarget | null): number | null => {
    const raw = (target as HTMLElement | null)?.dataset?.o;
    return raw == null ? null : Number(raw);
  };

  useEffect(() => {
    const move = (e: PointerEvent) => {
      if (!drag.current) return;
      const o = offsetAt(document.elementFromPoint(e.clientX, e.clientY));
      if (o == null || o === drag.current.last) return;
      drag.current.last = o;
      onSelect(drag.current.anchor, o, { extend: true, live: true, scroll: false });
    };
    const up = () => {
      if (!drag.current) return;
      const moved = drag.current.last !== drag.current.start;
      drag.current = null;
      if (moved) onDragEnd();
    };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up);
    return () => {
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", up);
    };
  }, [onSelect, onDragEnd]);

  // Barra proporcional: posição sempre em linha inteira, serve para 5 GB.
  const track = Math.max(1, height);
  const thumb = Math.max(24, Math.min(track, (track * visible) / totalRows));
  const thumbTop = maxTop ? ((track - thumb) * topRow) / maxTop : 0;
  const barDrag = useRef<{ y: number; top: number } | null>(null);
  const onBarDown = (e: React.PointerEvent<HTMLDivElement>) => {
    const bar = barRef.current;
    if (!bar) return;
    bar.setPointerCapture(e.pointerId);
    const rect = bar.getBoundingClientRect();
    const y = e.clientY - rect.top;
    if (y < thumbTop || y > thumbTop + thumb) {
      const page = Math.max(1, visible - 1);
      onTopRow(clamp(topRow + (y < thumbTop ? -page : page), 0, maxTop));
      return;
    }
    barDrag.current = { y: e.clientY, top: thumbTop };
  };
  const onBarMove = (e: React.PointerEvent<HTMLDivElement>) => {
    if (!barDrag.current) return;
    const next = barDrag.current.top + (e.clientY - barDrag.current.y);
    const ratio = track - thumb > 0 ? clamp(next / (track - thumb), 0, 1) : 0;
    onTopRow(Math.round(ratio * maxTop));
  };

  const [selA, selB] = sel;
  const rows: React.ReactNode[] = [];
  for (let r = topRow; r < Math.min(totalRows, topRow + visible + 1); r++) {
    const base = r * cols;
    const hexCells: React.ReactNode[] = [];
    const textCells: React.ReactNode[] = [];
    for (let i = 0; i < cols; i++) {
      const o = base + i;
      const x8 = i && i % 8 === 0 ? " x8" : "";
      if (o >= size) {
        hexCells.push(
          <i key={i} className={x8.trim()}>
            {" "}
          </i>,
        );
        continue;
      }
      const b = bytes.byte(o);
      const field = props.templateAt?.(o) ?? overlay?.fieldAt(o) ?? null;
      const cls: string[] = [];
      if (o >= selA && o <= selB) cls.push("sl");
      else if (nodeRanges.length && inRanges(o, nodeRanges)) cls.push("f");
      if (hasHit(o)) cls.push("hit");
      if (b !== undefined && b === hv) cls.push("hv");
      if (marks.some((m) => o >= m.a && o <= m.b)) cls.push("mkd");
      if (field && field.ranges.some(([s]) => s === o)) cls.push("e");
      const unknown = field ? field.status === "unknown" || field.status === "unreferenced" : !!overlay?.loaded(o);
      if (unknown) cls.push("unk");
      if (field?.status === "invalid") cls.push("bad");
      if (b === undefined) cls.push("ld");
      let bg = "";
      if (colorMode === "cls") bg = b === undefined ? "" : classColor(b);
      else if (colorMode !== "no") {
        if (!field) bg = overlay?.loaded(o) ? "var(--c-unk)" : "";
        else if (colorMode === "st") bg = statusColor(field.status);
        else bg = fieldColor(field.category, field.status, field.unit?.index);
      }
      const style = bg ? { backgroundColor: bg } : undefined;
      const k = cls.join(" ");
      hexCells.push(
        <i key={i} data-o={o} className={k + x8} style={style}>
          {b === undefined ? "··" : hx(b, 2)}
        </i>,
      );
      textCells.push(
        <u key={i} data-o={o} className={k} style={style}>
          {b === undefined ? " " : b > 31 && b < 127 ? String.fromCharCode(b) : "·"}
        </u>,
      );
    }
    rows.push(
      <div className="row" key={r} style={{ top: (r - topRow) * RH }}>
        <span className="off" style={{ width: digits * 8.2 + 16 }}>
          {hx(base, digits)}
        </span>
        <span>{hexCells}</span>
        <span className="asc">{textCells}</span>
      </div>,
    );
  }

  return (
    <>
      <div className="row hx-hd" aria-hidden="true">
        <span className="off" style={{ width: digits * 8.2 + 16 }}>
          Posição
        </span>
        <span>
          {Array.from({ length: cols }, (_, i) => (
            <i key={i} className={i && i % 8 === 0 ? "x8" : ""}>
              {hx(i, 2)}
            </i>
          ))}
        </span>
        <span className="asc">Texto</span>
      </div>
      <div className="hx-hexw">
        <div
          className="hx-grid"
          ref={gridRef}
          tabIndex={0}
          aria-label="Bytes do arquivo"
          onPointerDown={(e) => {
            const o = offsetAt(e.target);
            if (o == null || e.button) return;
            e.preventDefault();
            (e.currentTarget as HTMLDivElement).focus({ preventScroll: true });
            const anchor = e.shiftKey ? anchorOf() : o;
            drag.current = { anchor, start: o, last: o };
            onSelect(anchor, o, { extend: e.shiftKey, scroll: false });
          }}
          onDoubleClick={(e) => {
            const o = offsetAt(e.target);
            const field = o != null ? props.templateAt?.(o) ?? overlay?.fieldAt(o) : null;
            if (field) onPickField(field);
          }}
          onMouseMove={(e) => {
            const o = offsetAt(e.target);
            const field = o != null && !drag.current ? props.templateAt?.(o) ?? overlay?.fieldAt(o) ?? null : null;
            setTip(field && o != null ? { x: e.clientX, y: e.clientY, field, offset: o } : null);
          }}
          onMouseLeave={() => setTip(null)}
        >
          <div style={{ position: "relative", height: "100%", minWidth: 130 + cols * 34.4 + (cols / 8) * 7 + digits * 8 }}>
            {rows}
          </div>
        </div>
        <div
          className="hx-vbar"
          ref={barRef}
          role="scrollbar"
          aria-orientation="vertical"
          aria-valuemin={0}
          aria-valuemax={maxTop}
          aria-valuenow={topRow}
          aria-label="Posição na grade"
          onPointerDown={onBarDown}
          onPointerMove={onBarMove}
          onPointerUp={() => (barDrag.current = null)}
        >
          <span style={{ top: thumbTop, height: thumb }} />
        </div>
        {props.children}
      </div>
      {tip ? (
        <div
          className="hx-tip"
          style={{
            left: Math.min(tip.x + 14, window.innerWidth - 310),
            top: tip.y + 58 > window.innerHeight ? tip.y - 56 : tip.y + 18,
          }}
        >
          <b>{tip.field.name}</b>
          {tip.field.display ? `: ${tip.field.display.slice(0, 70)}` : ""}
          {tip.field.status === "unknown" || tip.field.status === "unreferenced" ? " (não identificado)" : ""}
          <br />
          {tip.field.path
            .slice(1, -1)
            .map((p) => p.name)
            .join(" › ")}
          {" · "}
          {hx(tip.offset, 5)}
        </div>
      ) : null}
    </>
  );
}
