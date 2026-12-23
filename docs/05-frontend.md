# 05 — Frontend

## O que é

SPA em **React 18 + TypeScript + Vite 5** em `src/frontend/`. Consome apenas a API (`/api/v1`) via Axios; em desenvolvimento o Vite faz proxy para `http://127.0.0.1:8000`.

Dependências de app: React Router 6, TanStack Query, Zustand.

## Como sobe

```bash
cd src/frontend
npm install
npm run dev -- --host 0.0.0.0 --port 3000
```

Produção: imagem nginx no Compose (`frontend` service) com **TLS na 443** e redirect **80 → HTTPS**. Certificados em `deploy/ssl/` (ver `deploy/ssl/README.md` e `scripts/generate_frontend_tls_cert.sh`).

## Auth na UI

```mermaid
flowchart LR
  B[AuthBootstrap] --> M[GET /auth/me]
  M -->|ok| S[authStore com user]
  M -->|401| L[ /login]
  L --> P[POST /auth/login]
  P --> T[localStorage va_access_token]
  T --> S
  
```

Arquivos: `store/authStore.ts`, `services/auth.ts`, `services/api.ts` (interceptor Bearer), `ProtectedRoute`.

Rota admin: `/users` com `requiredRole="admin"`.

## Rotas principais

Definidas em `src/App.tsx` (paths aproximados):

| Path | Função |
|------|--------|
| `/login`, `/primeiro-acesso` | Público |
| `/`, `/dashboard` | Lista / dashboard de casos |
| `/cases/new`, `/cases/:caseId`, `/cases/:caseId/edit` | CRUD / detalhe (banner de integridade, paginação, **rótulos de grupo** e **rótulo curto da evidência**) |
| `/analysis`, `/analysis/run` | Hubs de análise |
| `/cases/:caseId/analysis/:techniqueId` | Router de técnica |
| `/cases/:caseId/analysis/image-group/:groupId` | Grupo de imagem |
| `/cases/:caseId/analysis/media-group/:groupId` | Grupo de áudio/vídeo/PDF |
| `/cases/:caseId/analysis/imdl/:methodId` | Método do hub IMDL |
| `/users` | Admin |

## Technique registry (fluxo UI → API)

O mapa **técnica → página React** está em `src/frontend/src/config/techniqueRegistry.tsx`. Seletores e matrizes de análise citam o rótulo curto da evidência; o arquivo original permanece no hover e na legenda.

```mermaid
flowchart TB
  U[Perito escolhe técnica] --> R[techniqueRegistry]
  R --> PG[Página específica]
  PG --> SV[services/analysis.ts]
  SV --> API[POST /api/v1/analysis]
  API --> JOB[polling GET /analysis/id]
  JOB --> UI[mapas / scores / LR]
```

O job ativo fica em `sessionStorage` (`forensicauth:active-analysis`) e no query `job`. Ao voltar à mesma tela, técnica, evidência e parâmetros, a tela retoma o acompanhamento sozinha, sem criar outro job. Enquanto o job roda nesta tela, a navegação interna abre um modal: continuar esperando, abrir o destino em outra aba, sair e cancelar, ou sair e deixar o job seguir. Na troca de evidência, a outra aba abre a mesma técnica com a evidência escolhida e sem o `job` anterior. Se o perito sai e deixa o job seguir, o job entra numa **fila** em `sessionStorage` (`forensicauth:detached-queue`, até 5 itens). A faixa lista todos os jobs em segundo plano com o **rótulo de exame e o nome do arquivo** (`Q1 · arquivo.pdf`), a técnica e o progresso ou status final. Seletores de evidência mostram o mesmo par; eixos e legendas de comparação usam só o rótulo curto quando ele existe. A tela atual solta o acompanhamento: **Processar** e a troca de imagem ficam livres. Jobs novos “deixar seguir” **não apagam** os anteriores. **Voltar** e **Ver resultado** abrem a técnica/evidência/job em **nova aba** (o `sessionStorage` não é compartilhado entre abas; a nova aba retoma pelo `?job=`), para não perder o que está na tela atual — inclusive um resultado ainda não salvo como derivado. **Dispensar** só remove aquele item da fila. Se a fila estiver cheia, o modal avisa e não deixa enfileirar outro. A tela de destino com disparo automático, como a ELA, espera uma ação explícita antes de processar. Fechar ou recarregar a aba durante o processamento dispara o aviso nativo do navegador. Depois que a análise termina, a navegação segue livre: a maior parte do uso é exploratória e o derivado só é salvo quando o resultado importa. Se a troca de imagem ou de tela ficou esperando no modal e o job termina antes da escolha, a troca pedida é aplicada e o próximo **Processar** não reabre o modal. A conclusão não cria custódia; o derivado só existe depois de **Salvar como derivado**.

**Regra:** o `name` do plugin no backend deve casar (ou ter alias) com o ID no registry.

O registry também guarda hints de apresentação (`gpu`, `adminOnly`, `disabled`),
mas a fonte de verdade do despacho é
`src/backend/core/gpu_inference.py::ML_GPU_TECHNIQUES`. Exemplo conhecido:
`prnu` tem `gpu: true` na UI e vai para CPU no backend. A entrada desabilitada
`nfa_vit` reutiliza hoje a metadata bibliográfica de `objectformer`.

### Cards de mídia e hub de áudio

Nas abas Áudio / Vídeo / PDF do caso, os cards vêm de `config/mediaAnalysisGroups.ts` (imagem usa `imageAnalysisGroups.ts`).

Áudio forense (espectrograma, ENF, LTAS, níveis, DC) é **um card** `audio-forense` que abre o hub `__audio_hub__` (`AudioForensicsHub`). Aliases legados `audio-espectral` / `audio-niveis` redirecionam para esse grupo. Deep-links das técnicas `audio_*` forçam grupo/aba no hub (`caseAnalysisNav`), sem página plana no registry. O espectrograma lê a grade STFT em binário (`/analysis/{job}/result/spectrogram-display.bin`) e desenha a janela visível em canvas, com forma de onda, player e seleção de trecho; o JSON `/spectrogram-display` permanece para compatibilidade. Na ampliação, a tela interpola bilinearmente os bins vizinhos; na visão geral, o max-pool preserva picos. A interpolação é só visual e não altera a grade STFT. A seleção no espectrograma cobre tempo e frequência; o canvas pode ser redimensionado arrastando a borda inferior ou direita. A paleta padrão é Magma, com piso −120 dB e teto 0 dB. O visualizador alterna espectrograma principal com oscilograma principal; transporte, zoom, seleção e loop usam ícones típicos de player, com rótulo acessível e atalhos no estilo Ocenaudio/Audition. Ao repetir Play no fim do trecho, o cursor volta ao ponto em que a reprodução começou. Com loop ligado, concluir uma nova seleção reinicia a reprodução em loop a partir do início dessa região. No oscilograma, o zoom deixa de usar só barras min/max: o traço permanece visível e, com ampliação suficiente, cada amostra aparece como ponto. Os botões e atalhos de zoom centram a janela no meio da seleção ativa ou, sem seleção, no cursor de reprodução; a rodinha do mouse amplia no ponto sob o ponteiro.

Casos `storage_mode=peritus`: na execução de técnicas, a UI lista “Arquivos Peritus importados” e materializa Evidence sob demanda a partir do workspace.

## Exclusão destrutiva (evidências, referências, derivados)

Toda exclusão passa por `components/ConfirmDestructiveDeleteModal.tsx` — não há mais `window.confirm` nesse fluxo (diálogo nativo pode ser suprimido pelo navegador em sequência e não mostra impacto).

O modal consulta `POST /cases/{id}/evidences/deletion-preview` e exibe: itens nomeados (5 + "e mais N"), quantos derivados dependem, quais pacotes cairiam na cascata e quais ficam retidos por terem insumo preservado. Regras de apresentação em `lib/deletionImpact.ts` (inclui confirmação por digitação acima de 10 itens).

| Ponto de entrada | Componente |
|------------------|------------|
| Lista de evidências (item e lote) | `pages/CaseDetail.tsx` |
| Referências globais e de plugin | `components/CaseReferencesPanel.tsx` |
| Aba Derivados (item e pacote do mesmo job) | `components/DerivativesPanel.tsx` |

A aba Derivados abre agrupada por job: técnica, insumo, data, procedimento e artefatos do mesmo `source_job_id`. A visão por tipo de arquivo continua disponível como filtro secundário. O nome oficial gravado na custódia não muda; a tela mostra o papel do artefato. Imagens derivadas podem ser copiadas para a área de transferência. Texto e JSON não têm cópia genérica, porque o formato varia entre técnicas.

O estado local é sincronizado pelo **resultado do servidor** (`deleted` + `dependents_deleted`), não por otimismo: falha parcial no lote deixa a lista coerente e mostra o erro. Derivado cujo insumo foi excluído aparece com a marca "insumo excluído".

## Serviços HTTP

Pasta `src/frontend/src/services/`: `api.ts`, `auth.ts`, `cases.ts`, `evidence.ts`, `analysis.ts`, `audit.ts`, `prnu.ts`, `references.ts`, `users.ts`, `caseShares.ts`, `peritus.ts`, …

`baseURL`: `/api/v1`.

## Testes de frontend

- Unit: Vitest (`src/**/*.test.ts(x)`).
- E2E: 12 specs Playwright em `src/frontend/e2e/`, incluindo login, casos,
  upload, áudio, MoE-FFD, catálogo sintético e exclusão com dependentes.

Em specs que mockam a API, registre um catch-all `**/api/v1/**` **antes** das rotas específicas: um 401 de endpoint não mockado dispara o interceptor de logout e redireciona para `/login`.


## Como verificar

1. FE em :3000 e API em :8000.  
2. Login → criar caso → upload.  
3. Abrir Network: requests com `Authorization: Bearer …`.  
4. Confirmar que uma técnica da UI aparece em `/analysis/techniques`.

## Atenção

- Token em `localStorage` → risco XSS; manter CSP e higiene de deps.  
- Registry dessincronizado → página 404 ou técnica “sumida”.  
- Produção sem proxy Vite: nginx deve encaminhar `/api` à API.
- Em produção o nginx do frontend termina TLS (443) e redireciona HTTP→HTTPS; workers remotos não passam por esse nginx.
- `index.html` usa Google Fonts; um ambiente air-gapped precisa servir fontes
  localmente ou aceitar o fallback tipográfico.
- `services/analysis.ts` ainda contém uma chamada legada a `/analysis/jobs`,
  rota que não representa o contrato principal atual.

## Próximo

[06 — Dados e integrações](06-dados-e-integracoes.md)
