/** Leitura dos mesmos bytes como data, em cada convenção. Nenhuma delas prova que ali existe uma data. */

const OUT = "não é data válida";

const utc = (ms: number) => {
  const date = new Date(ms);
  const year = date.getUTCFullYear();
  return !(year >= 0 && year <= 9999) ? OUT : `${date.toISOString().slice(0, 19).replace("T", " ")} UTC`;
};

export const unixDate = (seconds: number) => utc(seconds * 1000);

/** MP4 e Apple: segundos desde 1904. */
export const appleDate = (seconds: number) => utc((seconds - 2082844800) * 1000);

/** Windows: unidades de 100 ns desde 1601. */
export const fileTime = (value: bigint) => {
  const ms = value / 10000n - 11644473600000n;
  return value === 0n || ms > 8640000000000000n ? OUT : utc(Number(ms));
};

/** MS-DOS, ZIP e FAT: data nos 16 bits altos e hora nos baixos, sem fuso, em passos de 2 segundos. */
export function dosDate(value: number): string {
  const day = value >>> 16;
  const clock = value & 0xffff;
  const [y, m, d] = [(day >> 9) + 1980, (day >> 5) & 15, day & 31];
  const [h, min, s] = [clock >> 11, (clock >> 5) & 63, (clock & 31) * 2];
  const date = new Date(Date.UTC(y, m - 1, d));
  if (m < 1 || m > 12 || d < 1 || date.getUTCDate() !== d || h > 23 || min > 59 || s > 59) return OUT;
  const two = (n: number) => String(n).padStart(2, "0");
  return `${y}-${two(m)}-${two(d)} ${two(h)}:${two(min)}:${two(s)}, sem fuso`;
}
