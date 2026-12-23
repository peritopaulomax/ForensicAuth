# Documentação — ForensicAuth

Manual pedagógico do sistema. Público: quem vai contribuir código ou operar a stack.

> Specs SDD (`docs/specs/`) descrevem contrato.
> Licença do projeto: [`LICENSE`](../LICENSE) (AGPL-3.0). Terceiros: [`THIRD_PARTY.md`](../THIRD_PARTY.md).

## Ordem de leitura sugerida

1. [01 — Visão e negócio](01-visao-e-negocio.md)   
2. [02 — Arquitetura e decisões](02-arquitetura-e-decisoes.md) 
3. [03 — Mapa do repositório](03-mapa-do-repositorio.md) 
4. [04 — Backend](04-backend.md) — API, serviços, plugins, jobs  
5. [05 — Frontend](05-frontend.md) — UI, rotas, chamadas à API  
6. [06 — Dados e integrações](06-dados-e-integracoes.md) — DB, FS, VCP, Peritus  
7. [07 — Operação e setup](07-operacao-e-setup.md) — instalar, Docker, workers  
8. [09 — ML e artefatos](09-ml-e-artefatos.md) — pesos, vendor, LR  
9. [10 — Testes e qualidade](10-testes-e-qualidade.md)  
10. [08 — Glossário e armadilhas](08-glossario-e-armadilhas.md) 

## Roteiro da primeira semana

| Ação | Objetivo | Como verificar |
|-----|----------|----------------|
| 1 | Subir API + FE (ou Compose) e fazer login | `GET /health`; tela `/login` |
| 2 | Criar caso e upload de imagem de teste | Evidência com `sha256` no detalhe do caso |
| 3 | Rodar uma técnica **CPU** (ex.: metadata / ELA) | Job `completed` + artefato em `data/results/` |
| 4 | Entender plugins: ler `ForensicPlugin` + um adapter | Código em `core/forensic_plugin.py` |
| 5 | Ver custódia e verify | Banner de integridade ao abrir o caso; aba custódia / `audit/verify-case-forensic` |
| 6 | Entender o bootstrap de ML antes de testar GPU | Conferir `vendor/`, `models/` e [09 — ML](09-ml-e-artefatos.md) |
| 7 | (Opcional GPU) subir `worker-gpu` e uma técnica ML | `/api/v1/analysis/gpu-queue`; o Compose padrão não inclui worker GPU |
| 8 | Rodar testes default + ler AGENTS.md Regra 8 | `PYTHONPATH=src/backend pytest tests/unit tests/integration -m "not weights and not gpu" -q` |
| 9 | Revisar limites de segurança atuais | Ler [08 — Armadilhas](08-glossario-e-armadilhas.md); testar ACL com dois peritos |

## O que o repositório usa

| Tema | Presente? | Onde aprofundar |
|------|-----------|-----------------|
| Docker / Compose | Sim | [07](07-operacao-e-setup.md), `docker-compose*.yml` |
| PostgreSQL | Sim | [06](06-dados-e-integracoes.md), [07](07-operacao-e-setup.md) |
| Celery CPU / GPU | Sim | [04](04-backend.md), [07](07-operacao-e-setup.md) |
| Redis (broker + lock) | Sim | [07](07-operacao-e-setup.md) |
| ML / checkpoints | Sim | [09](09-ml-e-artefatos.md), `models/` |
| Vendor / forks | Sim | [09](09-ml-e-artefatos.md), `vendor/` |
| TDD / testes | Sim | [10](10-testes-e-qualidade.md) |
| Scripts / automação | Sim, cobertura parcial | [07](07-operacao-e-setup.md), `scripts/README.md` |

## Outras pastas em `docs/` 
| Pasta | Público | Conteúdo |
|-------|---------|----------|
| [`public/`](public/) | Ops / peritos | Custódia, VCP, arquitetura |
| [`deploy/`](deploy/) | SRE | Instalação produção, [atualização de versão](deploy/ATUALIZACAO-PRODUCAO.md), env, workers GPU remoto, migração GPU |
| [`developer/`](developer/) | Contribuidores | Visão, guia, scaffold de técnicas |
| [`specs/`](specs/) | Devs / SDD | Overview e módulos |
| [`references/`](references/) | Científico | Papers IMDL etc. |

Lab local não versionado: `DOCS_DEV_NOGIT/` na raiz do clone.

Relatório da integração atual:
[`RELATORIO-GERACAO-DOCUMENTACAO.md`](RELATORIO-GERACAO-DOCUMENTACAO.md).
