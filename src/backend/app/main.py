"""FastAPI application entry point."""

import asyncio
import contextlib
import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI

logger = logging.getLogger(__name__)
from fastapi.middleware.cors import CORSMiddleware

from app.config import get_settings
from app.database import engine, Base
from app.db_migrations import (
    ensure_analysis_job_progress_columns,
    ensure_analysis_job_reproducibility_columns,
    ensure_case_custody_seal_columns,
    ensure_case_soft_delete_columns,
    ensure_custody_admin_tables,
    ensure_case_storage_mode_column,
    ensure_migrate_analista_to_perito,
    ensure_migrate_em_andamento_to_aberto,
    ensure_custody_chain_sequence_column,
    ensure_custody_immutability_guards,
    ensure_custody_job_fk_on_delete_set_null,
    ensure_custody_lifecycle_tables,
    ensure_custody_signing_columns,
    ensure_evidence_file_size_bigint,
    ensure_evidence_soft_delete_columns,
    ensure_password_set_column,
    ensure_refresh_tokens_table,
    seal_legacy_cases_once,
)

settings = get_settings()


def _run_alembic_upgrade() -> None:
    """Run Alembic migrations in production environments."""
    import subprocess
    import sys

    from app.config import get_settings

    alembic_ini = Path(__file__).resolve().parents[3] / "alembic.ini"
    if not alembic_ini.is_file():
        logger.warning("alembic.ini nao encontrado; pulando migracoes")
        return
    try:
        subprocess.run(
            [sys.executable, "-m", "alembic", "-c", str(alembic_ini), "upgrade", "head"],
            check=True,
            cwd=str(alembic_ini.parent),
            capture_output=True,
            text=True,
        )
        logger.info("Migracoes Alembic aplicadas com sucesso")
    except subprocess.CalledProcessError as exc:
        logger.error("Falha ao aplicar migracoes Alembic: %s", exc.stderr)
        raise RuntimeError("Falha em migracoes Alembic") from exc


def _log_custody_signing_key() -> None:
    """Falha cedo se a chave local sumiu e o banco ja tem elos assinados."""
    from services.custody_signing_service import CustodySigningService, format_fingerprint

    signing = CustodySigningService()
    logger.warning("Chave de custodia desta instalacao: %s", format_fingerprint(signing.fingerprint))


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Application lifespan events."""
    if settings.ENVIRONMENT == "production":
        _run_alembic_upgrade()
    else:
        # Non-production: create schema from models (Alembic runs in production).
        Base.metadata.create_all(bind=engine)

    # Idempotent column/table backfills for existing databases.
    ensure_password_set_column(engine)
    ensure_evidence_soft_delete_columns(engine)
    ensure_evidence_file_size_bigint(engine)
    ensure_case_soft_delete_columns(engine)
    ensure_custody_job_fk_on_delete_set_null(engine)
    ensure_custody_chain_sequence_column(engine)
    ensure_custody_signing_columns(engine)
    ensure_custody_admin_tables(engine)
    ensure_custody_immutability_guards(engine)
    ensure_custody_lifecycle_tables(engine)
    ensure_refresh_tokens_table(engine)
    ensure_analysis_job_progress_columns(engine)
    ensure_analysis_job_reproducibility_columns(engine)
    ensure_case_storage_mode_column(engine)
    ensure_case_custody_seal_columns(engine)
    # Uma unica vez por banco; depois, selo ausente com elos e falha da verificacao.
    seal_legacy_cases_once(engine)
    _log_custody_signing_key()
    ensure_migrate_analista_to_perito(engine)
    ensure_migrate_em_andamento_to_aberto(engine)

    from core.preview_cleanup_scheduler import start_daily_preview_cleanup

    cleanup_task = start_daily_preview_cleanup(settings)
    try:
        yield
    finally:
        if cleanup_task is not None:
            cleanup_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await cleanup_task
        engine.dispose()


app = FastAPI(
    title=settings.APP_NAME,
    version=settings.APP_VERSION,
    debug=settings.DEBUG,
    lifespan=lifespan,
)

cors_methods = ["GET", "POST", "PUT", "DELETE", "OPTIONS"]
cors_headers = ["*"]
if settings.ENVIRONMENT == "production":
    cors_methods = ["GET", "POST", "PUT", "DELETE", "OPTIONS"]
    cors_headers = [
        "Authorization",
        "Content-Type",
        "X-Requested-With",
    ]

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=cors_methods,
    allow_headers=cors_headers,
)


@app.get("/health")
def health_check():
    def _probe(import_fn):
        """Run a capability probe; optional ML deps may be absent in slim images."""
        try:
            return import_fn()
        except Exception as exc:
            return {"available": False, "reason": str(exc)}

    def _zero_grid():
        from core.technique_runtime import technique_runtime_status

        ok, reason = technique_runtime_status("zero_grid")
        return {"available": ok, "reason": reason or None}

    def _effort():
        from forensics.effort.effort_warmup import effort_warmup_status

        return effort_warmup_status()

    def _safe():
        from forensics.safe.safe_warmup import safe_warmup_status

        return safe_warmup_status()

    return {
        "status": "ok",
        "version": settings.APP_VERSION,
        "capabilities": {
            "zero_grid": _probe(_zero_grid),
            "effort_warmup": _probe(_effort),
            "safe_warmup": _probe(_safe),
        },
    }


from api.v1.endpoints import (
    auth,
    analysis,
    audit,
    evidences,
    cases,
    users,
    prnu,
    references,
    case_shares,
    case_transfer,
    peritus_transfer,
    pdf_inspector,
    hex_inspector,
)

app.include_router(auth.router, prefix="/api/v1/auth", tags=["auth"])
app.include_router(users.router, prefix="/api/v1", tags=["users"])
app.include_router(case_shares.router, prefix="/api/v1", tags=["case-shares"])
app.include_router(case_transfer.router, prefix="/api/v1", tags=["case-transfer"])
app.include_router(peritus_transfer.router, prefix="/api/v1", tags=["peritus-transfer"])
app.include_router(cases.router, prefix="/api/v1", tags=["cases"])
app.include_router(evidences.router, prefix="/api/v1", tags=["evidences"])
app.include_router(analysis.router, prefix="/api/v1", tags=["analysis"])
app.include_router(
    pdf_inspector.router, prefix="/api/v1/pdf-inspector", tags=["pdf-inspector"]
)
app.include_router(
    hex_inspector.template_router, prefix="/api/v1/hex-inspector", tags=["hex-inspector"]
)
app.include_router(
    hex_inspector.router, prefix="/api/v1/hex-inspector", tags=["hex-inspector"]
)
app.include_router(references.router, prefix="/api/v1", tags=["references"])
app.include_router(prnu.router, prefix="/api/v1", tags=["prnu"])
app.include_router(audit.router, prefix="/api/v1", tags=["audit"])
