"""PDFs sintéticos em memória; executar com python -m unittest pdf_inspector.test_inventory."""

import io
import json
import unittest
from hashlib import sha256
from unittest.mock import patch

import pikepdf
from pikepdf import Array, Dictionary, Name

from forensics.pdf.inspector.document import Document
from forensics.pdf.inspector.inventory import inspect_inventory


class InventoryTest(unittest.TestCase):
    def setUp(self):
        self.pdf = pikepdf.Pdf.new()
        self.addCleanup(self.pdf.close)
        self.page = self.pdf.add_blank_page()

    def inspect(self):
        output = io.BytesIO()
        self.pdf.save(output)
        data = output.getvalue()
        doc = Document.open_bytes(data, "teste.pdf")
        try:
            report = inspect_inventory(doc)
            self.assertEqual(doc.data, data)
            self.assertEqual(report["SHA-256 do arquivo"], sha256(data).hexdigest())
        finally:
            doc.close()
        self.assertEqual(report, json.loads(json.dumps(report, allow_nan=False)))
        return report

    def test_attachment_aliases_and_unlinked_stream(self):
        payload = b"\x01\x00arquivo"
        stream = self.pdf.make_stream(payload, Type=Name.EmbeddedFile, Subtype=Name("/text/plain"))
        spec = self.pdf.make_indirect(Dictionary(
            Type=Name.Filespec, F="a.txt", UF="ação.txt", Desc="Texto",
            EF=Dictionary(F=stream, UF=stream),
        ))
        leaf = self.pdf.make_indirect(Dictionary(Names=Array(["apelido", spec])))
        self.pdf.Root.Names = Dictionary(EmbeddedFiles=Dictionary(Kids=Array([leaf])))
        self.page.AF = Array([spec])
        self.page.Annots = Array([Dictionary(Subtype=Name.FileAttachment, FS=spec)])
        self.pdf.Root.Outro = self.pdf.make_stream(b"extra", Type=Name.EmbeddedFile)
        report = self.inspect()
        self.assertEqual(len(report["Anexos"]), 2)
        item = next(a for a in report["Anexos"] if a["Nome"] == "ação.txt")
        self.assertEqual(item["SHA-256"], sha256(payload).hexdigest())
        self.assertEqual(item["Tipo MIME"], "text/plain")
        self.assertCountEqual(item["Entradas"], ["/UF", "/F"])
        self.assertEqual(len(item["Referências"]), 3)
        self.assertIn("apelido", str(item["Referências"]))
        self.assertEqual(report["Avisos"], [])

    def test_actions_direct_indirect_and_cycle(self):
        source = b"var numero = 12;"
        action = self.pdf.make_indirect(Dictionary(S=Name.JavaScript, JS=self.pdf.make_stream(source)))
        url = "https://example.invalid/teste"
        link = self.pdf.make_indirect(Dictionary(S=Name.URI, URI=url, Next=action))
        action.Next = Array([link, Dictionary(S=Name.JavaScript, JS="var cor = 'azul';")])
        self.pdf.Root.OpenAction = action
        self.pdf.Root.Names = Dictionary(JavaScript=Dictionary(Names=Array(["início", action])))
        self.page.AA = self.pdf.make_indirect(Dictionary(O=action))
        self.page.Annots = Array([Dictionary(Subtype=Name.Link, A=link)])
        with patch("socket.create_connection") as network:
            report = self.inspect()
            network.assert_not_called()
        self.assertEqual(len(report["Ações"]), 3)
        script = next(a for a in report["Ações"] if "Stream" in a.get("JavaScript", {}))
        self.assertEqual(script["JavaScript"]["Trecho"], source.decode())
        self.assertEqual(script["JavaScript"]["SHA-256"], sha256(source).hexdigest())
        self.assertEqual(len(script["Gatilhos"]), 4)
        for trigger in ("/OpenAction", "/AA/O", "/Next", "início"):
            self.assertIn(trigger, str(script["Gatilhos"]))
        uri = next(a for a in report["Ações"] if a["Tipo"] == "/URI")
        self.assertEqual(uri["URL"], url)
        self.assertIn(uri["Objeto"], script["A seguir"])
        self.assertIn("azul", str(report["Ações"]))
        self.assertFalse(report["Avisos"])

    def test_destination_is_not_an_action(self):
        self.pdf.Root.OpenAction = Array([self.page.obj, Name.Fit])
        self.pdf.Root.Outro = Dictionary(S=Name.Transparency)
        report = self.inspect()
        self.assertEqual(report["Ações"], [])
        self.assertEqual(report["Imagens repetidas"], [])
        self.assertTrue(report["Limitações"])

    def test_font_files_direct_and_composite(self):
        payload = b"font-data" * 10
        descriptor = self.pdf.make_indirect(Dictionary(
            Type=Name.FontDescriptor, FontName=Name.Exemplo, FontFile2=self.pdf.make_stream(payload),
        ))
        cid = self.pdf.make_indirect(Dictionary(
            Type=Name.Font, Subtype=Name.CIDFontType2, FontDescriptor=descriptor,
        ))
        composite = self.pdf.make_indirect(Dictionary(
            Type=Name.Font, Subtype=Name.Type0, DescendantFonts=Array([cid]),
        ))
        other = Dictionary(Type=Name.Font, FontDescriptor=Dictionary(
            FontName=Name.Outra, FontFile3=self.pdf.make_stream(payload),
        ))
        self.page.Resources = Dictionary(Font=Dictionary(F1=composite, F2=other))
        self.pdf.Root.Descritor = Dictionary(FontFile=self.pdf.make_stream(b"outro"))
        report = self.inspect()
        self.assertEqual(len(report["Fontes embutidas"]), 3)
        font = next(f for f in report["Fontes embutidas"] if f["Entrada"] == "/FontFile2")
        self.assertEqual(font["Ocorrências"], ["Página 1 /F1"])
        self.assertEqual(len(font["Fontes"]), 2)
        group, = report["Fontes com mesmo hash"]
        self.assertEqual(group["SHA-256"], sha256(payload).hexdigest())
        self.assertEqual(len(group["Origens"]), 2)
        self.assertCountEqual(group["Ocorrências"], ["Página 1 /F1", "Página 1 /F2"])

    def test_inline_and_xobject_reuse(self):
        def image(data):
            return self.pdf.make_stream(
                data, Type=Name.XObject, Subtype=Name.Image, Width=1, Height=1,
                ColorSpace=Name.DeviceRGB, BitsPerComponent=8,
            )

        shared = image(b"ABC")
        mask = image(b"XYZ")
        self.page.Resources = Dictionary(XObject=Dictionary(Im1=shared, Outra=image(b"ABC"), M1=mask))
        self.page.Contents = self.pdf.make_stream(b"BI /W 1 /H 1 /CS /RGB /BPC 8 ID\nABC\nEI\n" * 2)
        self.pdf.add_blank_page().Resources = Dictionary(XObject=Dictionary(Im2=shared, M2=mask))
        report = self.inspect()
        self.assertEqual(len(report["Imagens"]), 5)
        groups = {group["SHA-256"]: group for group in report["Imagens repetidas"]}
        repeated = groups[sha256(b"ABC").hexdigest()]
        self.assertEqual(repeated["Total de ocorrências"], 5)
        self.assertEqual(len(repeated["Origens"]), 4)
        self.assertIn("inline 1", repeated["Origens"])
        self.assertIn("inline 2", repeated["Origens"])
        self.assertEqual(groups[sha256(b"XYZ").hexdigest()]["Comparação"], "Mesma origem reutilizada")

    def test_partial_results_and_bounded_inflation(self):
        self.pdf.Root.OpenAction = Dictionary(S=Name.JavaScript, JS=42)
        self.pdf.Root.EF = Dictionary(F=self.pdf.make_stream(b"x" * 500))
        self.pdf.Root.Outro = Dictionary(EF=Dictionary(F=12))
        with patch("forensics.pdf.inspector.inventory._STREAM_LIMIT", 10):
            report = self.inspect()
        self.assertEqual(len(report["Anexos"]), 2)
        compressed = next(a for a in report["Anexos"] if "SHA-256" in a)
        self.assertEqual(compressed["Base do hash"], "Antes da decodificação")
        self.assertIn("Limite", compressed["Falha"])
        self.assertIn("Falha", report["Ações"][0]["JavaScript"])
        self.assertGreaterEqual(len(report["Avisos"]), 3)

    def test_invalid_action_and_attachment_tree_are_reported(self):
        tree = self.pdf.make_indirect(Dictionary(Names=Array(["externo", Dictionary(F="a.txt")])))
        tree.Kids = Array([tree])
        self.pdf.Root.Names = Dictionary(EmbeddedFiles=tree)
        self.page.AA = Dictionary(O=Dictionary(S=Name("/Desconhecida")))
        report = self.inspect()
        self.assertEqual(report["Anexos"], [])
        self.assertEqual(report["Ações"], [])
        warnings = "\n".join(report["Avisos"])
        self.assertIn("/AA/O", warnings)
        self.assertIn("sem especificação /EF", warnings)
        self.assertIn("repetido", warnings)


if __name__ == "__main__":
    unittest.main()
