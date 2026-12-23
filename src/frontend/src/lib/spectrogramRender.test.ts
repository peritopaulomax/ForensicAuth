import { describe, expect, it } from "vitest";
import { dbToLutIndex } from "@/lib/spectrogramColormaps";
import {
  bilinearSample,
  centerViewOnRange,
  clampView,
  maxPoolViewport,
  zoomTimeWindow,
  sampleSpectrogramViewport,
  waveformDrawMode,
  waveformIndexRange,
  waveformPeaks,
} from "@/lib/spectrogramRender";

describe("spectrogram render helpers", () => {
  it("mapeia dB para indice da LUT", () => {
    expect(dbToLutIndex(-80, -80, 0)).toBe(0);
    expect(dbToLutIndex(0, -80, 0)).toBe(255);
    expect(dbToLutIndex(-40, -80, 0)).toBe(128);
  });

  it("faz max-pool da viewport para a resolucao do canvas", () => {
    const nFreq = 4;
    const nTime = 4;
    const mag = new Float32Array([
      -10, -9, -8, -7,
      -20, -1, -30, -4,
      -40, -41, -2, -42,
      -50, -51, -52, -3,
    ]);
    const times = new Float32Array([0, 1, 2, 3]);
    const freqs = new Float32Array([0, 100, 200, 300]);
    const pooled = maxPoolViewport(
      mag,
      nFreq,
      nTime,
      times,
      freqs,
      { t0: 0, t1: 3, f0: 0, f1: 300 },
      2,
      2
    );
    expect(pooled.length).toBe(4);
    expect(Math.max(...pooled)).toBe(-1);
  });

  it("interpola bilinearmente entre bins vizinhos", () => {
    const mag = new Float32Array([
      0, 10,
      20, 30,
    ]);
    const times = new Float32Array([0, 1]);
    const freqs = new Float32Array([0, 100]);
    expect(bilinearSample(mag, 2, 2, times, freqs, 0.5, 0)).toBeCloseTo(5);
    expect(bilinearSample(mag, 2, 2, times, freqs, 0, 50)).toBeCloseTo(10);
    expect(bilinearSample(mag, 2, 2, times, freqs, 0.5, 50)).toBeCloseTo(15);
  });

  it("interpola na ampliacao e preserva max-pool na visao geral", () => {
    const nFreq = 2;
    const nTime = 2;
    const mag = new Float32Array([
      -10, -8,
      -20, -1,
    ]);
    const times = new Float32Array([0, 1]);
    const freqs = new Float32Array([0, 100]);
    const zoomed = sampleSpectrogramViewport(
      mag,
      nFreq,
      nTime,
      times,
      freqs,
      { t0: 0, t1: 1, f0: 0, f1: 100 },
      8,
      8,
      "display"
    );
    const mid = zoomed[4 * 8 + 4];
    expect(mid).toBeGreaterThan(-20);
    expect(mid).toBeLessThan(-1);
    const overview = sampleSpectrogramViewport(
      mag,
      nFreq,
      nTime,
      times,
      freqs,
      { t0: 0, t1: 1, f0: 0, f1: 100 },
      1,
      1,
      "display"
    );
    expect(overview[0]).toBe(-1);
  });

  it("interpola no tempo quando ha poucas janelas e muitos bins de frequencia", () => {
    const nFreq = 8;
    const nTime = 2;
    const mag = new Float32Array(nFreq * nTime);
    for (let r = 0; r < nFreq; r++) {
      mag[r * nTime] = -40;
      mag[r * nTime + 1] = 0;
    }
    const times = new Float32Array([0, 1]);
    const freqs = new Float32Array([0, 10, 20, 30, 40, 50, 60, 70]);
    const sampled = sampleSpectrogramViewport(
      mag,
      nFreq,
      nTime,
      times,
      freqs,
      { t0: 0, t1: 1, f0: 0, f1: 70 },
      16,
      2,
      "display"
    );
    const left = sampled[0];
    const mid = sampled[8];
    const right = sampled[15];
    expect(left).toBeLessThan(mid);
    expect(mid).toBeLessThan(right);
    expect(mid).toBeGreaterThan(-40);
    expect(mid).toBeLessThan(0);
  });

  it("mantem picos no overview e troca para traco/amostras no zoom", () => {
    expect(waveformDrawMode(4000, 800)).toBe("peaks");
    expect(waveformDrawMode(400, 800)).toBe("trace");
    expect(waveformDrawMode(80, 800)).toBe("samples");
    const peaks = waveformPeaks(new Float32Array([0.2, -0.4, 0.1]), 2);
    expect(peaks.max[0]).toBeGreaterThanOrEqual(peaks.min[0]);
    const range = waveformIndexRange(16000, 1, 0.4, 0.401);
    expect(range.i1 - range.i0).toBeGreaterThan(0);
    const zoomed = clampView({ t0: 0.5, t1: 0.50001, f0: 0, f1: 8000 }, 0, 1, 0, 8000);
    expect(zoomed.t1 - zoomed.t0).toBeGreaterThanOrEqual(5e-5);
  });

  it("centra o zoom no ancora e preserva o pivo do mouse", () => {
    const view = { t0: 0, t1: 10, f0: 0, f1: 8000 };
    const centered = zoomTimeWindow(view, 0.5, 2, "center");
    expect(centered.t0).toBeCloseTo(-0.5);
    expect(centered.t1).toBeCloseTo(4.5);
    const pivoted = zoomTimeWindow(view, 0.5, 2, "pivot");
    expect(pivoted.t0).toBeCloseTo(1);
    expect(pivoted.t1).toBeCloseTo(6);
    const framed = centerViewOnRange({ t0: 0, t1: 4, f0: 0, f1: 4000 }, 1, 3, 1000, 3000);
    expect((framed.t0 + framed.t1) / 2).toBeCloseTo(2);
    expect((framed.f0 + framed.f1) / 2).toBeCloseTo(2000);
  });
});
