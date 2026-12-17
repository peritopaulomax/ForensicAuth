"""Verifica o inspetor sem subir a interface."""

import shutil

from forensics.pdf.inspector.document import Document, demo_pdf


def json_labels(node) -> list[str]:
    labels = [node.get("label", "")]
    for child in node.get("children") or []:
        labels.extend(json_labels(child))
    return labels


def main() -> None:
    assert shutil.which("jbig2dec"), "jbig2dec não está no ambiente projeto-rea"
    data = demo_pdf()
    document = Document.open_bytes(data, "exemplo.pdf")
    summary = document.summary()
    assert summary["pages"] == 1, summary
    assert summary["info"].get("Title") == "Documento de exemplo"
    assert document.security()["encrypted"] is False
    tree = document.tree()
    labels = [child["label"] for child in tree["children"]]
    assert any(label.startswith("Páginas") for label in labels)
    assert any(label.startswith("Imagens") for label in labels)
    assert document.images, "a imagem de exemplo não entrou na página"
    image = document.images[0]
    payload, content_type = document.image_bytes(image["num"], image["gen"])
    assert payload.startswith(b"\x89PNG"), content_type
    content = document.page_content(0)
    assert "Hello PDF" in content, content
    tokens = document.page_detail(0)["tokens"]
    assert any(token.get("v") == "Tj" and token.get("d") for token in tokens)
    hierarchy = document.hierarchy()
    labels = json_labels(hierarchy)
    assert any(label.startswith("Page 1") for label in labels), labels
    hits = document.search("Hello")
    assert hits, "a busca não achou o texto da página"
    xref = document.xref()
    assert any(row["kind"] for row in xref)
    view = document.object_view(image["num"], image["gen"])
    assert view["is_image"] is True
    assert view["refs_from"], "a página deveria referenciar a imagem"
    labels = json_labels(hierarchy)
    assert any("Capítulo" in label for label in labels), labels
    assert any("ImInner" in label for label in labels), labels
    assert any("Máscara" in label for label in labels), labels
    assert any(label.startswith("Campo Nome") for label in labels), labels
    assert any("Nota de exemplo" in label for label in labels), labels
    assert any("Camada" in label and "ligada" in label for label in labels), labels
    roles = {item["role"] for item in document.images}
    assert {"imagem", "máscara", "inline"} <= roles, roles
    assert any("Fm1" in item["path"] and item["role"] == "imagem" for item in document.images)
    for item in document.images:
        if item["inline"] is None:
            payload, _kind = document.image_bytes(item["num"], item["gen"])
        else:
            payload = document.inline_png(item["inline"])
        assert payload.startswith(b"\x89PNG"), item
    assert any(item["name"] == "/ImBit" or item["name"].endswith("ImBit") for item in document.images)
    binary = document.search("MARCA_BINARIA")
    assert any(hit["where"] == "stream decodificado" for hit in binary), binary
    assert document.warnings, "a abertura não registrou a interpretação"
    assert document.recovered is False
    for key, obj in document.by_id.items():
        if not hasattr(obj, "read_bytes"):
            continue
        try:
            raw = obj.read_bytes()
        except Exception:
            continue
        if b"Tj" in raw:
            tokens = document.object_view(key[0], key[1])["tokens"]
            assert any(token.get("v") == "Tj" and token.get("d") for token in tokens)
            break
    else:
        raise AssertionError("nenhum stream de conteúdo foi colorido")
    document.close()
    _search_is_not_capped()
    _broken_xref_is_visible()
    print("selftest ok", summary["objects"], "objetos")


def _search_is_not_capped() -> None:
    import pikepdf

    pdf = pikepdf.Pdf.new()
    pdf.add_blank_page(page_size=(100, 100))
    pdf.Root["/Alvos"] = pikepdf.Array(
        [pdf.make_indirect(pikepdf.String(f"ALVO {index}")) for index in range(120)]
    )
    output = __import__("io").BytesIO()
    pdf.save(output)
    document = Document.open_bytes(output.getvalue(), "muitos.pdf")
    hits = [hit for hit in document.search("ALVO") if hit["num"] is not None]
    assert len(hits) >= 120, len(hits)
    document.close()


def _broken_xref_is_visible() -> None:
    raw = _classic_pdf()
    intact = Document.open_bytes(raw, "classico.pdf")
    assert intact.stored_report()["rows"], "a xref clássica não apareceu na vista gravada"
    intact.close()
    broken = bytearray(raw)
    xref_at = broken.find(b"xref")
    # Troca o deslocamento do objeto 1 para um ponto fora do arquivo.
    broken[xref_at + 29] = ord("9")
    document = Document.open_bytes(bytes(broken), "quebrado.pdf")
    assert document.recovered or any("reparo" in item.lower() or "xref" in item.lower() for item in document.warnings)
    assert document.stored_report()["rows"], "o arquivo quebrado perdeu a vista gravada"
    document.close()


def _classic_pdf() -> bytes:
    body = b"%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n2 0 obj<</Type/Pages/Count 0/Kids[]>>endobj\n"
    xref_at = len(body)
    xref = (
        b"xref\n0 3\n"
        b"0000000000 65535 f \n"
        + f"{9:010d} 00000 n \n".encode()
        + f"{body.find(b'2 0 obj'):010d} 00000 n \n".encode()
        + b"trailer<</Size 3/Root 1 0 R>>\nstartxref\n"
        + str(xref_at).encode()
        + b"\n%%EOF\n"
    )
    return body + xref


if __name__ == "__main__":
    main()
