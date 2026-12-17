"""Inspetor estrutural de PDF (motor portado do Projeto-REA)."""

__version__ = "0.1.0"

from forensics.pdf.inspector.document import Document, PdfOpenError

__all__ = ["Document", "PdfOpenError", "__version__"]
