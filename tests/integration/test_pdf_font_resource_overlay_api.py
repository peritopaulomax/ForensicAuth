"""E2E API: overlay por recurso de fonte (submit → run_job → result + artefatos)."""

from __future__ import annotations

import uuid
from pathlib import Path

import pikepdf
import pytest


def _helvetica_font(pdf: pikepdf.Pdf):
    return pdf.make_indirect(
        pikepdf.Dictionary(
            {
                "/Type": pikepdf.Name("/Font"),
                "/Subtype": pikepdf.Name("/Type1"),
                "/BaseFont": pikepdf.Name("/Helvetica"),
                "/Encoding": pikepdf.Name("/WinAnsiEncoding"),
            }
        )
    )


def _build_dual_resource_pdf(path: Path) -> None:
    pdf = pikepdf.Pdf.new()
    page = pdf.add_blank_page(page_size=(400, 300))
    page.Resources = pikepdf.Dictionary(
        {
            "/Font": pikepdf.Dictionary(
                {"/TT0": _helvetica_font(pdf), "/C2_8": _helvetica_font(pdf)}
            )
        }
    )
    page.Contents = pdf.make_stream(
        b"BT /TT0 14 Tf 50 220 Td (ORIGINAL_MODEL) Tj "
        b"0 -60 Td /C2_8 14 Tf (EDITED_ACROBAT) Tj ET"
    )
    pdf.save(path)
    pdf.close()


@pytest.mark.integration
class TestPdfFontResourceOverlayApi:
    def test_techniques_lists_pdf_font_overlay(self, client, auth_headers):
        res = client.get("/api/v1/analysis/techniques", headers=auth_headers)
        assert res.status_code == 200
        names = {t["name"] for t in res.json()}
        assert "pdf_font_color_overlay" in names

    def test_e2e_resource_mode_job(
        self, client, auth_headers, db_session, sample_case, test_user, tmp_path, monkeypatch
    ):
        from models.evidence import Evidence
        from services.job_service import JobService

        pdf_path = tmp_path / "dual_resource.pdf"
        _build_dual_resource_pdf(pdf_path)

        evidence = Evidence(
            id=uuid.uuid4(),
            case_id=sample_case.id,
            filename="dual_resource.pdf",
            original_filename="dual_resource.pdf",
            file_path=str(pdf_path),
            file_size=pdf_path.stat().st_size,
            file_type="pdf",
            mime_type="application/pdf",
            sha256="a" * 64,
            uploaded_by=test_user.id,
        )
        db_session.add(evidence)
        db_session.commit()

        monkeypatch.setattr(
            "api.v1.endpoints.analysis.run_job_in_background", lambda _job_id: None
        )

        create = client.post(
            "/api/v1/analysis",
            headers=auth_headers,
            json={
                "evidence_id": str(evidence.id),
                "technique": "pdf_font_color_overlay",
                "parameters": {
                    "opacity": 0.4,
                    "mode": "font",
                    "key_mode": "resource",
                },
            },
        )
        assert create.status_code == 201, create.text
        job_id = create.json()["job_id"]

        JobService(db_session).run_job(uuid.UUID(job_id))
        db_session.expire_all()

        status = client.get(f"/api/v1/analysis/{job_id}", headers=auth_headers)
        assert status.status_code == 200
        assert status.json()["status"] == "completed", status.json()

        result = client.get(f"/api/v1/analysis/{job_id}/result", headers=auth_headers)
        assert result.status_code == 200
        body = result.json()
        assert body.get("success") is True
        assert body.get("mode") == "resource"
        assert int(body.get("fonts_count") or 0) >= 2
        assert "ATENÇÃO" in (body.get("legend_preview") or "")

        pdf_file = client.get(
            f"/api/v1/analysis/{job_id}/result/file?filename=font_overlay.pdf",
            headers=auth_headers,
        )
        assert pdf_file.status_code == 200
        assert pdf_file.headers.get("content-type", "").startswith("application/pdf")
        assert len(pdf_file.content) > 100

        legend = client.get(
            f"/api/v1/analysis/{job_id}/result/file?filename=font_legend.txt",
            headers=auth_headers,
        )
        assert legend.status_code == 200
        legend_text = legend.content.decode("utf-8")
        assert "p1:TT0" in legend_text or "TT0" in legend_text
        assert "C2_8" in legend_text

        csv_file = client.get(
            f"/api/v1/analysis/{job_id}/result/file?filename=font_overlay.csv",
            headers=auth_headers,
        )
        assert csv_file.status_code == 200
        csv_text = csv_file.content.decode("utf-8-sig")
        assert "chave" in csv_text
        assert "ORIGINAL_MODEL" in csv_text or "EDITED_ACROBAT" in csv_text

    def test_e2e_touchup_mode(
        self, client, auth_headers, db_session, sample_case, test_user, tmp_path, monkeypatch
    ):
        from models.evidence import Evidence
        from services.job_service import JobService

        pdf = pikepdf.Pdf.new()
        font = _helvetica_font(pdf)
        page = pdf.add_blank_page(page_size=(400, 300))
        page.Resources = pikepdf.Dictionary(
            {"/Font": pikepdf.Dictionary({"/F1": font})}
        )
        page.Contents = pdf.make_stream(
            b"/TouchUp_TextEdit MP\nBT /F1 12 Tf 40 200 Td (EDITADO) Tj ET\n"
        )
        pdf_path = tmp_path / "touchup.pdf"
        pdf.save(pdf_path)
        pdf.close()

        evidence = Evidence(
            id=uuid.uuid4(),
            case_id=sample_case.id,
            filename="touchup.pdf",
            original_filename="touchup.pdf",
            file_path=str(pdf_path),
            file_size=pdf_path.stat().st_size,
            file_type="pdf",
            mime_type="application/pdf",
            sha256="c" * 64,
            uploaded_by=test_user.id,
        )
        db_session.add(evidence)
        db_session.commit()

        monkeypatch.setattr(
            "api.v1.endpoints.analysis.run_job_in_background", lambda _job_id: None
        )

        create = client.post(
            "/api/v1/analysis",
            headers=auth_headers,
            json={
                "evidence_id": str(evidence.id),
                "technique": "pdf_font_color_overlay",
                "parameters": {"opacity": 0.4, "mode": "touchup"},
            },
        )
        assert create.status_code == 201, create.text
        job_id = create.json()["job_id"]
        JobService(db_session).run_job(uuid.UUID(job_id))
        db_session.expire_all()

        result = client.get(f"/api/v1/analysis/{job_id}/result", headers=auth_headers)
        assert result.status_code == 200
        body = result.json()
        assert body.get("success") is True
        assert body.get("mode") == "touchup"
        assert int(body.get("markers_count") or body.get("fonts_count") or 0) >= 1

        csv_file = client.get(
            f"/api/v1/analysis/{job_id}/result/file?filename=font_overlay.csv",
            headers=auth_headers,
        )
        assert csv_file.status_code == 200

    def test_e2e_family_still_works(
        self, client, auth_headers, db_session, sample_case, test_user, tmp_path, monkeypatch
    ):
        from models.evidence import Evidence
        from services.job_service import JobService

        pdf_path = tmp_path / "simple.pdf"
        _build_dual_resource_pdf(pdf_path)

        evidence = Evidence(
            id=uuid.uuid4(),
            case_id=sample_case.id,
            filename="simple.pdf",
            original_filename="simple.pdf",
            file_path=str(pdf_path),
            file_size=pdf_path.stat().st_size,
            file_type="pdf",
            mime_type="application/pdf",
            sha256="b" * 64,
            uploaded_by=test_user.id,
        )
        db_session.add(evidence)
        db_session.commit()

        monkeypatch.setattr(
            "api.v1.endpoints.analysis.run_job_in_background", lambda _job_id: None
        )

        create = client.post(
            "/api/v1/analysis",
            headers=auth_headers,
            json={
                "evidence_id": str(evidence.id),
                "technique": "pdf_font_color_overlay",
                "parameters": {"opacity": 0.4, "mode": "font", "key_mode": "family"},
            },
        )
        assert create.status_code == 201, create.text
        job_id = create.json()["job_id"]
        JobService(db_session).run_job(uuid.UUID(job_id))
        db_session.expire_all()

        result = client.get(f"/api/v1/analysis/{job_id}/result", headers=auth_headers)
        assert result.status_code == 200
        body = result.json()
        assert body.get("success") is True
        assert body.get("mode") == "family"
