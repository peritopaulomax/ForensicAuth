# 07 — Operação e setup

## Pré-requisitos

- Linux (produção documentada para Linux)  
- Conda (dev) ou Docker  
- PostgreSQL 15 + Redis 7 (Compose ou locais)  
- Opcional: NVIDIA + drivers para worker GPU  

## Ambiente conda (desenvolvimento)

```bash
conda env create -f environment.yml   # name: forensicauth
conda activate forensicauth
pip install -r requirements.txt
# GPU:
pip install -r requirements-gpu.txt
```

## Subir stack em desenvolvimento

### Opção A — processos manuais

1. Infra: `docker compose -f docker-compose.dev.yml up -d` (db :5433, redis :6380 — conferir arquivo).  
2. API:

```bash
cd src/backend
conda activate forensicauth
uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
```

O `.env.example` usa SQLite. Nesse modo, jobs rodam em thread do próprio
uvicorn, mesmo que Redis esteja ativo. Para testar Celery, configure
PostgreSQL e confirme pelos logs qual executor recebeu o job.

3. Worker CPU:

```bash
cd src/backend
celery -A app.celery_app worker -Q celery -l info
```

4. Worker GPU (outra shell, com CUDA):

```bash
export FORENSICAUTH_PROCESS_ROLE=worker-gpu
celery -A app.celery_app worker -Q gpu -c 1 -l info
```

5. Frontend: `npm run dev` em `src/frontend` (:3000).

### Opção B — Compose completo

```bash
docker compose up -d
# serviços: db, redis, app, worker, frontend
```

Essa stack não inclui `worker-gpu`. Técnicas listadas em
`ML_GPU_TECHNIQUES` podem permanecer `pending` até existir consumidor da fila
`gpu`.

### Opção C — Compose GPU

```bash
docker compose -f docker-compose.gpu.yml up -d
# app + worker-cpu + worker-gpu; sem frontend — combine com FE local ou outro compose
```

Produção: [`deploy/INSTALACAO-PROD-WORKERS.md`](deploy/INSTALACAO-PROD-WORKERS.md), [`deploy/ENV-PRODUCTION-TEMPLATE.md`](deploy/ENV-PRODUCTION-TEMPLATE.md), `docker-compose.prod.yml`.

## Docker / Compose — o que é

| Arquivo | Papel |
|---------|-------|
| `docker-compose.yml` | Stack padrão (db, redis, app, worker, frontend) |
| `docker-compose.prod.yml` | Produção + `.env.production` |
| `docker-compose.gpu.yml` | Split CPU/GPU workers + NVIDIA |
| `docker-compose.dev.yml` | Só Postgres/Redis para dev host |
| `Dockerfile` / `Dockerfile.gpu` / `Dockerfile.prod` | Imagens |

> Calibração LR/typicality: ativos em **`reference_data/`**.

## Redis — papéis

1. **Broker Celery** e result backend  
2. **Lock de GPU** (serialização de inferência)  

Sem Redis saudável, enfileiramento em produção falha.

## Filas Celery

| Fila | Worker | Concurrency sugerida |
|------|--------|----------------------|
| `celery` | worker-cpu | >1 possível (cuidado com CPU) |
| `gpu` | worker-gpu | **`-c 1`** |

Tasks GPU usam até 3 retries em condições como lock/VRAM/OOM, com backoff. O
worker usa `acks_late` e rejeita task quando o processo morre. Não existe DLQ
(dead-letter queue) dedicada: depois dos retries, a falha precisa ser
investigada nos logs e no estado do job. Cancelamento: `POST /api/v1/analysis/{job_id}/cancel`. Job `pending` passa a `cancelled` na hora e a task Celery é revogada sem matar o worker. Job `running` só recebe o pedido; o worker interrompe no próximo relatório de progresso. Não use `terminate=True` em worker GPU.

Observar fila GPU: `GET /api/v1/analysis/gpu-queue`. Com `job_id`, a consulta exige acesso ao caso do job. Leitura de status, resultado e arquivos de prévia também exige esse acesso.

Worker remoto: [`deploy/WORKER-REMOTE.md`](deploy/WORKER-REMOTE.md).

## Variáveis e segredos

| Tema | Exemplos |
|------|----------|
| DB | `DATABASE_URL` |
| Redis/Celery | `REDIS_URL`, `CELERY_BROKER_URL` |
| Paths | `UPLOAD_DIR`, `RESULTS_DIR`, `MODELS_DIR` |
| Auth | JWT secret |
| Custody | chaves Ed25519 |
| Role | `FORENSICAUTH_PROCESS_ROLE` |

**Nunca** commitar `.env` real. Use os exemplos somente como ponto de partida.

### Gate de produção

O `.env.production.example` da raiz não fecha sozinho o contrato atual. Antes
de iniciar com dados reais:

1. defina `ENVIRONMENT=production`;
2. preencha `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_DB` e
   `DATABASE_URL`;
3. gere `SECRET_KEY` forte e o par Ed25519 de custódia;
4. restrinja `CORS_ORIGINS` e valide paths/volumes;
5. rode `docker compose -f docker-compose.prod.yml config`;
6. aplique/valide migrações e execute smoke de login, upload, job, derivado,
   ACL entre dois peritos e custódia;
7. prove backup/restore de banco + filesystem.

O template comentado em
[`deploy/ENV-PRODUCTION-TEMPLATE.md`](deploy/ENV-PRODUCTION-TEMPLATE.md) traz o
one-liner de geração das chaves.

## Scripts e automação

| Path | Função |
|------|--------|
| `scripts/diagnose_gpu.py` | Diagnóstico CUDA, dependências e pesos |
| `scripts/download_truvil_weights.py` / `download_vilocal_weights.py` | Downloads automatizados disponíveis |
| `scripts/ingest_synthetic_image_reference.py` | Ingestão de população LR de imagem |
| `scripts/ingest_audio_spoofing_reference.py` | Ingestão de população LR de áudio |
| `scripts/technique/` | Scaffold de técnica (contribuidores) |

O inventário e os exemplos estão em `scripts/README.md`. Downloads cobrem só
parte do catálogo; não suponha que exista `download_<tecnica>_weights.py`.

Infra e workers: use Compose ou os comandos manuais desta página.

## Como verificar

| Check | Comando / ação |
|-------|----------------|
| API viva | `curl http://127.0.0.1:8000/health` |
| DB | login + listar casos |
| Redis/fila | submeter job CPU e ver `running`→`completed` |
| GPU | job ML + `gpu-queue` / logs worker-gpu |
| FE | abrir :3000 ou :80 no Compose |

`/health` prova liveness e alguns capability probes; não prova, sozinho,
conexão PostgreSQL, Redis nem presença de workers. O smoke acima é obrigatório.

## Atenção

- Compose GPU sem frontend → UI “sumiu”.  
- API com role errada fazendo warmup → VRAM desperdiçada.  
- Paths de models diferentes entre API e worker → “técnica indisponível”.
- Falha de publicação Celery pode acionar thread no uvicorn; reinicie o
  processo que realmente detém a VRAM, não apenas “algum worker”.
- DB, uploads e derivados precisam de snapshot conjunto; restore parcial não
  recupera um caso forense.

## Próximo

[09 — ML e artefatos](09-ml-e-artefatos.md) ou [08 — Glossário](08-glossario-e-armadilhas.md)
