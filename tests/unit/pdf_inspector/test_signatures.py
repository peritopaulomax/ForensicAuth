"""Controles em memória para a inspeção de assinaturas PDF."""

import io
import json
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import patch

import pikepdf
from asn1crypto import keys, x509 as asn1_x509
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from pyhanko.pdf_utils.incremental_writer import IncrementalPdfFileWriter
from pyhanko.sign import signers
from pyhanko_certvalidator import ValidationContext
from pyhanko_certvalidator.registry import SimpleCertificateStore

from forensics.pdf.inspector.signatures import inspect_signatures


def _pdf(configure=None, password=""):
    output = io.BytesIO()
    with pikepdf.Pdf.new() as pdf:
        pdf.add_blank_page()
        pdf.docinfo["/Title"] = "Controle"
        if configure:
            configure(pdf)
        encryption = pikepdf.Encryption(user=password, owner=password) if password else False
        pdf.save(output, encryption=encryption)
    return output.getvalue()


def _inspect(data, password=""):
    with pikepdf.open(io.BytesIO(data), password=password) as pdf:
        document = SimpleNamespace(
            pdf=pdf, data=data, password=password,
            by_id={obj.objgen: obj for obj in pdf.objects if isinstance(obj, pikepdf.Object)},
        )
        report = inspect_signatures(document)
        encoded = json.dumps(report, ensure_ascii=False, allow_nan=False)
        if password:
            assert password not in encoded
        return report


def _signer():
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "Controle local")])
    now = datetime.now(timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name).issuer_name(name).public_key(key.public_key())
        .serial_number(1)
        .not_valid_before(now - timedelta(days=1))
        .not_valid_after(now + timedelta(days=1))
        .sign(key, hashes.SHA256())
    )
    der = serialization.Encoding.DER
    private_key = key.private_bytes(
        der, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    )
    return signers.SimpleSigner(
        asn1_x509.Certificate.load(cert.public_bytes(der)),
        keys.PrivateKeyInfo.load(private_key),
        SimpleCertificateStore(),
    )


def _sign(data, signer, name, password=""):
    writer = IncrementalPdfFileWriter(io.BytesIO(data))
    if password:
        writer.encrypt(password)
    meta = signers.PdfSignatureMetadata(field_name=name, md_algorithm="sha256")
    return signers.sign_pdf(writer, meta, signer=signer).getvalue()


class StructuralTests(unittest.TestCase):
    def test_unsigned(self):
        self.assertEqual(_inspect(_pdf())["Assinaturas"], [])

    def test_empty_inherited_field_and_orphan(self):
        def configure(pdf):
            child = pdf.make_indirect(pikepdf.Dictionary(T="Vazio"))
            parent = pikepdf.Dictionary(FT=pikepdf.Name.Sig, T="Grupo", Kids=[child])
            pdf.Root.AcroForm = pikepdf.Dictionary(Fields=[parent])
            pdf.Root.Extra = pdf.make_indirect(pikepdf.Dictionary(
                Type=pikepdf.Name.Sig, ByteRange=[0, 10, 20, 15], Contents=b"abc",
            ))
        data = _pdf(configure)
        report = _inspect(data)
        self.assertEqual(report["Campos de assinatura vazios"], ["Grupo.Vazio"])
        item, = report["Assinaturas"]
        self.assertEqual(item["Intervalos fora da cobertura"], [
            {"Início": 10, "Tamanho": 10},
            {"Início": 35, "Tamanho": len(data) - 35},
        ])
        self.assertEqual(item["Bytes posteriores"], len(data) - 35)
        self.assertEqual(item["Validade criptográfica nos intervalos"], "Não verificada")

    def test_malformed_ranges(self):
        def configure(pdf):
            pdf.Root.Extras = [
                pdf.make_indirect(pikepdf.Dictionary(Type=pikepdf.Name.Sig, ByteRange=values))
                for values in (
                    [], [0, 1, 2], [0, 20, 15, 5], [0, -5, 10, 20],
                    [0, 10, 20, 999999], [0, True, 10, 20], [0, "5", 10, 5],
                )
            ]
        items = _inspect(_pdf(configure))["Assinaturas"]
        self.assertEqual(len(items), 7)
        for item in items:
            self.assertIsNone(item["Bytes posteriores"])
            self.assertIsNone(item["Intervalos fora da cobertura"])
            self.assertGreaterEqual(len(item["Problemas"]), 2)


class CryptoTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.signer = _signer()
        cls.data = _sign(_pdf(), cls.signer, "Primeira")

    def test_self_signed_offline(self):
        with patch("socket.socket.connect", side_effect=AssertionError) as connect:
            report = _inspect(self.data)
            connect.assert_not_called()
        item, = report["Assinaturas"]
        self.assertEqual(item["Problemas"], [])
        self.assertEqual(item["Validade criptográfica nos intervalos"], "Válida")
        self.assertEqual(item["Confiança no certificado"], "Confiança não estabelecida")
        self.assertEqual(item["Bytes posteriores"], 0)
        self.assertIn("Arquivo inteiro", item["Cobertura (pyHanko)"])
        self.assertIn("Controle local", item["Certificado"]["Titular"])

    def test_changed_bytes(self):
        changed = self.data.replace(b"Controle", b"Alterado", 1)
        self.assertNotEqual(changed, self.data)
        # Confiança explícita só neste controle: a cadeia não corrige o resumo.
        context = ValidationContext(trust_roots=[self.signer.signing_cert], allow_fetching=False)
        with patch("pyhanko_certvalidator.ValidationContext", return_value=context):
            item, = _inspect(changed)["Assinaturas"]
        self.assertEqual(item["Confiança no certificado"], "Cadeia aceita localmente")
        self.assertEqual(item["Assinatura CMS"], "Válida")
        self.assertEqual(item["Integridade dos bytes"], "Resumo divergente")
        self.assertEqual(item["Validade criptográfica nos intervalos"], "Inválida")

    def test_wrong_gap(self):
        with pikepdf.open(io.BytesIO(self.data)) as pdf:
            _, start, end, size = pdf.Root.AcroForm.Fields[0].V.ByteRange
        original = f"0 {start} {end} {size}".encode()
        shifted = f"0 {start + 1} {end + 1} {size - 1}".encode()
        self.assertIn(original, self.data)
        item, = _inspect(self.data.replace(original, shifted, 1))["Assinaturas"]
        self.assertIn("lacuna", item["Problemas"][0])
        self.assertEqual(item["Validade criptográfica nos intervalos"], "Não verificada")

    def test_malformed_cms_does_not_hide_next_signature(self):
        with pikepdf.open(io.BytesIO(self.data)) as pdf:
            start = pdf.Root.AcroForm.Fields[0].V.ByteRange[1] + 1
        broken = self.data[:start] + b"00" + self.data[start + 2:]
        data = _sign(broken, self.signer, "Segunda")
        items = {i["Campo"]: i for i in _inspect(data)["Assinaturas"]}
        self.assertTrue(items["Primeira"]["Problemas"])
        self.assertEqual(items["Segunda"]["Validade criptográfica nos intervalos"], "Válida")

    def test_second_signature_appends_revision(self):
        data = _sign(self.data, self.signer, "Segunda")
        items = {i["Campo"]: i for i in _inspect(data)["Assinaturas"]}
        self.assertEqual(items["Primeira"]["Bytes posteriores"], len(data) - len(self.data))
        self.assertIn("Revisão", items["Primeira"]["Cobertura (pyHanko)"])
        self.assertEqual(items["Segunda"]["Bytes posteriores"], 0)
        for item in items.values():
            self.assertEqual(item["Validade criptográfica nos intervalos"], "Válida")

    def test_encrypted(self):
        password = "controle-privado-42"
        data = _sign(_pdf(password=password), self.signer, "Protegida", password)
        item, = _inspect(data, password)["Assinaturas"]
        self.assertEqual(item["Validade criptográfica nos intervalos"], "Válida")


if __name__ == "__main__":
    unittest.main()
