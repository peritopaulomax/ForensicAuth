"""Tests for per-evidence short labels (Q1, R1, PDF1)."""

import io

from models.custody_record import CustodyRecord
from services.evidence_classification import evidence_item_label
from services.evidence_service import EvidenceService, EvidenceUploadError


def _jpeg(tag: bytes) -> bytes:
    return b"\xff\xd8\xff\xe0\x00\x10JFIF" + tag


class TestEvidenceLabel:
    def test_upload_auto_assigns_q_labels(self, db_session, sample_case, test_user, tmp_path):
        service = EvidenceService(db_session)
        first = service.upload_evidence(
            case_id=sample_case.id,
            filename="longo_nome_a.jpg",
            mime_type="image/jpeg",
            file_obj=io.BytesIO(_jpeg(b"a")),
            uploaded_by=test_user.id,
            extra_metadata={"questioned_group_label": "Lote A"},
        )
        second = service.upload_evidence(
            case_id=sample_case.id,
            filename="longo_nome_b.jpg",
            mime_type="image/jpeg",
            file_obj=io.BytesIO(_jpeg(b"b")),
            uploaded_by=test_user.id,
            extra_metadata={"questioned_group_label": "Lote A"},
        )
        assert evidence_item_label(first) == "Q1"
        assert evidence_item_label(second) == "Q2"
        assert first.original_filename == "longo_nome_a.jpg"

    def test_upload_auto_assigns_r_labels_for_references(
        self, db_session, sample_case, test_user
    ):
        service = EvidenceService(db_session)
        questioned = service.upload_evidence(
            case_id=sample_case.id,
            filename="q.jpg",
            mime_type="image/jpeg",
            file_obj=io.BytesIO(_jpeg(b"q")),
            uploaded_by=test_user.id,
        )
        reference = service.upload_evidence(
            case_id=sample_case.id,
            filename="r.jpg",
            mime_type="image/jpeg",
            file_obj=io.BytesIO(_jpeg(b"r")),
            uploaded_by=test_user.id,
            extra_metadata={
                "is_reference": True,
                "reference_scope": "global",
                "reference_type": "imagem",
                "reference_group_label": "Cams",
            },
        )
        assert evidence_item_label(questioned) == "Q1"
        assert evidence_item_label(reference) == "R1"

    def test_explicit_label_and_duplicate_rejected(
        self, db_session, sample_case, test_user
    ):
        service = EvidenceService(db_session)
        service.upload_evidence(
            case_id=sample_case.id,
            filename="doc.pdf",
            mime_type="application/pdf",
            file_obj=io.BytesIO(b"%PDF-1.4\n%one"),
            uploaded_by=test_user.id,
            evidence_label="PDF1",
        )
        try:
            service.upload_evidence(
                case_id=sample_case.id,
                filename="doc2.pdf",
                mime_type="application/pdf",
                file_obj=io.BytesIO(b"%PDF-1.4\n%two"),
                uploaded_by=test_user.id,
                evidence_label="pdf1",
            )
            raise AssertionError("duplicate label should fail")
        except EvidenceUploadError as exc:
            assert "ja usado" in str(exc)

    def test_upload_endpoint_returns_evidence_label(
        self, client, sample_case, auth_headers
    ):
        response = client.post(
            "/api/v1/evidences/upload",
            data={"case_id": str(sample_case.id), "group_label": "Camera A"},
            files={"file": ("CCCCCCCCCCCCC.jpg", io.BytesIO(_jpeg(b"api")), "image/jpeg")},
            headers=auth_headers,
        )
        assert response.status_code == 201
        body = response.json()
        assert body["evidence_label"] == "Q1"
        assert body["original_filename"] == "CCCCCCCCCCCCC.jpg"
        assert body["extra_metadata"]["evidence_label"] == "Q1"
        assert body["group_label"] == "Camera A"

    def test_patch_evidence_label_creates_custody(
        self, client, db_session, sample_case, auth_headers
    ):
        upload = client.post(
            "/api/v1/evidences/upload",
            data={"case_id": str(sample_case.id), "group_label": "Lote"},
            files={"file": ("p.jpg", io.BytesIO(_jpeg(b"patch")), "image/jpeg")},
            headers=auth_headers,
        )
        assert upload.status_code == 201
        eid = upload.json()["id"]
        assert upload.json()["evidence_label"] == "Q1"

        patched = client.patch(
            f"/api/v1/evidences/{eid}/evidence-label",
            json={"evidence_label": "PDF1"},
            headers=auth_headers,
        )
        assert patched.status_code == 200
        assert patched.json()["evidence_label"] == "PDF1"
        assert patched.json()["original_filename"] == "p.jpg"

        records = (
            db_session.query(CustodyRecord)
            .filter(
                CustodyRecord.case_id == sample_case.id,
                CustodyRecord.record_type == "evidence_label_changed",
            )
            .all()
        )
        assert len(records) == 1
        assert records[0].details["old_evidence_label"] == "Q1"
        assert records[0].details["new_evidence_label"] == "PDF1"

    def test_assign_missing_labels_for_legacy_rows(
        self, client, db_session, sample_evidence, sample_case, auth_headers
    ):
        assert evidence_item_label(sample_evidence) == ""
        response = client.post(
            f"/api/v1/cases/{sample_case.id}/evidences/assign-evidence-labels",
            headers=auth_headers,
        )
        assert response.status_code == 200
        body = response.json()
        assert len(body) == 1
        assert body[0]["id"] == str(sample_evidence.id)
        assert body[0]["evidence_label"] == "Q1"
        db_session.refresh(sample_evidence)
        assert evidence_item_label(sample_evidence) == "Q1"
