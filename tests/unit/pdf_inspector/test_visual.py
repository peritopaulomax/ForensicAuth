"""PDFs sintéticos produzidos e inspecionados somente em memória."""

import json
import unittest
from unittest.mock import patch

import pymupdf

from forensics.pdf.inspector import visual
from forensics.pdf.inspector.document import Document


class VisualTest(unittest.TestCase):
    def setUp(self):
        self.pdf = pymupdf.open()
        self.addCleanup(self.pdf.close)
        self.page = self.pdf.new_page(width=300, height=500)

    def inspect(self, password=""):
        options = {}
        if password:
            options = dict(encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw=password, owner_pw="dono")
        data = self.pdf.tobytes(**options)
        doc = Document.open_bytes(data, "sintético.pdf", password)
        self.addCleanup(doc.close)
        doc.password = password
        report = visual.inspect_visual(doc)
        self.assertEqual(doc.data, data)
        self.assertEqual(len(doc.pdf.pages), self.pdf.page_count)
        self.assertEqual(report, json.loads(json.dumps(report, allow_nan=False)))
        return report

    def test_texto_invisivel_transparente_e_fora_do_recorte_rotacionado(self):
        self.page.insert_text((20, 40), "oculto", render_mode=3)
        self.page.insert_text((20, 80), "alpha", fill_opacity=0)
        self.page.insert_text((20, 120), "marca", fill_opacity=0.4)
        self.page.insert_text((260, 160), "fora")
        self.page.insert_text((20, 420), "visivel")
        self.page.set_cropbox((10, 10, 240, 460))
        self.page.set_rotation(90)
        report = self.inspect()
        self.assertEqual(report["Avisos"], [])
        hits = report["Indícios"]
        self.assertEqual(len(hits), 4)
        self.assertIn("invisível", hits[0]["Tipo"])
        self.assertIn("transparente", hits[1]["Tipo"])
        self.assertEqual([hits[1]["Opacidade"], hits[2]["Opacidade"]], [0, 0.4])
        self.assertIn("fora da página", hits[3]["Tipo"])
        self.assertEqual(report["Comparação dos motores"]["Diferenças de dimensões da MediaBox"], [])

    def test_redacao_aparente_parcial_e_anotacao_pendente(self):
        self.page.insert_text((20, 50), "confidencial em uma linha longa")
        self.page.draw_rect((19, 30, 70, 55), fill=(0, 0, 0))
        self.page.add_redact_annot((80, 30, 145, 55))
        report = self.inspect()
        self.assertNotIn("confidencial", json.dumps(report))
        self.assertEqual(len(report["Indícios"]), 2)
        annotation, cover = report["Indícios"]
        self.assertIn("/Redact", annotation["Tipo"])
        self.assertIn("redação aparente", cover["Tipo"])
        self.assertGreater(cover["Ordem da cobertura"], cover["Ordem do texto"])

    def test_fundo_contorno_e_preenchimento_translucido_nao_encobrem(self):
        rect = (10, 25, 120, 60)
        self.page.draw_rect(rect, fill=(1, 1, 1))
        self.page.insert_text((20, 50), "normal")
        self.page.draw_rect(rect)
        self.page.draw_rect(rect, fill=(0, 0, 0), fill_opacity=0.2)
        report = self.inspect()
        self.assertEqual(report["Avisos"], [])
        self.assertEqual(report["Indícios"], [])

    def test_imagem_posterior_e_incerteza_da_opacidade(self):
        self.page.insert_text((20, 50), "texto")
        image = pymupdf.Pixmap(pymupdf.csRGB, 1, 1, bytes(3), False)
        self.page.insert_image((15, 30, 100, 60), pixmap=image, keep_proportion=False)
        hit, = self.inspect()["Indícios"]
        self.assertIn("opacidade desconhecida", hit["Cobertura"])

    def test_camadas_e_comparacao_dos_motores(self):
        self.pdf.add_ocg("Ativa", on=True)
        xref = self.pdf.add_ocg("Desligada", on=False)
        self.pdf.new_page()
        report = self.inspect()
        self.assertEqual(report["Camadas desligadas"], [{"Nome": "Desligada", "Objeto": xref}])
        comparison = report["Comparação dos motores"]
        self.assertTrue(comparison["Contagem de páginas coincide"])
        self.assertTrue(comparison["Recuperação coincide"])
        self.assertEqual(comparison["Dimensões comparadas"], 2)
        self.assertEqual(comparison["PyMuPDF"]["Páginas"], 2)
        self.assertGreater(comparison["pikepdf"]["Objetos indexados"], 0)

    def test_divergencias_de_leitura(self):
        doc = Document.open_bytes(self.pdf.tobytes(), "original.pdf")
        self.addCleanup(doc.close)
        # Simula um índice discordante sem alterar os bytes lidos pelo PyMuPDF.
        doc.pdf.pages[0].MediaBox = [0, 0, 400, 500]
        doc.pdf.add_blank_page()
        comparison = visual.inspect_visual(doc)["Comparação dos motores"]
        self.assertFalse(comparison["Contagem de páginas coincide"])
        difference, = comparison["Diferenças de dimensões da MediaBox"]
        self.assertEqual(difference["pikepdf"], [400, 500])
        self.assertEqual(difference["PyMuPDF"], [300, 500])

    def test_senha_nao_aparece_no_relatorio(self):
        password = "chave-de-teste"
        self.page.insert_text((20, 50), "texto", render_mode=3)
        report = self.inspect(password)
        self.assertNotIn(password, json.dumps(report))
        self.assertEqual(len(report["Indícios"]), 1)
        with patch.object(pymupdf.Document, "authenticate", return_value=0):
            failed = self.inspect(password)
        self.assertNotIn(password, json.dumps(failed))
        self.assertIn("autenticar", failed["Avisos"][0])
        self.assertEqual(failed["Páginas inspecionadas"], 0)

    def test_falhas_parciais_preservam_indicios_independentes(self):
        self.page.insert_text((20, 50), "texto", render_mode=3)
        with patch.object(visual, "_compare_size", side_effect=ValueError), \
                patch.object(pymupdf.Page, "get_cdrawings", side_effect=RuntimeError):
            report = self.inspect()
        self.assertEqual(len(report["Avisos"]), 2)
        self.assertEqual(report["Comparação dos motores"]["Dimensões comparadas"], 0)
        self.assertIn("invisível", report["Indícios"][0]["Tipo"])

    def test_limites_sao_explicitos(self):
        self.page.insert_text((20, 50), "texto")
        self.page.draw_rect((10, 30, 100, 60), fill=(0, 0, 0))
        self.pdf.new_page()
        with patch.object(visual, "_MAX_PAGES", 1), patch.object(visual, "_MAX_COMPARISONS", 1):
            report = self.inspect()
        self.assertEqual(report["Páginas inspecionadas"], 1)
        self.assertEqual(len(report["Avisos"]), 2)


if __name__ == "__main__":
    unittest.main()
