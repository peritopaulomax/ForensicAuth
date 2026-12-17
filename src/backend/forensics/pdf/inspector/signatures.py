"""Inspeção de assinaturas sobre os bytes originais, sem acesso à rede."""

from __future__ import annotations

import binascii
import io

import pikepdf


_COVERAGE = {
    "ENTIRE_FILE": "Arquivo inteiro, exceto /Contents",
    "ENTIRE_REVISION": "Revisão assinada inteira, exceto /Contents",
    "CONTIGUOUS_BLOCK_FROM_START": "Trecho inicial, sem confirmação de revisão completa",
    "UNCLEAR": "Indeterminada",
}


def _text(value):
    if isinstance(value, (pikepdf.String, pikepdf.Name)):
        return str(value)[:512]
    return ""


def _reference(obj):
    if obj.is_indirect:
        num, gen = obj.objgen
        return f"{num} {gen} R"
    return "Dicionário direto"


def _fields(pdf):
    """Percorre a árvore do formulário, inclusive /FT herdado e campos diretos."""
    form = pdf.Root.get("/AcroForm")
    if not isinstance(form, pikepdf.Dictionary):
        return
    roots = form.get("/Fields")
    if not isinstance(roots, pikepdf.Array):
        return
    seen = set()
    stack = [(field, "", "") for field in reversed(roots)]
    while stack:
        field, parent, inherited = stack.pop()
        if not isinstance(field, pikepdf.Dictionary):
            continue
        if field.is_indirect:
            if field.objgen in seen:
                continue
            seen.add(field.objgen)
        field_type = _text(field.get("/FT")) or inherited
        name = ".".join(filter(None, (parent, _text(field.get("/T")))))[:512]
        children = field.get("/Kids")
        has_subfields = False
        if isinstance(children, pikepdf.Array):
            for child in reversed(children):
                if isinstance(child, pikepdf.Dictionary) and "/T" in child:
                    has_subfields = True
                    stack.append((child, name, field_type))
        if field_type == "/Sig" and ("/V" in field or not has_subfields):
            yield name or _reference(field), field


def _candidates(document, empty, warnings):
    for name, field in _fields(document.pdf):
        signature = field.get("/V")
        if signature is None:
            empty.append(name)
        elif isinstance(signature, pikepdf.Dictionary):
            yield signature, field, name
        else:
            warnings.append(f"Campo {name}: /V não é um dicionário de assinatura.")
    perms = document.pdf.Root.get("/Perms")
    if isinstance(perms, pikepdf.Dictionary):
        for key in ("/DocMDP", "/UR", "/UR3"):
            signature = perms.get(key)
            if isinstance(signature, pikepdf.Dictionary):
                yield signature, None, "/Perms" + key
    for obj in document.by_id.values():
        if isinstance(obj, pikepdf.Dictionary) and (
            _text(obj.get("/Type")) in ("/Sig", "/DocTimeStamp") or "/ByteRange" in obj
        ):
            yield obj, None, "Sem vínculo com campo do formulário"


def _ranges(value, data):
    """Calcula o complemento dos pares [início, tamanho] sem somar sobreposições."""
    errors = []
    result = {
        "ByteRange": None,
        "Intervalos fora da cobertura": None,
        "Bytes posteriores": None,
        "Problemas": errors,
    }
    if not isinstance(value, pikepdf.Array):
        errors.append("/ByteRange ausente ou não é uma lista.")
        return result
    if len(value) > 128:
        errors.append("/ByteRange excede o limite de análise de 64 pares.")
        return result
    numbers = [n if type(n) is int else None for n in value]
    result["ByteRange"] = numbers
    if None in numbers:
        errors.append("/ByteRange contém valores que não são inteiros.")
        return result
    if not numbers or len(numbers) % 2:
        errors.append("/ByteRange não contém pares completos de início e tamanho.")
        return result
    if len(numbers) != 4:
        errors.append("Esperavam-se dois intervalos separados por /Contents.")
    if numbers[0] != 0:
        errors.append("A cobertura não começa no primeiro byte.")

    cursor = 0
    gaps = []
    for i in range(0, len(numbers), 2):
        start, length = numbers[i:i + 2]
        end = start + length
        if start < 0 or length <= 0 or end > len(data):
            errors.append(f"Par {i // 2 + 1}: intervalo negativo, vazio ou fora do arquivo.")
            return result
        if start < cursor:
            errors.append(f"Par {i // 2 + 1}: intervalos sobrepostos ou fora de ordem.")
            return result
        if start > cursor:
            gaps.append({"Início": cursor, "Tamanho": start - cursor})
        cursor = end
    result["Bytes posteriores"] = len(data) - cursor
    if cursor < len(data):
        gaps.append({"Início": cursor, "Tamanho": len(data) - cursor})
    result["Intervalos fora da cobertura"] = gaps
    result["Bytes cobertos declarados"] = sum(numbers[1::2])
    if len(numbers) == 4 and numbers[1] == numbers[2]:
        errors.append("Não há lacuna para /Contents.")
    return result


def _matches_contents(data, numbers, contents):
    """A igualdade dos tamanhos não demonstra que a lacuna contém o CMS."""
    _, start, end, _ = numbers
    if (
        end - start != 2 * len(contents) + 2
        or data[start] != ord("<")
        or data[end - 1] != ord(">")
    ):
        return False
    try:
        return binascii.unhexlify(memoryview(data)[start + 1:end - 1]) == contents
    except binascii.Error:
        return False


def _reader(document):
    from pyhanko.pdf_utils.crypt import AuthStatus
    from pyhanko.pdf_utils.reader import PdfFileReader

    reader = PdfFileReader(io.BytesIO(document.data), strict=True)
    if reader.encrypted:
        auth = reader.decrypt(getattr(document, "password", ""))
        if auth.status == AuthStatus.FAILED:
            raise ValueError("Falha ao abrir o PDF criptografado.")
    return reader


def _validate(reader, field, signature, item):
    from pyhanko.pdf_utils.generic import IndirectObject
    from pyhanko.sign.validation import (
        EmbeddedPdfSignature,
        validate_pdf_signature,
        validate_pdf_timestamp,
    )
    from pyhanko_certvalidator import ValidationContext

    # Uma assinatura malformada não deve impedir a leitura das demais.
    field_obj = IndirectObject(*field.objgen, reader).get_object()
    ref = field_obj.raw_get("/V")
    if (ref.idnum, ref.generation) != signature.objgen:
        item["Problemas"].append("Os leitores discordam sobre a referência da assinatura.")
        return
    embedded = EmbeddedPdfSignature(reader, field_obj, item["Campo"])
    if (
        list(embedded.byte_range) != item["ByteRange"]
        or embedded.pkcs7_content != bytes(signature["/Contents"])
    ):
        item["Problemas"].append("Os leitores discordam sobre /ByteRange ou /Contents.")
        return
    context = ValidationContext(allow_fetching=False, revocation_mode="soft-fail")
    if embedded.sig_object_type == "/DocTimeStamp":
        status = validate_pdf_timestamp(embedded, validation_context=context, skip_diff=True)
    else:
        status = validate_pdf_signature(
            embedded, signer_validation_context=context, ts_validation_context=context,
            skip_diff=True,
        )
    item["Cobertura (pyHanko)"] = _COVERAGE[status.coverage.name]
    item["Integridade dos bytes"] = "Íntegros" if status.intact else "Resumo divergente"
    item["Assinatura CMS"] = "Válida" if status.valid else "Inválida"
    item["Validade criptográfica nos intervalos"] = (
        "Válida" if status.valid and status.intact else "Inválida"
    )
    # status.trusted também exige integridade do PDF. Aqui interessa a cadeia.
    if status.valid:
        trusted = status.trust_problem_indic is None and status.validation_path is not None
        item["Confiança no certificado"] = (
            "Cadeia aceita localmente" if trusted else "Confiança não estabelecida"
        )
    if status.trust_problem_indic is not None:
        item["Código de confiança (AdES)"] = status.trust_problem_indic.name
    cert = status.signing_cert
    item["Certificado"] = {
        "Titular": cert.subject.human_friendly,
        "Emissor": cert.issuer.human_friendly,
        "Impressão digital SHA-256": cert.sha256.hex(),
        "Algoritmo de resumo": status.md_algorithm,
    }


def inspect_signatures(document) -> dict:
    """Inventário da revisão visível e verificação offline dos campos assinados."""
    entries, empty, warnings = [], [], []
    report = {
        "Assinaturas": entries,
        "Campos de assinatura vazios": empty,
        "Avisos": warnings,
        "Critério": (
            "Intervalos em bytes a partir de zero. A validade criptográfica se aplica "
            "somente aos intervalos declarados. Bytes posteriores podem ser novas "
            "revisões; não se avalia se as alterações são permitidas. Confiança na "
            "data da análise, com raízes locais e sem consultas externas de revogação."
        ),
    }
    pending = []
    seen = set()
    for signature, field, name in _candidates(document, empty, warnings):
        if signature.is_indirect:
            if signature.objgen in seen:
                continue
            seen.add(signature.objgen)
        item = {
            "Campo": name,
            "Objeto": _reference(signature),
            "Tipo": _text(signature.get("/Type")) or "/Sig",
            "Filtro": _text(signature.get("/Filter")) or "Não informado",
            "Subfiltro": _text(signature.get("/SubFilter")) or "Não informado",
            "Nome declarado": _text(signature.get("/Name")) or "Não informado",
            "Data declarada": _text(signature.get("/M")) or "Não informada",
            "Cobertura (pyHanko)": "Não verificada",
            "Validade criptográfica nos intervalos": "Não verificada",
            "Confiança no certificado": "Não avaliada",
        }
        entries.append(item)
        item.update(_ranges(signature.get("/ByteRange"), document.data))
        errors = item["Problemas"]
        contents = signature.get("/Contents")
        if not isinstance(contents, pikepdf.String):
            errors.append("/Contents ausente ou de tipo incorreto.")
        elif not errors and not _matches_contents(document.data, item["ByteRange"], bytes(contents)):
            errors.append("A lacuna não corresponde a /Contents hexadecimal contínuo.")
        if field is None or not field.is_indirect or not signature.is_indirect:
            errors.append("Verificação requer campo e assinatura com referências indiretas.")
        if not errors:
            pending.append((field, signature, item))

    if not pending:
        return report
    try:
        reader = _reader(document)
    except ImportError:
        warnings.append("pyHanko indisponível. Apenas análise estrutural.")
        return report
    except Exception:
        warnings.append("O pyHanko não conseguiu abrir o PDF original. Apenas análise estrutural.")
        return report
    for field, signature, item in pending:
        try:
            _validate(reader, field, signature, item)
        except Exception:
            # Não apresentar mensagens internas que possam conter dados privados.
            item["Problemas"].append("O pyHanko não pôde validar a assinatura ou o certificado.")
    return report
