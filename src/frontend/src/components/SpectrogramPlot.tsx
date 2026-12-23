import {
  forwardRef,
  useCallback,
  useEffect,
  useImperativeHandle,
  useMemo,
  useRef,
  useState,
  type KeyboardEvent as ReactKeyboardEvent,
  type MouseEvent as ReactMouseEvent,
  type WheelEvent as ReactWheelEvent,
} from "react";
import {
  DEFAULT_SPECTROGRAM_COLORSCALE,
  SPECTROGRAM_COLORSCALES,
  colormapLut,
  type SpectrogramColorscale,
} from "@/lib/spectrogramColormaps";
import {
  centerViewOnRange,
  clampView,
  rasterizeDbGrid,
  sampleSpectrogramViewport,
  waveformDrawMode,
  waveformIndexRange,
  waveformPeaks,
  waveformSampleTime,
  zoomTimeWindow,
  type SpectrogramViewWindow,
} from "@/lib/spectrogramRender";
import { SpectrogramTransportBar } from "@/components/SpectrogramToolbar";

export { DEFAULT_SPECTROGRAM_COLORSCALE, SPECTROGRAM_COLORSCALES };
export type { SpectrogramColorscale };

export interface SpectrogramFullData {
  times: Float32Array;
  frequencies: Float32Array;
  magnitudeDb: Float32Array;
  nFreq: number;
  nTime: number;
  sample_rate: number;
  n_fft: number;
  hop_length: number;
  stft_shape: [number, number];
  duration_sec: number;
  hop_adjusted: boolean;
  window_type?: string;
  window_size_percent?: number;
}

export interface SpectrogramSelection {
  t0: number;
  t1: number;
  f0: number;
  f1: number;
}

export type SpectrogramLayoutMode = "spectrogram" | "waveform";

export interface SpectrogramViewState {
  colorscale: SpectrogramColorscale;
  dbMin: number;
  dbMax: number;
  viewT0: number;
  viewT1: number;
  viewF0: number;
  viewF1: number;
  selectionStart: number | null;
  selectionEnd: number | null;
  selectionF0: number | null;
  selectionF1: number | null;
  canvasHeight: number;
  layoutMode: SpectrogramLayoutMode;
  loop: boolean;
  displayInterpolation: "bilinear_when_upsampled";
}

export interface SpectrogramPlotHandle {
  exportPngBlob: () => Promise<Blob>;
  getViewState: () => SpectrogramViewState;
}

interface SpectrogramPlotProps {
  data: SpectrogramFullData;
  audioUrl: string | null;
  colorscale: SpectrogramColorscale;
  dbMin: number;
  dbMax: number;
  height?: number;
}

const WAVE_MINI_H = 88;
const SPEC_MINI_H = 148;
const AXIS_L = 56;
const AXIS_B = 28;
const AXIS_T = 8;
const AXIS_R = 12;
const MIN_PLOT_H = 280;
const MAX_PLOT_H = 1400;
const RESIZE_EDGE = 8;

type DragMode = "select" | "pan" | "resize-s" | "resize-e" | "resize-se";

interface DragState {
  x: number;
  y: number;
  t: number;
  f: number;
  mode: DragMode;
  fromWave: boolean;
  startH: number;
  startW: number;
}

function dataExtents(data: SpectrogramFullData): SpectrogramViewWindow {
  const t0 = data.times.length ? data.times[0] : 0;
  const t1 = data.times.length ? data.times[data.times.length - 1] : data.duration_sec || 1;
  const f0 = data.frequencies.length ? data.frequencies[0] : 0;
  const f1 = data.frequencies.length ? data.frequencies[data.frequencies.length - 1] : data.sample_rate / 2;
  return { t0, t1: Math.max(t1, t0 + 1e-3), f0, f1: Math.max(f1, f0 + 1) };
}

function formatTime(sec: number): string {
  if (!Number.isFinite(sec)) return "0.000";
  return sec.toFixed(3);
}

function normalizeSelection(sel: SpectrogramSelection): SpectrogramSelection {
  return {
    t0: Math.min(sel.t0, sel.t1),
    t1: Math.max(sel.t0, sel.t1),
    f0: Math.min(sel.f0, sel.f1),
    f1: Math.max(sel.f0, sel.f1),
  };
}

function clampPlotHeight(value: number): number {
  return Math.min(MAX_PLOT_H, Math.max(MIN_PLOT_H, Math.round(value)));
}

function isTypingTarget(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false;
  const tag = target.tagName;
  return tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || tag === "BUTTON" || target.isContentEditable;
}

const SpectrogramPlot = forwardRef<SpectrogramPlotHandle, SpectrogramPlotProps>(function SpectrogramPlot(
  { data, audioUrl, colorscale, dbMin, dbMax, height = 560 },
  ref
) {
  const wrapRef = useRef<HTMLDivElement>(null);
  const waveRef = useRef<HTMLCanvasElement>(null);
  const specRef = useRef<HTMLCanvasElement>(null);
  const audioRef = useRef<HTMLAudioElement>(null);
  const dragRef = useRef<DragState | null>(null);
  const playOriginRef = useRef<number | null>(null);
  const selectingRef = useRef(false);
  const dragPlaybackSelectionRef = useRef<SpectrogramSelection | null>(null);

  const extents = useMemo(() => dataExtents(data), [data]);
  const [view, setView] = useState<SpectrogramViewWindow>(extents);
  const [playing, setPlaying] = useState(false);
  const [currentTime, setCurrentTime] = useState(0);
  const [selection, setSelection] = useState<SpectrogramSelection | null>(null);
  const [samples, setSamples] = useState<Float32Array | null>(null);
  const [cssWidth, setCssWidth] = useState(900);
  const [plotHeight, setPlotHeight] = useState(() => clampPlotHeight(height));
  const [plotWidth, setPlotWidth] = useState<number | null>(null);
  const [cursor, setCursor] = useState("crosshair");
  const [layout, setLayout] = useState<SpectrogramLayoutMode>("spectrogram");
  const [loop, setLoop] = useState(false);

  const waveMain = layout === "waveform";
  const waveCssH = waveMain ? Math.max(140, plotHeight - SPEC_MINI_H) : WAVE_MINI_H;
  const specCssH = waveMain ? SPEC_MINI_H : Math.max(140, plotHeight - WAVE_MINI_H);
  const selectionRef = useRef(selection);
  const loopRef = useRef(loop);
  const extentsRef = useRef(extents);
  selectionRef.current = selection;
  loopRef.current = loop;
  extentsRef.current = extents;

  useEffect(() => {
    setView(extents);
    setSelection(null);
    setCurrentTime(0);
    playOriginRef.current = null;
    selectingRef.current = false;
  }, [extents]);

  useEffect(() => {
    const el = wrapRef.current;
    if (!el) return;
    const apply = () => {
      const available = Math.max(320, el.clientWidth);
      setCssWidth(plotWidth == null ? available : Math.min(available, Math.max(320, plotWidth)));
    };
    const ro = new ResizeObserver(apply);
    ro.observe(el);
    apply();
    return () => ro.disconnect();
  }, [plotWidth]);

  useEffect(() => {
    if (!audioUrl) {
      setSamples(null);
      return;
    }
    let cancelled = false;
    const ctx = new AudioContext();
    fetch(audioUrl)
      .then((r) => r.arrayBuffer())
      .then((buf) => ctx.decodeAudioData(buf.slice(0)))
      .then((decoded) => {
        if (cancelled) return;
        const ch0 = decoded.getChannelData(0);
        if (decoded.numberOfChannels > 1) {
          const mix = new Float32Array(ch0.length);
          for (let c = 0; c < decoded.numberOfChannels; c++) {
            const ch = decoded.getChannelData(c);
            for (let i = 0; i < mix.length; i++) mix[i] += ch[i];
          }
          for (let i = 0; i < mix.length; i++) mix[i] /= decoded.numberOfChannels;
          setSamples(mix);
        } else {
          setSamples(new Float32Array(ch0));
        }
      })
      .catch(() => {
        if (!cancelled) setSamples(null);
      })
      .finally(() => {
        void ctx.close();
      });
    return () => {
      cancelled = true;
    };
  }, [audioUrl]);

  const specInnerW = Math.max(1, cssWidth - AXIS_L - AXIS_R);
  const specInnerH = Math.max(1, specCssH - AXIS_T - AXIS_B);

  const draw = useCallback(() => {
    const wave = waveRef.current;
    const spec = specRef.current;
    if (!wave || !spec) return;
    const dpr = window.devicePixelRatio || 1;
    wave.width = Math.floor(cssWidth * dpr);
    wave.height = Math.floor(waveCssH * dpr);
    spec.width = Math.floor(cssWidth * dpr);
    spec.height = Math.floor(specCssH * dpr);
    wave.style.width = `${cssWidth}px`;
    wave.style.height = `${waveCssH}px`;
    spec.style.width = `${cssWidth}px`;
    spec.style.height = `${specCssH}px`;

    const wctx = wave.getContext("2d");
    const sctx = spec.getContext("2d");
    if (!wctx || !sctx) return;
    wctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    sctx.setTransform(dpr, 0, 0, dpr, 0, 0);

    wctx.fillStyle = "#0f172a";
    wctx.fillRect(0, 0, cssWidth, waveCssH);
    const waveW = specInnerW;
    if (samples && samples.length) {
      const dur = Math.max(data.duration_sec || extents.t1, 1e-6);
      const { i0, i1 } = waveformIndexRange(samples.length, dur, view.t0, view.t1);
      const visible = Math.max(1, i1 - i0 + 1);
      const mode = waveformDrawMode(visible, waveW);
      const mid = waveCssH / 2;
      const amp = Math.max(8, mid - 8);
      const xOf = (index: number) =>
        AXIS_L + ((waveformSampleTime(index, samples.length, dur) - view.t0) / (view.t1 - view.t0)) * waveW;
      const yOf = (value: number) => mid - value * amp;
      wctx.save();
      wctx.beginPath();
      wctx.rect(AXIS_L, 0, waveW, waveCssH);
      wctx.clip();
      wctx.strokeStyle = "#7dd3fc";
      wctx.fillStyle = "#7dd3fc";
      wctx.lineJoin = "round";
      wctx.lineCap = "round";
      if (mode === "peaks") {
        const slice0 = Math.max(0, Math.floor((view.t0 / dur) * samples.length));
        const slice1 = Math.min(samples.length, Math.ceil((view.t1 / dur) * samples.length));
        const peaks = waveformPeaks(samples.subarray(slice0, Math.max(slice0 + 1, slice1)), waveW);
        wctx.beginPath();
        for (let x = 0; x < waveW; x++) {
          const px = AXIS_L + x;
          wctx.moveTo(px, yOf(peaks.max[x]));
          wctx.lineTo(px, yOf(peaks.min[x]));
        }
        wctx.stroke();
      } else {
        wctx.lineWidth = mode === "samples" ? 1.6 : 1.25;
        wctx.beginPath();
        for (let i = i0; i <= i1; i++) {
          const x = xOf(i);
          const y = yOf(samples[i]);
          if (i === i0) wctx.moveTo(x, y);
          else wctx.lineTo(x, y);
        }
        wctx.stroke();
        if (mode === "samples") {
          const radius = Math.max(2.2, Math.min(4.2, waveW / visible / 3.2));
          for (let i = i0; i <= i1; i++) {
            const x = xOf(i);
            if (x < AXIS_L - 4 || x > AXIS_L + waveW + 4) continue;
            wctx.beginPath();
            wctx.arc(x, yOf(samples[i]), radius, 0, Math.PI * 2);
            wctx.fill();
          }
        }
      }
      wctx.restore();
    }

    sctx.fillStyle = "#111827";
    sctx.fillRect(0, 0, cssWidth, specCssH);
    const pxW = Math.max(1, Math.floor(specInnerW * dpr));
    const pxH = Math.max(1, Math.floor(specInnerH * dpr));
    const sampled = sampleSpectrogramViewport(
      data.magnitudeDb,
      data.nFreq,
      data.nTime,
      data.times,
      data.frequencies,
      view,
      pxW,
      pxH,
      "display"
    );
    const image = rasterizeDbGrid(sampled, pxW, pxH, colormapLut(colorscale), dbMin, dbMax);
    const tmp = document.createElement("canvas");
    tmp.width = pxW;
    tmp.height = pxH;
    const tctx = tmp.getContext("2d");
    if (tctx) {
      tctx.putImageData(image, 0, 0);
      sctx.drawImage(tmp, AXIS_L, AXIS_T, specInnerW, specInnerH);
    }

    const sel = selection ? normalizeSelection(selection) : null;
    const paintTimeOverlay = (ctx: CanvasRenderingContext2D, top: number, h: number) => {
      if (sel) {
        const x0 = AXIS_L + ((sel.t0 - view.t0) / (view.t1 - view.t0)) * specInnerW;
        const x1 = AXIS_L + ((sel.t1 - view.t0) / (view.t1 - view.t0)) * specInnerW;
        ctx.fillStyle = "rgba(56, 189, 248, 0.22)";
        ctx.fillRect(x0, top, Math.max(1, x1 - x0), h);
      }
      const cx = AXIS_L + ((currentTime - view.t0) / (view.t1 - view.t0)) * specInnerW;
      if (cx >= AXIS_L && cx <= AXIS_L + specInnerW) {
        ctx.strokeStyle = "#f8fafc";
        ctx.lineWidth = 1;
        ctx.beginPath();
        ctx.moveTo(cx, top);
        ctx.lineTo(cx, top + h);
        ctx.stroke();
      }
    };
    paintTimeOverlay(wctx, 0, waveCssH);
    const cx = AXIS_L + ((currentTime - view.t0) / (view.t1 - view.t0)) * specInnerW;
    if (cx >= AXIS_L && cx <= AXIS_L + specInnerW) {
      sctx.strokeStyle = "#f8fafc";
      sctx.lineWidth = 1;
      sctx.beginPath();
      sctx.moveTo(cx, AXIS_T);
      sctx.lineTo(cx, AXIS_T + specInnerH);
      sctx.stroke();
    }

    if (sel) {
      const x0 = AXIS_L + ((sel.t0 - view.t0) / (view.t1 - view.t0)) * specInnerW;
      const x1 = AXIS_L + ((sel.t1 - view.t0) / (view.t1 - view.t0)) * specInnerW;
      const y0 = AXIS_T + ((view.f1 - sel.f1) / (view.f1 - view.f0)) * specInnerH;
      const y1 = AXIS_T + ((view.f1 - sel.f0) / (view.f1 - view.f0)) * specInnerH;
      sctx.fillStyle = "rgba(56, 189, 248, 0.18)";
      sctx.fillRect(x0, y0, Math.max(1, x1 - x0), Math.max(1, y1 - y0));
      sctx.strokeStyle = "rgba(125, 211, 252, 0.95)";
      sctx.lineWidth = 1;
      sctx.strokeRect(x0, y0, Math.max(1, x1 - x0), Math.max(1, y1 - y0));
    }

    sctx.fillStyle = "#e5e7eb";
    sctx.font = "11px Segoe UI, sans-serif";
    sctx.fillText("Hz", 8, 14);
    const ticks = 4;
    for (let i = 0; i <= ticks; i++) {
      const f = view.f1 - ((view.f1 - view.f0) * i) / ticks;
      const y = AXIS_T + (specInnerH * i) / ticks;
      sctx.fillText(f >= 1000 ? `${(f / 1000).toFixed(1)}k` : f.toFixed(0), 8, y + 4);
      const t = view.t0 + ((view.t1 - view.t0) * i) / ticks;
      const x = AXIS_L + (specInnerW * i) / ticks;
      sctx.fillText(formatTime(t), x - 12, AXIS_T + specInnerH + 18);
    }

    const grip = waveMain ? wctx : sctx;
    const gripH = waveMain ? waveCssH : specCssH;
    grip.strokeStyle = "rgba(148, 163, 184, 0.7)";
    grip.beginPath();
    grip.moveTo(cssWidth - 14, gripH - 6);
    grip.lineTo(cssWidth - 6, gripH - 14);
    grip.moveTo(cssWidth - 10, gripH - 6);
    grip.lineTo(cssWidth - 6, gripH - 10);
    grip.stroke();
  }, [
    colorscale,
    cssWidth,
    currentTime,
    data,
    dbMax,
    dbMin,
    extents,
    samples,
    selection,
    specCssH,
    specInnerH,
    specInnerW,
    view,
    waveCssH,
    waveMain,
  ]);

  useEffect(() => {
    draw();
  }, [draw]);

  useEffect(() => {
    const nodes = [waveRef.current, specRef.current];
    const handler = (ev: WheelEvent) => ev.preventDefault();
    nodes.forEach((node) => node?.addEventListener("wheel", handler, { passive: false }));
    return () => nodes.forEach((node) => node?.removeEventListener("wheel", handler));
  }, [layout]);

  useEffect(() => {
    const audio = audioRef.current;
    if (!audio) return;
    let raf = 0;
    const playbackSelection = () => {
      const raw = selectingRef.current ? dragPlaybackSelectionRef.current : selectionRef.current;
      return raw ? normalizeSelection(raw) : null;
    };
    const tick = () => {
      const t = audio.currentTime;
      setCurrentTime(t);
      const bounds = extentsRef.current;
      setView((prev) => {
        if (t >= prev.t0 && t <= prev.t1) return prev;
        const span = prev.t1 - prev.t0;
        const t0 = t - span * 0.15;
        return clampView({ ...prev, t0, t1: t0 + span }, bounds.t0, bounds.t1, bounds.f0, bounds.f1);
      });
      const sel = playbackSelection();
      const end = sel ? sel.t1 : bounds.t1;
      if (!audio.paused && t >= end - 0.02) {
        if (loopRef.current) {
          audio.currentTime = sel ? sel.t0 : bounds.t0;
        } else if (sel) {
          audio.pause();
          audio.currentTime = sel.t1;
          setPlaying(false);
        }
      }
      if (!audio.paused) raf = requestAnimationFrame(tick);
    };
    const onPlay = () => {
      setPlaying(true);
      cancelAnimationFrame(raf);
      raf = requestAnimationFrame(tick);
    };
    const onPause = () => {
      setPlaying(false);
      setCurrentTime(audio.currentTime);
    };
    audio.addEventListener("play", onPlay);
    audio.addEventListener("pause", onPause);
    audio.addEventListener("ended", onPause);
    if (!audio.paused) raf = requestAnimationFrame(tick);
    return () => {
      cancelAnimationFrame(raf);
      audio.removeEventListener("play", onPlay);
      audio.removeEventListener("pause", onPause);
      audio.removeEventListener("ended", onPause);
    };
  }, [audioUrl]);

  const timeFromClientX = (clientX: number, canvas: HTMLCanvasElement) => {
    const rect = canvas.getBoundingClientRect();
    const x = clientX - rect.left;
    const u = Math.min(1, Math.max(0, (x - AXIS_L) / specInnerW));
    return view.t0 + u * (view.t1 - view.t0);
  };

  const freqFromClientY = (clientY: number) => {
    const spec = specRef.current;
    if (!spec) return view.f0;
    const rect = spec.getBoundingClientRect();
    const y = clientY - rect.top;
    const u = Math.min(1, Math.max(0, (y - AXIS_T) / specInnerH));
    return view.f1 - u * (view.f1 - view.f0);
  };

  const bottomCanvas = () => (waveMain ? waveRef.current : specRef.current);

  const resizeModeAt = (clientX: number, clientY: number, canvas: HTMLCanvasElement): DragMode | null => {
    if (canvas !== bottomCanvas()) return null;
    const rect = canvas.getBoundingClientRect();
    const x = clientX - rect.left;
    const y = clientY - rect.top;
    const onS = y >= rect.height - RESIZE_EDGE;
    const onE = x >= rect.width - RESIZE_EDGE;
    if (onS && onE) return "resize-se";
    if (onS) return "resize-s";
    if (onE) return "resize-e";
    return null;
  };

  const seek = (t: number) => {
    const audio = audioRef.current;
    const clamped = Math.min(extents.t1, Math.max(extents.t0, t));
    if (audio) audio.currentTime = clamped;
    setCurrentTime(clamped);
  };

  const startLoopFromSelection = (sel: SpectrogramSelection) => {
    const audio = audioRef.current;
    const next = normalizeSelection(sel);
    seek(next.t0);
    playOriginRef.current = next.t0;
    if (audio) void audio.play();
  };

  const finishDrag = (clientX: number, clientY: number, canvas: HTMLCanvasElement | null) => {
    const drag = dragRef.current;
    dragRef.current = null;
    selectingRef.current = false;
    if (!drag) return;
    if (drag.mode.startsWith("resize")) return;
    if (drag.mode !== "select") return;
    const moved = Math.abs(clientX - drag.x) > 3 || Math.abs(clientY - drag.y) > 3;
    if (!moved) {
      const target = canvas ?? specRef.current;
      if (target) seek(timeFromClientX(clientX, target));
      return;
    }
    const target = (drag.fromWave ? waveRef.current : specRef.current) ?? canvas;
    if (!target) return;
    const next = normalizeSelection({
      t0: drag.t,
      t1: timeFromClientX(clientX, target),
      f0: drag.fromWave ? extents.f0 : drag.f,
      f1: drag.fromWave ? extents.f1 : freqFromClientY(clientY),
    });
    setSelection(next);
    selectionRef.current = next;
    if (loopRef.current) startLoopFromSelection(next);
  };

  useEffect(() => {
    const onMove = (ev: MouseEvent) => {
      const drag = dragRef.current;
      if (!drag) return;
      if (drag.mode === "resize-s" || drag.mode === "resize-se") {
        setPlotHeight(clampPlotHeight(drag.startH + (ev.clientY - drag.y)));
      }
      if (drag.mode === "resize-e" || drag.mode === "resize-se") {
        const wrap = wrapRef.current;
        const available = wrap ? Math.max(320, wrap.clientWidth) : drag.startW;
        setPlotWidth(Math.min(available, Math.max(320, drag.startW + (ev.clientX - drag.x))));
      }
      if (drag.mode === "pan") {
        const dx = ev.clientX - drag.x;
        const dy = ev.clientY - drag.y;
        const dt = (-dx / specInnerW) * (view.t1 - view.t0);
        const df = drag.fromWave ? 0 : (dy / specInnerH) * (view.f1 - view.f0);
        setView((prev) =>
          clampView(
            { t0: prev.t0 + dt, t1: prev.t1 + dt, f0: prev.f0 + df, f1: prev.f1 + df },
            extents.t0,
            extents.t1,
            extents.f0,
            extents.f1
          )
        );
        drag.x = ev.clientX;
        drag.y = ev.clientY;
        return;
      }
      if (drag.mode === "select") {
        const canvas = drag.fromWave ? waveRef.current : specRef.current;
        if (!canvas) return;
        const t = timeFromClientX(ev.clientX, canvas);
        const f = drag.fromWave ? drag.f : freqFromClientY(ev.clientY);
        if (Math.abs(ev.clientX - drag.x) > 3 || Math.abs(ev.clientY - drag.y) > 3) {
          setSelection({
            t0: drag.t,
            t1: t,
            f0: drag.fromWave ? extents.f0 : drag.f,
            f1: drag.fromWave ? extents.f1 : f,
          });
        }
      }
    };
    const onUp = (ev: MouseEvent) => {
      finishDrag(ev.clientX, ev.clientY, specRef.current);
    };
    window.addEventListener("mousemove", onMove);
    window.addEventListener("mouseup", onUp);
    return () => {
      window.removeEventListener("mousemove", onMove);
      window.removeEventListener("mouseup", onUp);
    };
  });

  const onPointerDown = (ev: ReactMouseEvent<HTMLCanvasElement>) => {
    wrapRef.current?.focus();
    const canvas = ev.currentTarget;
    const resize = resizeModeAt(ev.clientX, ev.clientY, canvas);
    const t = timeFromClientX(ev.clientX, canvas);
    const fromWave = canvas === waveRef.current;
    const f = fromWave ? extents.f0 : freqFromClientY(ev.clientY);
    const mode = resize ?? (ev.button === 1 || ev.altKey ? "pan" : "select");
    if (mode === "select") {
      selectingRef.current = true;
      dragPlaybackSelectionRef.current = selectionRef.current;
    }
    dragRef.current = {
      x: ev.clientX,
      y: ev.clientY,
      t,
      f,
      mode,
      fromWave,
      startH: plotHeight,
      startW: cssWidth,
    };
  };

  const onHover = (ev: ReactMouseEvent<HTMLCanvasElement>) => {
    if (dragRef.current) return;
    const mode = resizeModeAt(ev.clientX, ev.clientY, ev.currentTarget);
    if (mode === "resize-se") setCursor("nwse-resize");
    else if (mode === "resize-s") setCursor("ns-resize");
    else if (mode === "resize-e") setCursor("ew-resize");
    else setCursor("crosshair");
  };

  const commandZoomAnchor = () => {
    const sel = selectionRef.current ? normalizeSelection(selectionRef.current) : null;
    if (sel && sel.t1 - sel.t0 > 1e-6) return (sel.t0 + sel.t1) / 2;
    return audioRef.current?.currentTime ?? currentTime;
  };

  const zoomTime = (factor: number, mouseAnchor?: number) => {
    const pivot = mouseAnchor != null;
    const anchor = pivot ? mouseAnchor : commandZoomAnchor();
    const sel = !pivot && selectionRef.current ? normalizeSelection(selectionRef.current) : null;
    setView((prev) => {
      let next = zoomTimeWindow(prev, factor, anchor, pivot ? "pivot" : "center");
      if (sel) next = centerViewOnRange(next, sel.t0, sel.t1, sel.f0, sel.f1);
      return clampView(next, extents.t0, extents.t1, extents.f0, extents.f1);
    });
  };

  const onWheel = (ev: ReactWheelEvent<HTMLCanvasElement>) => {
    ev.preventDefault();
    const canvas = ev.currentTarget;
    const rect = canvas.getBoundingClientRect();
    const factor = ev.deltaY < 0 ? 0.85 : 1.18;
    if (ev.shiftKey) {
      const y = ev.clientY - rect.top;
      const innerH = canvas === specRef.current ? specInnerH : waveCssH;
      const top = canvas === specRef.current ? AXIS_T : 0;
      const u = Math.min(1, Math.max(0, (y - top) / innerH));
      const f = view.f1 - u * (view.f1 - view.f0);
      setView((prev) =>
        clampView(
          {
            ...prev,
            f0: f - (f - prev.f0) * factor,
            f1: f + (prev.f1 - f) * factor,
          },
          extents.t0,
          extents.t1,
          extents.f0,
          extents.f1
        )
      );
      return;
    }
    zoomTime(factor, timeFromClientX(ev.clientX, canvas));
  };

  const togglePlay = () => {
    const audio = audioRef.current;
    if (!audio) return;
    if (audio.paused) {
      const sel = selectionRef.current ? normalizeSelection(selectionRef.current) : null;
      const rangeEnd = sel ? sel.t1 : extents.t1;
      const atEnd = audio.ended || audio.currentTime >= rangeEnd - 0.02;
      if (atEnd) {
        const origin = playOriginRef.current;
        const fallback = sel ? sel.t0 : extents.t0;
        audio.currentTime = origin != null ? origin : fallback;
      } else if (sel && (audio.currentTime < sel.t0 || audio.currentTime >= sel.t1)) {
        audio.currentTime = sel.t0;
      }
      playOriginRef.current = audio.currentTime;
      void audio.play();
    } else {
      audio.pause();
    }
  };

  const stopPlayback = () => {
    const audio = audioRef.current;
    if (audio) audio.pause();
    const sel = selection ? normalizeSelection(selection) : null;
    seek(sel ? sel.t0 : extents.t0);
    setPlaying(false);
  };

  const selectAll = () => {
    const next = { t0: extents.t0, t1: extents.t1, f0: extents.f0, f1: extents.f1 };
    setSelection(next);
    selectionRef.current = next;
    if (loopRef.current) startLoopFromSelection(next);
  };

  const zoomToSelection = () => {
    if (!selection) {
      setView(extents);
      return;
    }
    const sel = normalizeSelection(selection);
    setView(
      clampView(
        { t0: sel.t0, t1: Math.max(sel.t1, sel.t0 + 1e-3), f0: sel.f0, f1: Math.max(sel.f1, sel.f0 + 1) },
        extents.t0,
        extents.t1,
        extents.f0,
        extents.f1
      )
    );
  };

  const nudgeTime = (dir: -1 | 1, extend: boolean) => {
    const step = Math.max(0.01, (view.t1 - view.t0) / 80);
    const next = Math.min(extents.t1, Math.max(extents.t0, currentTime + dir * step));
    if (extend) {
      setSelection((prev) => {
        const base = prev ? normalizeSelection(prev) : { t0: currentTime, t1: currentTime, f0: extents.f0, f1: extents.f1 };
        return { ...base, t1: next };
      });
    }
    seek(next);
  };

  const onKeyDown = (ev: ReactKeyboardEvent<HTMLDivElement>) => {
    if (isTypingTarget(ev.target) || ev.target !== ev.currentTarget) return;
    const key = ev.key;
    const ctrl = ev.ctrlKey || ev.metaKey;
    if (key === " " || key === "Spacebar") {
      ev.preventDefault();
      togglePlay();
    } else if (key === "Escape") {
      ev.preventDefault();
      setSelection(null);
    } else if (key === "Home") {
      ev.preventDefault();
      seek(extents.t0);
    } else if (key === "End") {
      ev.preventDefault();
      seek(extents.t1);
    } else if (key === "ArrowLeft") {
      ev.preventDefault();
      nudgeTime(-1, ev.shiftKey);
    } else if (key === "ArrowRight") {
      ev.preventDefault();
      nudgeTime(1, ev.shiftKey);
    } else if (key === "+" || key === "=") {
      ev.preventDefault();
      zoomTime(0.8);
    } else if (key === "-" || key === "_") {
      ev.preventDefault();
      zoomTime(1.25);
    } else if (key === "0") {
      ev.preventDefault();
      setView(extents);
    } else if (ctrl && (key === "a" || key === "A")) {
      ev.preventDefault();
      selectAll();
    } else if (key === "l" || key === "L") {
      ev.preventDefault();
      setLoop((v) => !v);
    } else if (key === "v" || key === "V") {
      ev.preventDefault();
      setLayout((v) => (v === "spectrogram" ? "waveform" : "spectrogram"));
    } else if (key === "s" || key === "S") {
      ev.preventDefault();
      stopPlayback();
    } else if (key === "z" || key === "Z") {
      ev.preventDefault();
      zoomToSelection();
    }
  };

  useImperativeHandle(ref, () => ({
    getViewState() {
      const sel = selection ? normalizeSelection(selection) : null;
      return {
        colorscale,
        dbMin,
        dbMax,
        viewT0: view.t0,
        viewT1: view.t1,
        viewF0: view.f0,
        viewF1: view.f1,
        selectionStart: sel ? sel.t0 : null,
        selectionEnd: sel ? sel.t1 : null,
        selectionF0: sel ? sel.f0 : null,
        selectionF1: sel ? sel.f1 : null,
        canvasHeight: plotHeight,
        layoutMode: layout,
        loop,
        displayInterpolation: "bilinear_when_upsampled",
      };
    },
    async exportPngBlob() {
      const wave = waveRef.current;
      const spec = specRef.current;
      if (!wave || !spec) throw new Error("Grafico nao pronto para exportacao");
      const out = document.createElement("canvas");
      out.width = Math.max(wave.width, spec.width);
      out.height = wave.height + spec.height;
      const ctx = out.getContext("2d");
      if (!ctx) throw new Error("Canvas indisponivel");
      ctx.fillStyle = "#0b1220";
      ctx.fillRect(0, 0, out.width, out.height);
      if (waveMain) {
        ctx.drawImage(spec, 0, 0);
        ctx.drawImage(wave, 0, spec.height);
      } else {
        ctx.drawImage(wave, 0, 0);
        ctx.drawImage(spec, 0, wave.height);
      }
      const blob = await new Promise<Blob | null>((resolve) => out.toBlob(resolve, "image/png"));
      if (!blob) throw new Error("Falha ao exportar PNG");
      return blob;
    },
  }));

  const waveCanvas = (
    <canvas
      key="wave"
      ref={waveRef}
      onMouseDown={onPointerDown}
      onMouseMove={onHover}
      onWheel={onWheel}
      style={{
        display: "block",
        width: cssWidth,
        cursor,
        borderRadius: waveMain ? "0 0 8px 8px" : "8px 8px 0 0",
      }}
    />
  );
  const specCanvas = (
    <canvas
      key="spec"
      ref={specRef}
      onMouseDown={onPointerDown}
      onMouseMove={onHover}
      onWheel={onWheel}
      style={{
        display: "block",
        width: cssWidth,
        cursor,
        border: "1px solid #e5e7eb",
        borderTop: waveMain ? "1px solid #e5e7eb" : "none",
        borderRadius: waveMain ? "8px 8px 0 0" : "0 0 8px 8px",
        background: "#111827",
      }}
    />
  );

  return (
    <div
      ref={wrapRef}
      tabIndex={0}
      onKeyDown={onKeyDown}
      style={{ width: "100%", outline: "none" }}
    >
      <div style={{ display: "flex", gap: 10, flexWrap: "wrap", alignItems: "center", marginBottom: 8 }}>
        <SpectrogramTransportBar
          audioReady={!!audioUrl}
          playing={playing}
          loop={loop}
          hasSelection={!!selection}
          waveMain={waveMain}
          onSeekStart={() => seek(extents.t0)}
          onTogglePlay={togglePlay}
          onStop={stopPlayback}
          onSeekEnd={() => seek(extents.t1)}
          onToggleLoop={() => setLoop((v) => !v)}
          onZoomIn={() => zoomTime(0.8)}
          onZoomOut={() => zoomTime(1.25)}
          onOverview={() => {
            setView(extents);
            setSelection(null);
            setPlotHeight(clampPlotHeight(height));
            setPlotWidth(null);
          }}
          onZoomSelection={zoomToSelection}
          onClearSelection={() => setSelection(null)}
          onToggleLayout={() => setLayout((v) => (v === "spectrogram" ? "waveform" : "spectrogram"))}
        />
        <span style={{ fontSize: "0.8rem", color: "#4b5563" }}>
          {formatTime(currentTime)} s · FFT {data.n_fft} · SR {data.sample_rate} Hz · grade {data.nFreq}×
          {data.nTime}
          {data.hop_adjusted ? " · hop ajustado" : ""}
        </span>
      </div>
      <p style={{ fontSize: "0.75rem", color: "#6b7280", margin: "0 0 8px" }}>
        Clique no visualizador para ativar os atalhos: Espaço reproduz/pausa, S para, Home/End vão ao início/fim,
        setas movem o cursor, Shift+setas estendem a seleção, Ctrl+A seleciona tudo, +/- zoom, 0 visão geral, Z
        enquadra a seleção, L loop, V troca oscilograma/espectrograma, Esc limpa a seleção. Arraste para
        selecionar tempo e frequência; a interpolação suaviza só a exibição.
      </p>
      {audioUrl && <audio ref={audioRef} src={audioUrl} preload="auto" />}
      <div style={{ width: cssWidth, maxWidth: "100%" }}>
        {waveMain ? (
          <>
            {specCanvas}
            {waveCanvas}
          </>
        ) : (
          <>
            {waveCanvas}
            {specCanvas}
          </>
        )}
      </div>
    </div>
  );
});

export default SpectrogramPlot;
