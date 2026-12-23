/** Parser do payload FAS1 (float32 little-endian) do espectrograma. */

export const SPECTROGRAM_BIN_MAGIC = "FAS1";
export const SPECTROGRAM_BIN_VERSION = 1;
export const SPECTROGRAM_BIN_HEADER_SIZE = 32;
export const SPECTROGRAM_BIN_FLAG_HOP_ADJUSTED = 1;

export interface SpectrogramBinaryData {
  times: Float32Array;
  frequencies: Float32Array;
  magnitudeDb: Float32Array;
  nFreq: number;
  nTime: number;
  sample_rate: number;
  n_fft: number;
  hop_length: number;
  duration_sec: number;
  hop_adjusted: boolean;
  stft_shape: [number, number];
}

function readMagic(view: DataView): string {
  return String.fromCharCode(
    view.getUint8(0),
    view.getUint8(1),
    view.getUint8(2),
    view.getUint8(3)
  );
}

export function parseSpectrogramBinary(buffer: ArrayBuffer): SpectrogramBinaryData {
  if (buffer.byteLength < SPECTROGRAM_BIN_HEADER_SIZE) {
    throw new Error("Payload binario do espectrograma incompleto");
  }
  const view = new DataView(buffer);
  const magic = readMagic(view);
  if (magic !== SPECTROGRAM_BIN_MAGIC) {
    throw new Error("Magic invalido no display binario do espectrograma");
  }
  const version = view.getUint16(4, true);
  if (version !== SPECTROGRAM_BIN_VERSION) {
    throw new Error(`Versao binaria nao suportada: ${version}`);
  }
  const flags = view.getUint16(6, true);
  const nFreq = view.getUint32(8, true);
  const nTime = view.getUint32(12, true);
  const sample_rate = view.getUint32(16, true);
  const n_fft = view.getUint32(20, true);
  const hop_length = view.getUint32(24, true);
  const duration_sec = view.getFloat32(28, true);

  const timesBytes = nTime * 4;
  const freqBytes = nFreq * 4;
  const magBytes = nFreq * nTime * 4;
  const expected = SPECTROGRAM_BIN_HEADER_SIZE + timesBytes + freqBytes + magBytes;
  if (buffer.byteLength !== expected) {
    throw new Error("Tamanho do payload binario nao confere com o cabecalho");
  }

  let offset = SPECTROGRAM_BIN_HEADER_SIZE;
  const times = new Float32Array(buffer.slice(offset, offset + timesBytes));
  offset += timesBytes;
  const frequencies = new Float32Array(buffer.slice(offset, offset + freqBytes));
  offset += freqBytes;
  const magnitudeDb = new Float32Array(buffer.slice(offset, offset + magBytes));

  return {
    times,
    frequencies,
    magnitudeDb,
    nFreq,
    nTime,
    sample_rate,
    n_fft,
    hop_length,
    duration_sec,
    hop_adjusted: (flags & SPECTROGRAM_BIN_FLAG_HOP_ADJUSTED) !== 0,
    stft_shape: [nFreq, nTime],
  };
}
