import { describe, expect, it } from "vitest";
import { formatAppVersionLabel } from "@/services/health";

describe("formatAppVersionLabel", () => {
  it("prefixa ForensicAuth e v quando necessário", () => {
    expect(formatAppVersionLabel("0.1.0")).toBe("ForensicAuth v0.1.0");
    expect(formatAppVersionLabel("v0.1.1")).toBe("ForensicAuth v0.1.1");
  });

  it("sem versão mostra só o nome", () => {
    expect(formatAppVersionLabel("")).toBe("ForensicAuth");
    expect(formatAppVersionLabel("  ")).toBe("ForensicAuth");
  });
});
