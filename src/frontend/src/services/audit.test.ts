import { describe, expect, it } from "vitest";
import { forensicStatusView, type ForensicIntegrityReport } from "./audit";

function report(partial: Partial<ForensicIntegrityReport>): ForensicIntegrityReport {
  return {
    valid: true,
    chain: { valid: true, records_checked: 3, first_invalid: null },
    signatures: { checked: 3, invalid: [] },
    files: { checked: 0, missing: [], hash_mismatch: [] },
    provenance: { issues: [] },
    closures: [],
    warnings: [],
    generated_at: "2026-12-23T00:00:00Z",
    ...partial,
  };
}

describe("forensicStatusView", () => {
  it("chave de origem ausente nao aparece como verificada nem como comprometida", () => {
    const view = forensicStatusView(
      report({
        status: "origin_key_missing",
        signatures: { checked: 3, invalid: [], origin_key_missing: [{ record_id: "a", chain_sequence: 1 }] },
      })
    );
    expect(view.tone).toBe("warning");
    expect(view.title).toBe("Chave de origem ausente");
    // Sem a chave nao se afirma nem se descarta alteracao, e a causa nao e atribuida ao pacote.
    expect(view.detail).toContain("não é possível confirmar nem descartar");
    expect(view.detail).not.toMatch(/não indica adultera|pacote VCP não trouxe/i);
  });

  it("origem nao confirmada usa o texto pedido", () => {
    const view = forensicStatusView(report({ status: "origin_unconfirmed" }));
    expect(view.title).toBe("Válida pela chave de origem, origem não confirmada");
  });

  it("selo divergente aparece como comprometido com o motivo", () => {
    const view = forensicStatusView(
      report({
        valid: false,
        status: "compromised",
        chain: {
          valid: false,
          records_checked: 4,
          first_invalid: null,
          reason: "custody_seal_invalid:last_record_hash_mismatch",
        },
      })
    );
    expect(view.tone).toBe("danger");
    expect(view.detail).toContain("selo do caso");
  });

  it("relatorio antigo sem status cai para valid", () => {
    expect(forensicStatusView(report({})).status).toBe("verified");
    expect(forensicStatusView(report({ valid: false })).status).toBe("compromised");
  });
});
