/** LUTs 256 RGB para as paletas do espectrograma. */

export const DEFAULT_SPECTROGRAM_COLORSCALE = "Magma" as const;

export const SPECTROGRAM_COLORSCALES = [
  { id: "Electric", label: "Electric" },
  { id: "Viridis", label: "Viridis" },
  { id: "Plasma", label: "Plasma" },
  { id: "Inferno", label: "Inferno" },
  { id: "Magma", label: "Magma (padrão)" },
  { id: "Cividis", label: "Cividis" },
  { id: "Turbo", label: "Turbo" },
  { id: "Hot", label: "Hot" },
  { id: "Jet", label: "Jet" },
  { id: "Greys", label: "Escala de cinza" },
  { id: "Portland", label: "Portland" },
  { id: "Blackbody", label: "Blackbody" },
  { id: "Bluered", label: "Azul–vermelho" },
  { id: "RdBu", label: "RdBu" },
  { id: "Picnic", label: "Picnic" },
] as const;

export type SpectrogramColorscale = (typeof SPECTROGRAM_COLORSCALES)[number]["id"];

type Stop = [number, number, number, number];

const STOPS: Record<SpectrogramColorscale, Stop[]> = {
  Electric: [
    [0, 0, 0, 0],
    [0.15, 20, 0, 80],
    [0.4, 0, 80, 220],
    [0.65, 0, 220, 255],
    [0.85, 255, 255, 80],
    [1, 255, 255, 255],
  ],
  Viridis: [
    [0, 68, 1, 84],
    [0.25, 59, 82, 139],
    [0.5, 33, 145, 140],
    [0.75, 94, 201, 98],
    [1, 253, 231, 37],
  ],
  Plasma: [
    [0, 13, 8, 135],
    [0.25, 126, 3, 168],
    [0.5, 204, 71, 120],
    [0.75, 248, 149, 64],
    [1, 240, 249, 33],
  ],
  Inferno: [
    [0, 0, 0, 4],
    [0.25, 87, 16, 110],
    [0.5, 188, 55, 84],
    [0.75, 249, 142, 9],
    [1, 252, 255, 164],
  ],
  Magma: [
    [0, 0, 0, 4],
    [0.25, 81, 18, 124],
    [0.5, 183, 55, 121],
    [0.75, 252, 137, 97],
    [1, 252, 253, 191],
  ],
  Cividis: [
    [0, 0, 32, 76],
    [0.25, 40, 80, 110],
    [0.5, 124, 123, 120],
    [0.75, 187, 175, 90],
    [1, 253, 231, 55],
  ],
  Turbo: [
    [0, 48, 18, 59],
    [0.25, 50, 180, 200],
    [0.5, 160, 250, 70],
    [0.75, 250, 150, 40],
    [1, 122, 4, 3],
  ],
  Hot: [
    [0, 0, 0, 0],
    [0.33, 230, 0, 0],
    [0.66, 255, 210, 0],
    [1, 255, 255, 255],
  ],
  Jet: [
    [0, 0, 0, 128],
    [0.35, 0, 255, 255],
    [0.66, 255, 255, 0],
    [1, 128, 0, 0],
  ],
  Greys: [
    [0, 255, 255, 255],
    [1, 0, 0, 0],
  ],
  Portland: [
    [0, 12, 51, 131],
    [0.25, 10, 136, 186],
    [0.5, 242, 211, 56],
    [0.75, 242, 143, 56],
    [1, 217, 30, 30],
  ],
  Blackbody: [
    [0, 0, 0, 0],
    [0.4, 180, 0, 0],
    [0.7, 255, 160, 0],
    [1, 255, 255, 255],
  ],
  Bluered: [
    [0, 0, 0, 255],
    [0.5, 255, 255, 255],
    [1, 255, 0, 0],
  ],
  RdBu: [
    [0, 5, 48, 97],
    [0.5, 247, 247, 247],
    [1, 103, 0, 31],
  ],
  Picnic: [
    [0, 0, 0, 255],
    [0.3, 255, 0, 255],
    [0.6, 255, 255, 0],
    [1, 255, 0, 0],
  ],
};

function lerp(a: number, b: number, t: number): number {
  return a + (b - a) * t;
}

function buildLut(stops: Stop[]): Uint8ClampedArray {
  const lut = new Uint8ClampedArray(256 * 3);
  for (let i = 0; i < 256; i++) {
    const t = i / 255;
    let s0 = stops[0];
    let s1 = stops[stops.length - 1];
    for (let k = 0; k < stops.length - 1; k++) {
      if (t >= stops[k][0] && t <= stops[k + 1][0]) {
        s0 = stops[k];
        s1 = stops[k + 1];
        break;
      }
    }
    const span = s1[0] - s0[0] || 1;
    const u = (t - s0[0]) / span;
    lut[i * 3] = Math.round(lerp(s0[1], s1[1], u));
    lut[i * 3 + 1] = Math.round(lerp(s0[2], s1[2], u));
    lut[i * 3 + 2] = Math.round(lerp(s0[3], s1[3], u));
  }
  return lut;
}

const LUTS = Object.fromEntries(
  (Object.keys(STOPS) as SpectrogramColorscale[]).map((id) => [id, buildLut(STOPS[id])])
) as Record<SpectrogramColorscale, Uint8ClampedArray>;

export function colormapLut(name: SpectrogramColorscale): Uint8ClampedArray {
  return LUTS[name] ?? LUTS.Magma;
}

export function dbToLutIndex(db: number, dbMin: number, dbMax: number): number {
  const span = dbMax - dbMin || 1;
  const t = (db - dbMin) / span;
  if (t <= 0) return 0;
  if (t >= 1) return 255;
  return Math.round(t * 255);
}
