import { describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes, useLocation } from "react-router-dom";
import HexJumpLink from "./HexJumpLink";
import { hexUrl, leaveHex, openInHex, originUrl, rangeSpan, readHexOrigin } from "./hexNav";

describe("hexNav", () => {
  it("monta a URL do painel com trecho só quando há offset", () => {
    expect(hexUrl({ caseId: "c", evidenceId: "e" })).toBe("/cases/c/analysis/hex_inspector?evidence=e");
    expect(hexUrl({ caseId: "c", evidenceId: "e", offset: 4096, length: 27 })).toBe(
      "/cases/c/analysis/hex_inspector?evidence=e&offset=4096&length=27",
    );
    expect(hexUrl({ caseId: "c", evidenceId: "e", offset: 0 })).toBe("/cases/c/analysis/hex_inspector?evidence=e&offset=0");
  });

  it("grava a evidência na URL de origem e remove o que vier nulo", () => {
    const at = { pathname: "/cases/c/analysis/media-group/audio/audio-estrutura", search: "?tab=opus_parser&job=j1&source=derivative" };
    expect(originUrl(at, { evidence: "e1", source: null })).toBe(
      "/cases/c/analysis/media-group/audio/audio-estrutura?tab=opus_parser&job=j1&evidence=e1",
    );
  });

  it("junta as faixas de um achado em um trecho e ignora faixa inválida", () => {
    expect(rangeSpan([[100, 20], [300, 10]])).toEqual({ offset: 100, length: 210 });
    expect(rangeSpan([[5, 0], ["x", 3]])).toBeNull();
    expect(rangeSpan(undefined)).toBeNull();
  });

  it("só aceita origem com URL interna", () => {
    expect(readHexOrigin({ hexFrom: { label: "Parser Opus", url: "/cases/c" } })).toEqual({ label: "Parser Opus", url: "/cases/c" });
    expect(readHexOrigin({ hexFrom: { label: "x", url: "https://fora" } })).toBeNull();
    expect(readHexOrigin(null)).toBeNull();
  });

  it("ida: substitui a origem e depois empilha o painel com o nome da origem", () => {
    const navigate = vi.fn();
    openInHex(navigate, { pathname: "/p", search: "?tab=t" }, { caseId: "c", evidenceId: "e", offset: 8, length: 2 }, {
      label: "Parser Opus",
      keep: { evidence: "e" },
    });
    expect(navigate.mock.calls).toEqual([
      ["/p?tab=t&evidence=e", { replace: true, state: undefined }],
      ["/cases/c/analysis/hex_inspector?evidence=e&offset=8&length=2", { state: { hexFrom: { label: "Parser Opus", url: "/p?tab=t&evidence=e" } } }],
    ]);
  });

  it("volta: histórico quando há entrada anterior, URL da origem sem histórico, caso sem origem", () => {
    const navigate = vi.fn();
    const from = { label: "Parser Opus", url: "/p?evidence=e" };
    leaveHex(navigate, "c", from, 3);
    leaveHex(navigate, "c", from, 0);
    leaveHex(navigate, "c", null, 5);
    expect(navigate.mock.calls).toEqual([[-1], ["/p?evidence=e", { replace: true }], ["/cases/c"]]);
  });
});

function Where() {
  const location = useLocation();
  const from = readHexOrigin(location.state);
  return (
    <p data-testid="where">
      {location.pathname}
      {location.search}|{from ? `${from.label}@${from.url}` : "sem origem"}
    </p>
  );
}

describe("HexJumpLink", () => {
  it("navega pelo roteador com a origem no estado", () => {
    render(
      <MemoryRouter initialEntries={["/cases/c/analysis/opus_parser?job=j9"]}>
        <Routes>
          <Route
            path="/cases/c/analysis/opus_parser"
            element={<HexJumpLink caseId="c" evidenceId="e" offset={120} length={30} origin="Parser Opus" keep={{ evidence: "e" }} />}
          />
          <Route path="/cases/c/analysis/hex_inspector" element={<Where />} />
        </Routes>
      </MemoryRouter>,
    );
    const link = screen.getByRole("link", { name: "Ver nos bytes" });
    expect(link.getAttribute("href")).toBe("/cases/c/analysis/hex_inspector?evidence=e&offset=120&length=30");
    // MemoryRouter não usa window.location; a origem lida é a do navegador de teste.
    fireEvent.click(link);
    expect(screen.getByTestId("where").textContent).toMatch(
      /^\/cases\/c\/analysis\/hex_inspector\?evidence=e&offset=120&length=30\|Parser Opus@\/.*evidence=e/,
    );
  });

  it("sem offset diz Abrir no hexadecimal", () => {
    render(
      <MemoryRouter>
        <HexJumpLink caseId="c" evidenceId="e" origin="Caso" />
      </MemoryRouter>,
    );
    expect(screen.getByRole("link", { name: "Abrir no hexadecimal" })).toBeTruthy();
  });
});
