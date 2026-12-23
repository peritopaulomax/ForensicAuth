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
| `/cases/:caseId/analysis/hex_inspector` | Painel hexadecimal, em tela cheia (`?evidence=`, `offset=`, `length=`) |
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

## Painel hexadecimal

É um instrumento, não uma técnica: abre em tela cheia para qualquer evidência ou derivado, somente leitura. Spec: `docs/specs/modules/17-painel-hexadecimal-forense.md`; estado e pendências: `17-entrega-painel-hexadecimal.md`.

**Como se abre**

- Botão **Abrir no hexadecimal** em cada evidência e derivado, e junto da evidência selecionada nas técnicas.
- **Ver nos bytes** em achado ou campo com posição (parsers Opus e MP3, ISO BMFF, JPEG e Inspetor PDF), já com o trecho selecionado.
- Use sempre `HexJumpLink` (`components/hex/HexJumpLink.tsx`) ou `useOpenInHex` (`components/hex/hexNav.ts`). Eles guardam a tela de origem para o botão Voltar; um `<a href>` comum perde esse retorno.

**Componentes** (`src/frontend/src/components/hex/`)

| Arquivo | Papel |
|---|---|
| `HexWorkbench` | Disposição, seleção única e atalhos |
| `HexHeader`, `HexToolbar`, `HexFileChooser` | Arquivo e situação da leitura; navegação, busca, cor e template; troca de arquivo |
| `StructureTree`, `HexGrid`, `HexMinimap`, `FieldInspector` | Árvore, bytes, mapa do arquivo e valor do campo |
| `HexDock`, `dock/AnalysisTabs`, `dock/TemplateTab` | Achados, linha do tempo, entropia, histograma, repetições, comparação, marcações, busca, quadro de prova e templates |
| `hexApi.ts`, `hexData.ts` | Chamadas a `/hex-inspector` e cache de bytes em blocos |

**Regras**

- Uma seleção governa árvore, bytes, inspetor, mapa e abas. Selecionar um byte não recarrega estrutura nem achados.
- O topo nunca conclui além do que foi lido: "Leitura parcial" com o ponto examinado, "Estrutura identificada" com o percentual não detalhado, ou "Tudo identificado" só quando todo byte foi interpretado (`coverageText`).
- XML e JSON abrem em árvore aninhada, já expandida, com cor por tipo e botões Expandir e Recolher. Clicar em qualquer byte, inclusive chaves, vírgulas e marcações, leva ao item dono dele.
- PDF abre em segmentos físicos, na ordem do arquivo: cabeçalho, objetos numerados, streams, tabela xref, trailer, startxref e `%%EOF`. A leitura lógica (páginas, fontes, revisões) é do Inspetor PDF e não se repete aqui.
- WAV, AVI e outros RIFF (como WebP) abrem em blocos com os campos lidos. No AVI, cada quadro tem tempo e alimenta a linha do tempo e a busca por repetições.
- TIFF, GIF, JPEG 2000, WebP, FLAC, AAC, AMR, MPEG-TS, Matroska/WebM, WMA/WMV e ZIP (DOCX, XLSX e outros) têm leitor próprio em `binary_map/readers/`. As propriedades do documento Office vêm do conteúdo descomprimido: aparecem sem posição.
- Template não aprovado mostra faixa na tela e marca no quadro de prova. O autor usa o próprio rascunho; o administrador aprova ou devolve.
- A aba Templates tem um editor de `.ksy` (`KsyEditor`), com número de linha e a linha do erro marcada. Não há mais edição por tabela nem o botão "Criar campo da seleção": os templates feitos por ali já eram `.ksy` e abrem no editor. Texto não salvo sobrevive à troca de aba, mas não ao fechamento da página. "Novo template" e o guia vêm de `components/hex/ksy/*.ksy`, e `test_hex_ksy.py` confere os dois no motor.
- O autor exclui o próprio template enquanto ele não foi aprovado. Aprovado, só o administrador retira de uso: o registro fica no banco com estado `retired`. Derivados salvos não dependem disso, porque a receita leva o texto do template.
- A aba Templates importa e baixa `.ksy` (linguagem Kaitai Struct) e oferece modelos prontos em `forensics/binary_map/templates/modelos`. São pontos de partida: a leitura automática é feita em Python e confere mais coisas. O motor recusa `imports`, `process` e tipos opacos, com a linha do erro.
- Quando os dados não batem com o template, a leitura para ali, mantém o que já leu e mostra a posição, o motivo e a linha. Onde dois campos cobrem o mesmo byte, a tela mostra o menor.
- Explorar não grava nada. **Salvar em derivados** é a única saída do painel: chama `POST /hex-inspector/{id}/export`, que promove os arquivos e registra `derivative_saved`. Há um job `hex_inspector` por leitura (arquivo e versão do leitor), criado no primeiro salvamento; cada derivado guarda a própria receita em `parameters` (`services/hex_export_service.py`). As imagens são desenhadas no servidor, a partir da evidência. O mesmo pedido não cria segunda cópia.
- A explicação de cada campo fica em `forensics/binary_map/explain.py`, uma tabela por formato.
- A primeira abertura de um arquivo cria um índice em `RESULTS_DIR/hex-index`. Ele é descartável; marcações e templates ficam no banco.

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
- As fontes (DM Sans e JetBrains Mono) vêm dos pacotes `@fontsource`; a interface
  não busca fontes na internet.
- `services/analysis.ts` ainda contém uma chamada legada a `/analysis/jobs`,
  rota que não representa o contrato principal atual.

## Próximo

[06 — Dados e integrações](06-dados-e-integracoes.md)
