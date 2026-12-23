/** Pooling da viewport e rasterizacao do espectrograma. */

export interface SpectrogramViewWindow {
  t0: number;
  t1: number;
  f0: number;
  f1: number;
}

export function clampView(
  view: SpectrogramViewWindow,
  tMin: number,
  tMax: number,
  fMin: number,
  fMax: number
): SpectrogramViewWindow {
  let { t0, t1, f0, f1 } = view;
  if (t1 < t0) [t0, t1] = [t1, t0];
  if (f1 < f0) [f0, f1] = [f1, f0];
  const minDt = 5e-5;
  const minDf = Math.max((fMax - fMin) * 0.002, 1);
  if (t1 - t0 < minDt) {
    const mid = (t0 + t1) / 2;
    t0 = mid - minDt / 2;
    t1 = mid + minDt / 2;
  }
  if (f1 - f0 < minDf) {
    const mid = (f0 + f1) / 2;
    f0 = mid - minDf / 2;
    f1 = mid + minDf / 2;
  }
  if (t0 < tMin) {
    t1 += tMin - t0;
    t0 = tMin;
  }
  if (t1 > tMax) {
    t0 -= t1 - tMax;
    t1 = tMax;
  }
  if (f0 < fMin) {
    f1 += fMin - f0;
    f0 = fMin;
  }
  if (f1 > fMax) {
    f0 -= f1 - fMax;
    f1 = fMax;
  }
  return {
    t0: Math.max(tMin, t0),
    t1: Math.min(tMax, t1),
    f0: Math.max(fMin, f0),
    f1: Math.min(fMax, f1),
  };
}

export function lowerBound(values: Float32Array, target: number): number {
  let lo = 0;
  let hi = values.length;
  while (lo < hi) {
    const mid = (lo + hi) >> 1;
    if (values[mid] < target) lo = mid + 1;
    else hi = mid;
  }
  return lo;
}

function magAt(magnitudeDb: Float32Array, nTime: number, row: number, col: number): number {
  return magnitudeDb[row * nTime + col];
}

function locateAxis(values: Float32Array, target: number): { i0: number; i1: number; u: number } {
  if (values.length === 0) return { i0: 0, i1: 0, u: 0 };
  if (values.length === 1 || target <= values[0]) return { i0: 0, i1: 0, u: 0 };
  const last = values.length - 1;
  if (target >= values[last]) return { i0: last, i1: last, u: 0 };
  const i1 = Math.min(last, Math.max(1, lowerBound(values, target)));
  const i0 = i1 - 1;
  const span = values[i1] - values[i0];
  const u = span > 0 ? (target - values[i0]) / span : 0;
  return { i0, i1, u: Math.min(1, Math.max(0, u)) };
}

export function bilinearSample(
  magnitudeDb: Float32Array,
  nFreq: number,
  nTime: number,
  times: Float32Array,
  frequencies: Float32Array,
  t: number,
  f: number
): number {
  if (nFreq <= 0 || nTime <= 0) return -120;
  const tx = locateAxis(times, t);
  const fy = locateAxis(frequencies, f);
  const v00 = magAt(magnitudeDb, nTime, fy.i0, tx.i0);
  const v10 = magAt(magnitudeDb, nTime, fy.i0, tx.i1);
  const v01 = magAt(magnitudeDb, nTime, fy.i1, tx.i0);
  const v11 = magAt(magnitudeDb, nTime, fy.i1, tx.i1);
  const a = v00 + (v10 - v00) * tx.u;
  const b = v01 + (v11 - v01) * tx.u;
  return a + (b - a) * fy.u;
}

function maxInBinRange(
  magnitudeDb: Float32Array,
  nTime: number,
  r0: number,
  r1: number,
  c0: number,
  c1: number
): number {
  let peak = -Infinity;
  for (let r = r0; r < r1; r++) {
    const rowOff = r * nTime;
    for (let c = c0; c < c1; c++) {
      const v = magnitudeDb[rowOff + c];
      if (v > peak) peak = v;
    }
  }
  return Number.isFinite(peak) ? peak : -120;
}

export function maxPoolViewport(
  magnitudeDb: Float32Array,
  nFreq: number,
  nTime: number,
  times: Float32Array,
  frequencies: Float32Array,
  view: SpectrogramViewWindow,
  width: number,
  height: number
): Float32Array {
  return sampleSpectrogramViewport(
    magnitudeDb,
    nFreq,
    nTime,
    times,
    frequencies,
    view,
    width,
    height,
    "max"
  );
}

/**
 * Rasteriza a viewport. Com `display`, interpola bilinearmente quando o pixel
 * cobre menos de um bin (zoom ou FFT grande com poucas janelas) e faz max-pool
 * quando ha varios bins por pixel, para nao perder picos na visao geral.
 */
export function sampleSpectrogramViewport(
  magnitudeDb: Float32Array,
  nFreq: number,
  nTime: number,
  times: Float32Array,
  frequencies: Float32Array,
  view: SpectrogramViewWindow,
  width: number,
  height: number,
  mode: "max" | "display" = "display"
): Float32Array {
  const out = new Float32Array(Math.max(1, width) * Math.max(1, height));
  if (nFreq <= 0 || nTime <= 0 || width <= 0 || height <= 0) return out;

  const tStart = lowerBound(times, view.t0);
  const tEnd = Math.min(nTime, Math.max(tStart + 1, lowerBound(times, view.t1) + 1));
  const fStart = lowerBound(frequencies, view.f0);
  const fEnd = Math.min(nFreq, Math.max(fStart + 1, lowerBound(frequencies, view.f1) + 1));
  const tSpan = Math.max(1, tEnd - tStart);
  const fSpan = Math.max(1, fEnd - fStart);
  const dt = (view.t1 - view.t0) / width;
  const df = (view.f1 - view.f0) / height;

  for (let x = 0; x < width; x++) {
    const c0 = tStart + Math.floor((x * tSpan) / width);
    const c1 = tStart + Math.max(c0 - tStart + 1, Math.floor(((x + 1) * tSpan) / width));
    const t = view.t0 + (x + 0.5) * dt;
    for (let y = 0; y < height; y++) {
      const rowFromTop = y;
      const fHi = fEnd - Math.floor((rowFromTop * fSpan) / height);
      const fLo = fEnd - Math.max(1, Math.floor(((rowFromTop + 1) * fSpan) / height));
      const r0 = Math.max(fStart, Math.min(nFreq - 1, fLo));
      const r1 = Math.max(r0 + 1, Math.min(nFreq, fHi));
      const timeUp = c1 - c0 <= 1;
      const freqUp = r1 - r0 <= 1;
      if (mode === "display" && timeUp && freqUp) {
        const f = view.f1 - (y + 0.5) * df;
        out[y * width + x] = bilinearSample(
          magnitudeDb,
          nFreq,
          nTime,
          times,
          frequencies,
          t,
          f
        );
      } else if (mode === "display" && timeUp) {
        const tx = locateAxis(times, t);
        const peak0 = maxInBinRange(magnitudeDb, nTime, r0, r1, tx.i0, tx.i0 + 1);
        const peak1 = maxInBinRange(magnitudeDb, nTime, r0, r1, tx.i1, tx.i1 + 1);
        out[y * width + x] = peak0 + (peak1 - peak0) * tx.u;
      } else if (mode === "display" && freqUp) {
        const fy = locateAxis(frequencies, view.f1 - (y + 0.5) * df);
        const peak0 = maxInBinRange(magnitudeDb, nTime, fy.i0, fy.i0 + 1, c0, Math.min(c1, nTime));
        const peak1 = maxInBinRange(magnitudeDb, nTime, fy.i1, fy.i1 + 1, c0, Math.min(c1, nTime));
        out[y * width + x] = peak0 + (peak1 - peak0) * fy.u;
      } else {
        out[y * width + x] = maxInBinRange(magnitudeDb, nTime, r0, r1, c0, Math.min(c1, nTime));
      }
    }
  }
  return out;
}

export function rasterizeDbGrid(
  grid: Float32Array,
  width: number,
  height: number,
  lut: Uint8ClampedArray,
  dbMin: number,
  dbMax: number
): ImageData {
  const image = new ImageData(width, height);
  const span = dbMax - dbMin || 1;
  for (let i = 0; i < width * height; i++) {
    const t = (grid[i] - dbMin) / span;
    const idx = t <= 0 ? 0 : t >= 1 ? 255 : Math.round(t * 255);
    const p = i * 4;
    image.data[p] = lut[idx * 3];
    image.data[p + 1] = lut[idx * 3 + 1];
    image.data[p + 2] = lut[idx * 3 + 2];
    image.data[p + 3] = 255;
  }
  return image;
}

export function waveformIndexRange(
  sampleCount: number,
  duration: number,
  t0: number,
  t1: number
): { i0: number; i1: number } {
  if (sampleCount <= 0) return { i0: 0, i1: -1 };
  const dur = Math.max(duration, 1e-9);
  const i0 = Math.max(0, Math.floor((t0 / dur) * sampleCount) - 1);
  const i1 = Math.min(sampleCount - 1, Math.ceil((t1 / dur) * sampleCount) + 1);
  return { i0, i1: Math.max(i0, i1) };
}

export function waveformSampleTime(index: number, sampleCount: number, duration: number): number {
  if (sampleCount <= 0) return 0;
  return (index / sampleCount) * Math.max(duration, 1e-9);
}

export function waveformDrawMode(visibleSamples: number, width: number): "peaks" | "trace" | "samples" {
  if (visibleSamples <= 0 || width <= 0) return "peaks";
  const pxPerSample = width / visibleSamples;
  if (pxPerSample >= 5) return "samples";
  if (pxPerSample >= 1) return "trace";
  return "peaks";
}

export function zoomTimeWindow(
  view: SpectrogramViewWindow,
  factor: number,
  anchor: number,
  mode: "center" | "pivot"
): SpectrogramViewWindow {
  const span = Math.max(view.t1 - view.t0, 1e-9) * factor;
  if (mode === "center") {
    return { ...view, t0: anchor - span / 2, t1: anchor + span / 2 };
  }
  return {
    ...view,
    t0: anchor - (anchor - view.t0) * factor,
    t1: anchor + (view.t1 - anchor) * factor,
  };
}

export function centerViewOnRange(
  view: SpectrogramViewWindow,
  t0: number,
  t1: number,
  f0?: number,
  f1?: number
): SpectrogramViewWindow {
  const tMid = (t0 + t1) / 2;
  const tSpan = view.t1 - view.t0;
  const next = { ...view, t0: tMid - tSpan / 2, t1: tMid + tSpan / 2 };
  if (f0 == null || f1 == null) return next;
  const fMid = (f0 + f1) / 2;
  const fSpan = view.f1 - view.f0;
  return { ...next, f0: fMid - fSpan / 2, f1: fMid + fSpan / 2 };
}

export function waveformPeaks(
  samples: Float32Array,
  width: number
): { min: Float32Array; max: Float32Array } {
  const min = new Float32Array(width);
  const max = new Float32Array(width);
  if (samples.length === 0 || width <= 0) return { min, max };
  for (let x = 0; x < width; x++) {
    const i0 = Math.floor((x * samples.length) / width);
    const i1 = Math.max(i0 + 1, Math.floor(((x + 1) * samples.length) / width));
    let lo = Infinity;
    let hi = -Infinity;
    for (let i = i0; i < i1 && i < samples.length; i++) {
      const v = samples[i];
      if (v < lo) lo = v;
      if (v > hi) hi = v;
    }
    min[x] = Number.isFinite(lo) ? lo : 0;
    max[x] = Number.isFinite(hi) ? hi : 0;
  }
  return { min, max };
}
