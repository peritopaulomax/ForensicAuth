"""Unit tests for VCP case export/import."""

import uuid
from pathlib import Path

from models.analysis_job import AnalysisJob
from models.case import Case
from models.custody_record import CustodyRecord
from models.evidence import Evidence
from custody_tamper import custody_guards_disabled
from services.case_transfer_service import CaseTransferService
from services.custody_service import CustodyService


class TestCaseTransfer:
    def test_export_validate_roundtrip(
        self, db_session, sample_case, test_user, sample_evidence, tmp_path
    ):
        path = tmp_path / "case.vcp.zip"
        svc = CaseTransferService(db_session)
        CustodyService(db_session).create_record(
            record_type="evidence_upload",
            case_id=sample_case.id,
            evidence_id=sample_evidence.id,
            user_id=test_user.id,
            sha256_input=sample_evidence.sha256,
            sha256_output=sample_evidence.sha256,
            details={"original_filename": sample_evidence.original_filename},
        )

        sample_evidence.file_path = str(
            tmp_path / sample_evidence.original_filename
        )
        Path(sample_evidence.file_path).write_bytes(b"roundtrip-bytes")
        import hashlib

        sample_evidence.sha256 = hashlib.sha256(
            Path(sample_evidence.file_path).read_bytes()
        ).hexdigest()
        db_session.commit()

        out = svc.export_case(sample_case.id, test_user, path)
        assert out.is_file()

        pkg_report = svc.validate_package(path, db=None)
        assert pkg_report["valid"] is True, pkg_report.get("issues")

        case_id = sample_case.id
        with custody_guards_disabled(db_session):
            db_session.query(CustodyRecord).filter(CustodyRecord.case_id == case_id).delete()
        db_session.query(Evidence).filter(Evidence.case_id == case_id).delete()
        db_session.query(Case).filter(Case.id == case_id).delete()
        db_session.commit()

        pre_import = svc.validate_package(path, db=db_session)
        assert pre_import["valid"] is True, pre_import.get("issues")

        result = svc.import_case(path, test_user)
        assert result["chain_valid"] is True
        assert result["evidences_imported"] == 1

        chain = CustodyService(db_session).verify_chain(case_id)
        assert chain["valid"] is True

    def test_validate_detects_tampered_file(
        self, db_session, sample_case, test_user, sample_evidence, tmp_path
    ):
        import hashlib
        import zipfile
        import json

        data = b"tamper-test"
        sample_evidence.file_path = str(tmp_path / "ev.bin")
        Path(sample_evidence.file_path).write_bytes(data)
        sample_evidence.sha256 = hashlib.sha256(data).hexdigest()
        db_session.commit()

        path = tmp_path / "tamper.vcp.zip"
        svc = CaseTransferService(db_session)
        svc.export_case(sample_case.id, test_user, path)

        with zipfile.ZipFile(path, "a") as zf:
            zf.writestr(f"files/{sample_evidence.sha256}", b"altered")

        report = svc.validate_package(path, db=None)
        assert report["valid"] is False

    def _deleted_case_with_package(
        self, db_session, sample_case, test_user, sample_evidence, tmp_path, *, with_job=False
    ):
        import hashlib

        from services.case_deletion_service import CaseDeletionService

        data = b"restore-roundtrip"
        sample_evidence.file_path = str(tmp_path / "ev.bin")
        Path(sample_evidence.file_path).write_bytes(data)
        sample_evidence.sha256 = hashlib.sha256(data).hexdigest()
        db_session.commit()

        custody = CustodyService(db_session)
        custody.create_record(
            record_type="evidence_upload",
            case_id=sample_case.id,
            evidence_id=sample_evidence.id,
            user_id=test_user.id,
            sha256_input=sample_evidence.sha256,
            sha256_output=sample_evidence.sha256,
        )
        if with_job:
            job = AnalysisJob(
                id=uuid.uuid4(),
                evidence_id=sample_evidence.id,
                technique="ela",
                status="completed",
                parameters={},
                created_by=test_user.id,
            )
            db_session.add(job)
            db_session.flush()
            custody.create_record(
                record_type="analysis_completed",
                case_id=sample_case.id,
                evidence_id=sample_evidence.id,
                job_id=job.id,
                user_id=test_user.id,
                details={"technique": "ela"},
            )

        path = tmp_path / "caso.vcp.zip"
        CaseTransferService(db_session).export_case(sample_case.id, test_user, path)
        protocol = sample_case.protocol_number
        CaseDeletionService(db_session).delete_case(sample_case.id, test_user)
        db_session.expire_all()
        assert not Path(sample_evidence.file_path or "/nonexistent").is_file()
        return path, protocol, data

    def _restore_service(self, db_session, tmp_path):
        from app.config import get_settings
        from services.case_restore_service import CaseRestoreService

        settings = get_settings().model_copy(
            update={
                "UPLOAD_DIR": str(tmp_path / "uploads"),
                "DERIVATIVES_DIR": str(tmp_path / "derivatives"),
            }
        )
        return CaseRestoreService(db_session, settings)

    def test_reimport_of_deleted_case_is_refused_with_restore_hint(
        self, db_session, sample_case, test_user, sample_evidence, tmp_path
    ):
        import pytest
        from fastapi import HTTPException

        path, _, _ = self._deleted_case_with_package(
            db_session, sample_case, test_user, sample_evidence, tmp_path
        )
        records_before = (
            db_session.query(CustodyRecord).filter(CustodyRecord.case_id == sample_case.id).count()
        )
        svc = CaseTransferService(db_session)

        report = svc.validate_package(path, db=db_session)
        assert report["valid"] is False
        notice = report["conflicts"]["deleted_case"]
        assert notice["restorable"] is True
        assert notice["case_id"] == str(sample_case.id)
        assert f"por {test_user.username}." in notice["message"]
        assert notice["message"].startswith("Este caso já existe aqui e foi excluído em ")
        assert notice["message"].endswith(
            "Você pode restaurar o caso usando este mesmo pacote."
        )

        with pytest.raises(HTTPException) as exc:
            svc.import_case(path, test_user)
        assert exc.value.status_code == 409
        assert exc.value.detail["deleted_case"]["message"] == notice["message"]

        assert (
            db_session.query(CustodyRecord).filter(CustodyRecord.case_id == sample_case.id).count()
            == records_before
        )

    def test_restore_reactivates_case_and_appends_record(
        self, db_session, sample_case, test_user, sample_evidence, tmp_path
    ):
        import hashlib

        path, protocol, data = self._deleted_case_with_package(
            db_session, sample_case, test_user, sample_evidence, tmp_path, with_job=True
        )
        before = {
            r.id: (r.record_hash, r.system_signature)
            for r in db_session.query(CustodyRecord).filter(CustodyRecord.case_id == sample_case.id)
        }

        result = self._restore_service(db_session, tmp_path).restore_case(
            sample_case.id, path, test_user
        )
        assert result["chain_valid"] is True
        assert result["evidences_restored"] == 1
        assert result["analysis_results_not_restored"] == 1

        db_session.expire_all()
        case = db_session.query(Case).filter(Case.id == sample_case.id).one()
        assert case.deleted_at is None
        assert case.protocol_number == protocol
        assert case.status == "aberto"

        ev = db_session.query(Evidence).filter(Evidence.id == sample_evidence.id).one()
        assert ev.deleted_at is None
        assert hashlib.sha256(Path(ev.file_path).read_bytes()).hexdigest() == ev.sha256
        assert Path(ev.file_path).read_bytes() == data

        chain = (
            db_session.query(CustodyRecord)
            .filter(CustodyRecord.case_id == sample_case.id)
            .order_by(CustodyRecord.chain_sequence)
            .all()
        )
        assert [r.record_type for r in chain] == [
            "evidence_upload",
            "analysis_completed",
            "case_deleted",
            "case_restored",
        ]
        for r in chain[:-1]:
            assert before[r.id] == (r.record_hash, r.system_signature)
        assert chain[-1].details["case_deleted_record_hash"] == chain[-2].record_hash
        assert CustodyService(db_session).verify_chain(sample_case.id)["valid"] is True

    def test_restore_rejects_package_with_altered_file(
        self, db_session, sample_case, test_user, sample_evidence, tmp_path
    ):
        import shutil
        import zipfile

        import pytest
        from fastapi import HTTPException

        path, _, _ = self._deleted_case_with_package(
            db_session, sample_case, test_user, sample_evidence, tmp_path
        )
        sha = db_session.query(Evidence).filter(Evidence.id == sample_evidence.id).one().sha256
        altered = tmp_path / "alterado.vcp.zip"
        with zipfile.ZipFile(path) as src, zipfile.ZipFile(altered, "w") as dst:
            for item in src.infolist():
                payload = b"outro conteudo" if item.filename == f"files/{sha}" else src.read(item)
                dst.writestr(item, payload)

        records_before = (
            db_session.query(CustodyRecord).filter(CustodyRecord.case_id == sample_case.id).count()
        )
        with pytest.raises(HTTPException) as exc:
            self._restore_service(db_session, tmp_path).restore_case(
                sample_case.id, altered, test_user
            )
        assert exc.value.status_code == 422
        assert exc.value.detail["hash_mismatch"][0]["expected"] == sha

        case = db_session.query(Case).filter(Case.id == sample_case.id).one()
        assert case.deleted_at is not None
        assert (
            db_session.query(CustodyRecord).filter(CustodyRecord.case_id == sample_case.id).count()
            == records_before
        )
        upload_dir = tmp_path / "uploads" / str(sample_case.id)
        assert not upload_dir.exists() or not any(upload_dir.iterdir())
        shutil.rmtree(tmp_path / "uploads", ignore_errors=True)

    def test_restore_rejects_package_of_other_case(
        self, db_session, sample_case, test_user, sample_evidence, tmp_path
    ):
        import json
        import zipfile

        import pytest
        from fastapi import HTTPException

        path, _, _ = self._deleted_case_with_package(
            db_session, sample_case, test_user, sample_evidence, tmp_path
        )
        other = tmp_path / "outro.vcp.zip"
        with zipfile.ZipFile(path) as src, zipfile.ZipFile(other, "w") as dst:
            for item in src.infolist():
                payload = src.read(item)
                if item.filename == "case/case.json":
                    case_json = json.loads(payload)
                    case_json["id"] = str(uuid.uuid4())
                    payload = json.dumps(case_json).encode()
                dst.writestr(item, payload)

        with pytest.raises(HTTPException) as exc:
            self._restore_service(db_session, tmp_path).restore_case(
                sample_case.id, other, test_user
            )
        assert exc.value.status_code == 422

    def test_import_creates_stub_jobs_for_custody_refs(
        self, db_session, sample_case, test_user, sample_evidence, tmp_path
    ):
        import hashlib
        from models.analysis_job import AnalysisJob

        data = b"job-stub-import"
        sample_evidence.file_path = str(tmp_path / "ev.bin")
        Path(sample_evidence.file_path).write_bytes(data)
        sample_evidence.sha256 = hashlib.sha256(data).hexdigest()
        db_session.commit()

        job_id = uuid.uuid4()
        job = AnalysisJob(
            id=job_id,
            evidence_id=sample_evidence.id,
            technique="ela",
            status="completed",
            parameters={},
            created_by=test_user.id,
        )
        db_session.add(job)
        db_session.flush()

        svc = CaseTransferService(db_session)
        CustodyService(db_session).create_record(
            record_type="analysis_completed",
            case_id=sample_case.id,
            evidence_id=sample_evidence.id,
            job_id=job.id,
            user_id=test_user.id,
            sha256_output=sample_evidence.sha256,
            details={"technique": "ela"},
        )

        path = tmp_path / "with-job.vcp.zip"
        svc.export_case(sample_case.id, test_user, path)

        case_id = sample_case.id
        with custody_guards_disabled(db_session):
            db_session.query(CustodyRecord).filter(CustodyRecord.case_id == case_id).delete()
        db_session.query(AnalysisJob).filter(AnalysisJob.id == job_id).delete()
        db_session.query(Evidence).filter(Evidence.case_id == case_id).delete()
        db_session.query(Case).filter(Case.id == case_id).delete()
        db_session.commit()

        result = svc.import_case(path, test_user)
        assert result["chain_valid"] is True
        assert db_session.query(AnalysisJob).filter(AnalysisJob.id == job_id).count() == 1

    def test_export_includes_jobs_and_soft_deleted_evidence_in_chain(
        self, db_session, sample_case, test_user, sample_evidence, tmp_path
    ):
        import hashlib
        import zipfile

        data = b"export-meta"
        sample_evidence.file_path = str(tmp_path / "ev.bin")
        Path(sample_evidence.file_path).write_bytes(data)
        sample_evidence.sha256 = hashlib.sha256(data).hexdigest()
        db_session.commit()

        svc = CaseTransferService(db_session)
        CustodyService(db_session).create_record(
            record_type="evidence_upload",
            case_id=sample_case.id,
            evidence_id=sample_evidence.id,
            user_id=test_user.id,
            sha256_input=sample_evidence.sha256,
            sha256_output=sample_evidence.sha256,
        )
        job_id = uuid.uuid4()
        job = AnalysisJob(
            id=job_id,
            evidence_id=sample_evidence.id,
            technique="ela",
            status="completed",
            parameters={},
            created_by=test_user.id,
        )
        db_session.add(job)
        db_session.flush()
        CustodyService(db_session).create_record(
            record_type="analysis_completed",
            case_id=sample_case.id,
            evidence_id=sample_evidence.id,
            job_id=job.id,
            user_id=test_user.id,
            sha256_output=sample_evidence.sha256,
            details={"technique": "ela"},
        )

        path = tmp_path / "meta.vcp.zip"
        svc.export_case(sample_case.id, test_user, path)

        with zipfile.ZipFile(path, "r") as zf:
            names = set(zf.namelist())
            assert "case/analysis_jobs.json" in names
            jobs = __import__("json").loads(zf.read("case/analysis_jobs.json"))
            assert any(j["id"] == str(job_id) for j in jobs)

    def test_soft_deleted_evidence_omits_bytes_and_legacy_manifest_imports(
        self, db_session, sample_case, test_user, sample_evidence, tmp_path
    ):
        import hashlib
        import json
        import zipfile

        from services.evidence_service import EvidenceService

        active = b"active-bytes"
        sample_evidence.file_path = str(tmp_path / "active.bin")
        Path(sample_evidence.file_path).write_bytes(active)
        sample_evidence.sha256 = hashlib.sha256(active).hexdigest()

        deleted_bytes = b"deleted-bytes"
        deleted_sha = hashlib.sha256(deleted_bytes).hexdigest()
        deleted_path = tmp_path / "gone.bin"
        deleted_path.write_bytes(deleted_bytes)
        deleted = Evidence(
            id=uuid.uuid4(),
            case_id=sample_case.id,
            filename="gone.bin",
            original_filename="derivado_limpo.png",
            file_path=str(deleted_path),
            file_size=len(deleted_bytes),
            file_type="imagem",
            mime_type="image/png",
            sha256=deleted_sha,
            uploaded_by=test_user.id,
        )
        db_session.add(deleted)
        db_session.commit()

        custody = CustodyService(db_session)
        for ev in (sample_evidence, deleted):
            custody.create_record(
                record_type="evidence_upload",
                case_id=sample_case.id,
                evidence_id=ev.id,
                user_id=test_user.id,
                sha256_input=ev.sha256,
                sha256_output=ev.sha256,
                details={"original_filename": ev.original_filename},
            )
        EvidenceService(db_session).delete_evidence(
            deleted.id, test_user.id, deletion_reason="user_request"
        )
        assert not deleted_path.is_file()

        path = tmp_path / "with-deletion.vcp.zip"
        svc = CaseTransferService(db_session)
        svc.export_case(sample_case.id, test_user, path)

        with zipfile.ZipFile(path) as zf:
            names = set(zf.namelist())
            assert f"files/{sample_evidence.sha256}" in names
            assert f"files/{deleted_sha}" not in names
            package = json.loads(zf.read("package.json"))
            assert deleted_sha not in package["file_manifest"]
            exported = json.loads(zf.read("case/evidences.json"))
            gone = next(item for item in exported if item["id"] == str(deleted.id))
            assert gone["deleted_at"]

        report = svc.validate_package(path, db=None)
        assert report["valid"] is True, report.get("issues")
        assert any(
            item["evidence_id"] == str(deleted.id)
            for item in report["files"]["omitted_deleted"]
        )

        legacy = tmp_path / "legacy-manifest.vcp.zip"
        with zipfile.ZipFile(path) as src, zipfile.ZipFile(legacy, "w") as dst:
            package = json.loads(src.read("package.json"))
            package["file_manifest"][deleted_sha] = deleted_sha
            for info in src.infolist():
                data = src.read(info.filename)
                if info.filename == "package.json":
                    data = json.dumps(
                        package, sort_keys=True, separators=(",", ":")
                    ).encode()
                dst.writestr(info.filename, data)

        legacy_report = svc.validate_package(legacy, db=None)
        assert legacy_report["valid"] is True, legacy_report.get("issues")

        case_id = sample_case.id
        deleted_id = deleted.id
        active_id = sample_evidence.id
        with custody_guards_disabled(db_session):
            db_session.query(CustodyRecord).filter(CustodyRecord.case_id == case_id).delete()
        db_session.query(Evidence).filter(Evidence.case_id == case_id).delete()
        db_session.query(Case).filter(Case.id == case_id).delete()
        db_session.commit()

        result = svc.import_case(legacy, test_user)
        assert result["chain_valid"] is True
        restored_deleted = db_session.query(Evidence).filter(Evidence.id == deleted_id).one()
        assert restored_deleted.deleted_at is not None
        assert restored_deleted.file_path == ""
        restored_active = db_session.query(Evidence).filter(Evidence.id == active_id).one()
        assert restored_active.deleted_at is None
        assert Path(restored_active.file_path).is_file()

    def test_export_rejects_missing_active_file(
        self, db_session, sample_case, test_user, sample_evidence, tmp_path
    ):
        from fastapi import HTTPException

        sample_evidence.file_path = str(tmp_path / "ausente.bin")
        sample_evidence.sha256 = "b" * 64
        db_session.commit()

        svc = CaseTransferService(db_session)
        try:
            svc.export_case(sample_case.id, test_user, tmp_path / "nope.vcp.zip")
            raised = False
        except HTTPException as exc:
            raised = True
            assert exc.status_code == 400
            assert "foto_original.jpg" in str(exc.detail)
        assert raised

    def test_validate_names_missing_active_file(
        self, db_session, sample_case, test_user, sample_evidence, tmp_path
    ):
        import hashlib
        import zipfile

        data = b"must-be-in-the-zip"
        sample_evidence.file_path = str(tmp_path / "ev.bin")
        Path(sample_evidence.file_path).write_bytes(data)
        sample_evidence.sha256 = hashlib.sha256(data).hexdigest()
        db_session.commit()

        path = tmp_path / "complete.vcp.zip"
        stripped = tmp_path / "stripped.vcp.zip"
        svc = CaseTransferService(db_session)
        svc.export_case(sample_case.id, test_user, path)

        with zipfile.ZipFile(path) as src, zipfile.ZipFile(stripped, "w") as dst:
            for info in src.infolist():
                if info.filename == f"files/{sample_evidence.sha256}":
                    continue
                dst.writestr(info.filename, src.read(info.filename))

        report = svc.validate_package(stripped, db=None)
        assert report["valid"] is False
        assert "foto_original.jpg" in " ".join(report["issues"])

    def test_import_closure_after_custody_record(
        self, db_session, sample_case, test_user, sample_evidence, tmp_path
    ):
        import hashlib

        from models.case_closure import CaseClosure
        from services.case_lifecycle_service import ForensicManifestBuilder

        data = b"closure-roundtrip"
        sample_evidence.file_path = str(tmp_path / "ev.bin")
        Path(sample_evidence.file_path).write_bytes(data)
        sample_evidence.sha256 = hashlib.sha256(data).hexdigest()
        db_session.commit()

        custody = CustodyService(db_session)
        record = custody.create_record(
            record_type="evidence_upload",
            case_id=sample_case.id,
            evidence_id=sample_evidence.id,
            user_id=test_user.id,
            sha256_input=sample_evidence.sha256,
            sha256_output=sample_evidence.sha256,
        )
        manifest = {"case_id": str(sample_case.id), "note": "fecho"}
        closure = CaseClosure(
            id=uuid.uuid4(),
            case_id=sample_case.id,
            closure_sequence=1,
            manifest_json=manifest,
            manifest_sha256=ForensicManifestBuilder.hash_manifest(manifest),
            signature_mode="system",
            system_signature=None,
            signed_by=test_user.id,
            custody_record_id=record.id,
            accepts_additional_signatures="false",
        )
        db_session.add(closure)
        db_session.commit()

        path = tmp_path / "closure.vcp.zip"
        svc = CaseTransferService(db_session)
        svc.export_case(sample_case.id, test_user, path)

        case_id = sample_case.id
        closure_id = closure.id
        record_id = record.id
        db_session.query(CaseClosure).filter(CaseClosure.case_id == case_id).delete()
        with custody_guards_disabled(db_session):
            db_session.query(CustodyRecord).filter(CustodyRecord.case_id == case_id).delete()
        db_session.query(Evidence).filter(Evidence.case_id == case_id).delete()
        db_session.query(Case).filter(Case.id == case_id).delete()
        db_session.commit()

        result = svc.import_case(path, test_user)
        assert result["chain_valid"] is True
        restored = db_session.query(CaseClosure).filter(CaseClosure.id == closure_id).one()
        assert restored.custody_record_id == record_id
