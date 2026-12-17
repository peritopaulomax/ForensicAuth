"""Controles independentes dos bytes exportados (motor do Inspetor)."""

import hashlib
import io
import json
import unittest

import pikepdf

from forensics.pdf.inspector import forensics as fx
from forensics.pdf.inspector.document import Document, PdfOpenError
from forensics.pdf.inspector.rawfile import inspect_raw
from forensics.pdf.run_pdf_inspector import run_pdf_inspector


def sample(**options):
    with pikepdf.Pdf.new() as pdf:
        page = pdf.add_blank_page()
        page.Contents = pdf.make_stream(b"q\n% endstream endobj\nQ\n")
        buf = io.BytesIO()
        pdf.save(buf, **options)
        return buf.getvalue()


class ForensicTests(unittest.TestCase):
    def doc(self, data, password=""):
        doc = Document.open_bytes(data, "controle.pdf", password)
        self.addCleanup(doc.close)
        return doc

    def test_same_object_two_versions(self):
        data = fx.demo_incremental()
        document = self.doc(data)
        self.assertEqual(len(document.raw.sections), 2)
        key = document.pdf.docinfo.objgen
        self.assertIn(b"Titulo revisado", document.stored_bytes(*key, 0))
        old = document.stored_bytes(*key, 1)
        self.assertIn(b"Documento de exemplo", old)
        self.assertNotIn(b"Titulo revisado", old)
        self.assertEqual(fx.revision(document, 1), data[:data.index(b"%%EOF") + 6])
        self.assertEqual(fx.revision(document, 2), data)
        self.assertEqual(set(fx.compare_revisions(document, 1, 2)["Alterações por objeto"]),
                         {f"{key[0]} {key[1]}"})
        self.assertEqual(fx.timeline(document)["Metadados por revisão"]["Revisão 1"]["Info"]["/Title"],
                         "Documento de exemplo")
        with self.assertRaises(PdfOpenError):
            document.stored_bytes(1, 0, 0)

    def test_linearized_not_incremental(self):
        data = sample(linearize=True)
        doc = self.doc(data)
        self.assertTrue(doc.pdf.check_linearization())
        self.assertTrue(doc.raw.linearized)
        self.assertEqual([s.revision for s in doc.raw.sections], [1, 1])
        self.assertEqual(doc.raw.ends, {1: len(data)})
        self.assertFalse(doc.raw.warnings)

    def test_xref_stream_and_compressed_object(self):
        doc = self.doc(sample(object_stream_mode=pikepdf.ObjectStreamMode.generate))
        row = next(r for r in doc.stored_report()["rows"] if r["container"] is not None)
        item = fx.entry_view(doc, row["section"], row["slot"])
        self.assertIn("/Catalog", item["text"])
        self.assertFalse(item["physical"])
        self.assertIsNone(doc.stored_bytes(row["number"], row["generation"]))
        self.assertEqual(doc.raw.sections[0].kind, "stream")

    def test_hybrid_supplement_wins_over_free_placeholder(self):
        prefix = b"%PDF-1.5\n"
        offset = len(prefix)
        prefix += (b"8 0 obj\n<< /Type /XRef /W [1 2 1] /Size 9 /Index [3 1] /Length 4 >>\n"
                   b"stream\n\x02\x00\x07\x01\nendstream\nendobj\n")
        data = prefix + (f"xref\n3 1\n0000000000 00000 f \ntrailer << /Size 9 /XRefStm {offset} >>"
                         f"\nstartxref\n{len(prefix)}\n%%EOF\n").encode()
        raw = inspect_raw(data)
        self.assertEqual([s.revision for s in raw.sections], [1, 1])
        self.assertEqual(raw.active[3].container, 7)
        self.assertEqual(raw.active[3].index, 1)
        self.assertEqual(raw.ends[1], len(data))

    def test_freed_object_no_longer_active(self):
        base = sample()
        prev = int(base.rsplit(b"startxref", 1)[1].split()[0])
        tail = (f"xref\n4 1\n0000000000 00001 f \ntrailer << /Size 5 /Prev {prev} >>\n"
                f"startxref\n{len(base)}\n%%EOF\n").encode()
        raw = inspect_raw(base + tail)
        self.assertNotIn((4, 0), raw.active_offsets())
        self.assertEqual(raw.at_revision(1)[4].kind, "n")

    def test_ciphertext_preserved(self):
        data = sample(encryption=pikepdf.Encryption(owner="test", user="controle", R=6),
                      compress_streams=False)
        doc = self.doc(data, "controle")
        obj = doc.pdf.pages[0].Contents
        prefix = data.index(b"stream\n", doc.offsets[obj.objgen]) + len(b"stream\n")
        exported = doc.raw_stream_bytes(*obj.objgen)
        self.assertEqual(exported, data[prefix:prefix + int(obj.Length)])
        self.assertNotEqual(exported, obj.read_raw_bytes())
        self.assertNotIn('"controle"', json.dumps(fx.report(doc)))

    def test_exact_stream_boundaries(self):
        doc = self.doc(sample(compress_streams=False))
        key = doc.pdf.pages[0].Contents.objgen
        self.assertEqual(doc.raw_stream_bytes(*key), b"q\n% endstream endobj\nQ\n")
        original = doc.data[doc.offsets[key]:doc.raw.startxrefs[0]].rstrip()
        self.assertEqual(doc.stored_bytes(*key), original)
        self.assertNotIn(b"xref", doc.stored_bytes(*key))

    def test_hex_and_post_eof(self):
        base = sample()
        doc = self.doc(base + b"A" * 72000 + b"XYZ")
        self.assertEqual(fx.physical_map(doc)["Bytes posteriores ao último EOF"], 72003)
        self.assertIn("XYZ", fx.hex_page(doc, len(doc.data)-3)["hex"])
        self.assertEqual(fx.revision(doc, 1), base)
        self.assertEqual(fx.identity(doc)["SHA-512"], hashlib.sha512(doc.data).hexdigest())
        with self.assertRaises(PdfOpenError):
            fx.hex_page(doc, -1)

    def test_run_bootstrap(self):
        import tempfile
        from pathlib import Path

        data = fx.demo_incremental()
        with tempfile.TemporaryDirectory() as tmp:
            pdf = Path(tmp) / "inc.pdf"
            pdf.write_bytes(data)
            out = run_pdf_inspector(str(pdf), Path(tmp) / "out")
            self.assertTrue(out["success"])
            bootstrap = json.loads(Path(out["inspector_bootstrap_path"]).read_text(encoding="utf-8"))
            self.assertEqual(len(bootstrap["stored"]["sections"]), 2)
            self.assertIn("xref", bootstrap)
            report = json.loads(Path(out["inspector_report_path"]).read_text(encoding="utf-8"))
            self.assertNotIn("Análise incompleta", str(report))
