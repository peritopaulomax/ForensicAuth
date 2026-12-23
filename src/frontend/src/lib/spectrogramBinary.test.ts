import { describe, expect, it } from "vitest";
import {
  SPECTROGRAM_BIN_HEADER_SIZE,
  parseSpectrogramBinary,
} from "@/lib/spectrogramBinary";

function packFixture(): ArrayBuffer {
  const nFreq = 3;
  const nTime = 4;
  const header = new ArrayBuffer(SPECTROGRAM_BIN_HEADER_SIZE);
  const view = new DataView(header);
  view.setUint8(0, "F".charCodeAt(0));
  view.setUint8(1, "A".charCodeAt(0));
  view.setUint8(2, "S".charCodeAt(0));
  view.setUint8(3, "1".charCodeAt(0));
  view.setUint16(4, 1, true);
  view.setUint16(6, 1, true);
  view.setUint32(8, nFreq, true);
  view.setUint32(12, nTime, true);
  view.setUint32(16, 8000, true);
  view.setUint32(20, 512, true);
  view.setUint32(24, 128, true);
  view.setFloat32(28, 1.25, true);

  const times = new Float32Array([0, 0.3, 0.6, 0.9]);
  const freqs = new Float32Array([0, 2000, 4000]);
  const mag = new Float32Array(nFreq * nTime);
  for (let i = 0; i < mag.length; i++) mag[i] = -i;

  const out = new Uint8Array(
    SPECTROGRAM_BIN_HEADER_SIZE + times.byteLength + freqs.byteLength + mag.byteLength
  );
  out.set(new Uint8Array(header), 0);
  out.set(new Uint8Array(times.buffer), SPECTROGRAM_BIN_HEADER_SIZE);
  out.set(new Uint8Array(freqs.buffer), SPECTROGRAM_BIN_HEADER_SIZE + times.byteLength);
  out.set(
    new Uint8Array(mag.buffer),
    SPECTROGRAM_BIN_HEADER_SIZE + times.byteLength + freqs.byteLength
  );
  return out.buffer;
}

describe("parseSpectrogramBinary", () => {
  it("le cabecalho e grade float32", () => {
    const parsed = parseSpectrogramBinary(packFixture());
    expect(parsed.nFreq).toBe(3);
    expect(parsed.nTime).toBe(4);
    expect(parsed.sample_rate).toBe(8000);
    expect(parsed.hop_adjusted).toBe(true);
    expect(parsed.duration_sec).toBeCloseTo(1.25);
    expect(parsed.magnitudeDb[0]).toBeCloseTo(0);
    expect(parsed.magnitudeDb[11]).toBe(-11);
  });

  it("rejeita magic invalido", () => {
    const buf = packFixture();
    new Uint8Array(buf)[0] = 0;
    expect(() => parseSpectrogramBinary(buf)).toThrow(/Magic/);
  });
});
