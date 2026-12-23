# 02 — Arquitetura e decisões

## Visão em uma figura

```mermaid
flowchart TB
  FE[React SPA :3000 / nginx :80]
  API[FastAPI app.main :8000]
  PG[(PostgreSQL)]
  RD[(Redis broker + GPU lock)]
  WC[worker-cpu -Q celery]
  WG[worker-gpu -Q gpu]
  FS[data/uploads results derivatives peritus_cases]
  PL[PluginRegistry → ForensicPlugin]
  ALG[forensics/ + vendor/ + models/]

  FE -->|JWT /api/v1| API
  API --> PG
  API --> RD
  API --> FS
  RD --> WC
  RD --> WG
  WC --> PL
  WG --> PL
  PL --> ALG
```

Stack confirmada: FastAPI + SQLAlchemy + Celery + Redis + PostgreSQL + React/Vite + Docker Compose. Spec: [`specs/01-architecture.md`](specs/01-architecture.md).

## Estilo arquitetural

**Monolito modular** (ADR-001): um codebase, pacotes internos (`api`, `services`, `core`, `forensics`). Workers são processos do mesmo código, não serviços independentes.

## Camadas (paths)

| Camada | Path | Papel |
|--------|------|-------|
| UI | `src/frontend/` | Páginas, registry de técnicas, cliente HTTP |
| API | `src/backend/api/v1/endpoints/` | Contratos REST |
| App | `src/backend/app/` | `main`, `config`, `celery_app`, `dependencies` |
| Serviços | `src/backend/services/` | Regras de negócio |
| Core | `src/backend/core/` | Plugins, GPU dispatch, LR/typicality |
| Motores 1P | `src/backend/forensics/` | Algoritmos (protegidos) |
| Terceiros | `vendor/` | Código 3P (protegido) |
| ORM | `src/backend/models/` | Entidades |
| Tasks | `src/backend/tasks/` | Celery |

## Decisões importantes

| Decisão | Motivo | Onde ver |
|---------|--------|----------|
| Monolito modular | Deploy local único, menos rede | Spec ADR-001 |
| Filas `celery` vs `gpu` | Isolar VRAM | `core/gpu_inference.py`, `celery_app.py` |
| Custódia seletiva | Jobs exploratórios não poluem a cadeia | Spec jobs + `JobService` |
| Plugins + registry | UI/API desacoplados do algoritmo | `core/forensic_plugin.py` |
| Offline | Conformidade / air-gap institucional | RNF-01 |
| Standby plugins | Reserva no registry; sem nomes ativos | `STANDBY_PLUGIN_NAMES` (vazio) |
| Selo conferido antes de cada elo | Divergência não pode ser selada por cima; só o administrador a reconhece, em elo próprio | `CustodyService.create_record`, [decisões 2026-12-23](developer/DECISOES-2026-12-23.md) |
| Chaves de origem dentro da cadeia | VCP importado é conferido elo a elo pela chave que o assinou; a chave só entra por elo assinado localmente | `services/custody_keyring.py` |
| Selagem única de casos antigos | Startup não cria selo; migração `seal_legacy_cases_v1` roda uma vez | `app/db_migrations.py` |

## Fronteiras

- **Frontend** nunca acessa DB ou disco forense — só `/api/v1`.  
- **Plugin** orquestra; **não** reimplementa o motor (`AGENTS.md` Regra 8).  
- **API ↔ Worker**: Redis + DB + filesystem compartilhado (`data/`, `models/`).

## Fluxo de chamada — análise (visão arquitetural)

```mermaid
sequenceDiagram
  participant UI as Frontend
  participant EP as analysis endpoint
  participant JS as JobService
  participant JR as job_runner
  participant R as Redis/Celery
  participant W as Worker
  participant P as ForensicPlugin

  UI->>EP: POST /analysis
  EP->>JS: submit_job
  JS->>JR: run_job_in_background
  JR->>R: task cpu ou gpu
  R->>W: consome task
  W->>JS: run_job
  JS->>P: analyze(...)
  P-->>W: artefatos / métricas
  W-->>JS: job completed + hashes
  UI->>EP: GET /analysis/{id}
  UI->>EP: POST /analysis/{id}/cancel
```

Sair da tela não encerra o job sozinho. O cliente mantém o job recuperável, retoma o acompanhamento ao voltar à mesma análise e pode cancelar de forma cooperativa. Submissão equivalente em andamento reutiliza o job existente. Leitura por `job_id` exige acesso ao caso. A prévia em `RESULTS_DIR` continua descartável até o perito salvar o derivado.

## Riscos arquiteturais (resumo)

| Risco | Nível | Mitigação |
|-------|-------|-----------|
| Worker GPU ausente | Alto | Monitorar fila; Compose GPU |
| Redis down | Alto | Detectar falha de dispatch; restaurar broker/workers |
| Alterar `forensics/`/`vendor/` | Crítico | Teste de equivalência + aprovação |
| ACL ausente em rota por `job_id` | Crítico | `get_accessible_job` nas rotas de status, resultado, arquivo e cancelamento; teste com dois peritos |
| Custódia mutável no banco | Alto (era Crítico) | Gatilhos negam `UPDATE`/`DELETE`/`TRUNCATE` (SQLite e PostgreSQL, `app/custody_guards.py`); startup não reescreve elos; teste em PostgreSQL real. Pendente: role de execução sem DDL, pois o dono da tabela ainda pode desativar gatilhos |
| Restart ocultando adulteração | Crítico → mitigado | Reconciliação que reassinava cadeias removida; startup não cria selo (selagem única na migração); selo divergente nunca é refeito por cima; `tools/audit_custody_chains.py` + `compare_custody_audits.py` antes/depois de deploy |
| Gatilho removido sem aviso | Alto → mitigado | Banco já migrado sem gatilho grava alerta permanente (`system_alerts`) antes de reinstalar; marca no banco e em arquivo ao lado da chave |
| Rollback para versão anterior aos gatilhos | Crítico → procedimento | `db-pre` não tem gatilhos e a versão antiga reassina cadeias com elo faltando (medido: 60 elos). Instalar `tools/install_custody_guards.py` antes de subir a versão antiga (`docs/deploy/ATUALIZACAO-PRODUCAO.md`) |
| Chave de custódia trocada em silêncio | Alto → mitigado | Sem arquivo de chave e com elos assinados, a API não sobe; impressão digital no log de startup |
| Caso importado sem chave de origem | Médio | Aparece como "chave de origem ausente" (não "comprometido"); administrador informa o VCP original |
| DB e filesystem fora de sincronia | Alto | Backup/restore conjunto + verificação forense |
| Template de produção incompleto | Alto | Completar env, validar Compose e executar smoke antes de dados reais |

## Como verificar

- `GET /health` na API (liveness e probes pontuais; não substitui teste de DB,
  Redis e workers).
- Com Compose: containers `db`, `redis`, `app`, `worker` (e `worker-gpu` se GPU).  
- Listar técnicas: `GET /api/v1/analysis/techniques` (autenticado).

## Próximo

[03 — Mapa do repositório](03-mapa-do-repositorio.md)
