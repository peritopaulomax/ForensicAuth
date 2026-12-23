import { describe, expect, it } from "vitest";
import { appleDate, dosDate, fileTime, unixDate } from "./hexDates";

describe("datas do inspetor", () => {
  it("lê o mesmo instante nas quatro convenções", () => {
    const unix = Date.UTC(2026, 11, 23, 10, 20, 30) / 1000;
    expect(unixDate(unix)).toBe("2026-12-23 10:20:30 UTC");
    expect(appleDate(unix + 2082844800)).toBe("2026-12-23 10:20:30 UTC");
    expect(fileTime((BigInt(unix) + 11644473600n) * 10000000n)).toBe("2026-12-23 10:20:30 UTC");
    const dos = ((((2026 - 1980) << 9) | (12 << 5) | 23) * 65536) + ((10 << 11) | (20 << 5) | 15);
    expect(dosDate(dos)).toBe("2026-12-23 10:20:30, sem fuso");
  });

  it("avisa quando os bytes não formam data", () => {
    expect(dosDate(0)).toBe("não é data válida");
    expect(dosDate(0xffffffff)).toBe("não é data válida");
    expect(dosDate(((46 << 9) | (2 << 5) | 30) * 65536)).toBe("não é data válida");
    expect(fileTime(0n)).toBe("não é data válida");
    expect(fileTime(0xffffffffffffffffn)).toBe("não é data válida");
  });
});
