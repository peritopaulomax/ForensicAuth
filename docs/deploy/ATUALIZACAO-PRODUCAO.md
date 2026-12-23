# Atualização de versão em produção e reprodutibilidade

Checklist enxuto para fechar uma versão no Git, atualizar **PROD-1** (Docker + workers GPU) e **PROD-2** (workers GPU), e arquivar a fotografia da versão para reprodutibilidade forense.

> Para instalação inicial do zero, veja [INSTALACAO-PROD-WORKERS.md](INSTALACAO-PROD-WORKERS.md).

---

## Regra de versionamento

- **Versão de produção = tag Git `vX.Y.Z`** (ex.: `v0.1.0`, `v0.1.1`).
- O mesmo número `X.Y.Z` deve estar nos dois arquivos abaixo no commit da tag:
  - `src/backend/app/config.py` → `APP_VERSION`
  - `src/frontend/package.json` → `"version"`
- **Quando mudar o número:** só ao fechar um lote para produção (não a cada commit):
  - `X.Y.Z` → `X.Y.(Z+1)`: correções e ajustes compatíveis.
  - `X.Y.Z` → `X.(Y+1).0`: funcionalidade nova compatível.
  - `X.Y.Z` → `(X+1).0.0`: mudança de formato incompatível (pacote VCP, cadeia de custódia).
- **Nunca use `git pull` solto em produção:** todas as máquinas devem fazer checkout explícito da mesma tag `vX.Y.Z`.

---

## 1. Na máquina DEV — fechar o lote e publicar a tag

1. Atualizar `APP_VERSION` (`src/backend/app/config.py`) e `"version"` (`src/frontend/package.json`) para `X.Y.Z`.
2. Commitar, criar a tag anotada e enviar para o GitHub:

```bash
VER=X.Y.Z
git commit -am "release: v${VER}"
git tag -a "v${VER}" -m "Producao v${VER}"
git push origin main
git push origin "v${VER}"
```

*(Opcional: criar a Release no GitHub para `vX.Y.Z` com um resumo curto do que mudou.)*

---

## 2. Na PROD-1 — backup, deploy Docker, workers GPU e arquivamento

```bash
VER=X.Y.Z
cd /opt/forensicauth
mkdir -p "backup/releases/v${VER}"

# 2.1 Backup do banco antes da subida (rede de seguranca para rollback)
docker compose -f docker-compose.prod.yml -f docker-compose.override.yml exec -T db \
  pg_dump -U forensicauth forensicauth | gzip > "backup/releases/v${VER}/db-pre-v${VER}.sql.gz"

# 2.2 Ir exatamente para a tag
git fetch origin --tags
git checkout "v${VER}"
git describe --tags --exact-match   # obrigatorio imprimir vX.Y.Z

# 2.3 Registrar a tag da imagem no .env.production (gravada nos manifestos dos jobs e VCPs)
if grep -q '^FORENSICAUTH_IMAGE_TAG=' .env.production; then
  sed -i "s|^FORENSICAUTH_IMAGE_TAG=.*|FORENSICAUTH_IMAGE_TAG=forensicauth-app:v${VER}|" .env.production
else
  echo "FORENSICAUTH_IMAGE_TAG=forensicauth-app:v${VER}" >> .env.production
fi

# 2.4 Reconstruir e subir Docker (API + worker CPU + frontend)
docker compose -f docker-compose.prod.yml -f docker-compose.override.yml --env-file .env.production up -d --build
# O nginx guarda o IP do app na subida: reinicie o frontend para evitar 502
docker restart forensicauth-frontend-prod

# 2.5 Workers GPU da PROD-1 (rodar pip install somente se requirements*.txt mudou)
# ~/miniconda3/envs/forensicauth/bin/pip install -r requirements.txt -r requirements-gpu.txt
sudo systemctl restart forensicauth-gpu-prod1-3090.service forensicauth-gpu-prod1-ada.service

# 2.6 Arquivar fotografia da versao para reprodutibilidade
IMG_ID=$(docker inspect --format='{{.Image}}' forensicauth-app-prod)
docker tag "$IMG_ID" "forensicauth-app:v${VER}"
docker save "forensicauth-app:v${VER}" | gzip > "backup/releases/v${VER}/forensicauth-app-v${VER}.tar.gz"
echo "$IMG_ID" > "backup/releases/v${VER}/docker-image-id.txt"
sha256sum "backup/releases/v${VER}/forensicauth-app-v${VER}.tar.gz" > "backup/releases/v${VER}/SHA256SUMS.txt"
~/miniconda3/envs/forensicauth/bin/pip freeze > "backup/releases/v${VER}/gpu-conda-pip-freeze-v${VER}.txt"
```

### Auditoria da cadeia de custódia (obrigatória)

A partir da revisão `20261223_custody_guard`, o startup instala gatilhos que negam `UPDATE`/`DELETE`/`TRUNCATE` em `custody_records` e **não reconstrói nem reassina** cadeias. Se a barreira não ficar ativa, a API não sobe (veja o log de `forensicauth-app-prod`).

A partir de `20261223_custody_admin`:

- **O startup não cria selo.** Casos antigos sem selo são selados **uma única vez**, pela migração `seal_legacy_cases_v1` (tabela `custody_migrations`), e só se elos e assinaturas conferirem. Depois disso, um caso com elos e sem selo é falha (`seal_missing`).
- **Selo divergente não é selado por cima.** Se o selo não fecha no último elo (elo removido ou alterado), os eventos seguintes são gravados, o selo antigo fica como estava e o caso aparece comprometido até o administrador registrar a decisão (`POST /api/v1/audit/case/{id}/seal-decision`), que vira um elo próprio com o selo antigo dentro.
- **Gatilho ausente em banco já migrado** gera alerta permanente em `system_alerts` (`custody_guards_missing`) **antes** da reinstalação. O alerta só sai da lista quando o administrador o reconhece com justificativa (`POST /api/v1/audit/system-alerts/{id}/acknowledge`).
- **Chave de custódia:** o log de startup mostra a impressão digital (`SHA256:...`). Ela tem de ser a mesma da subida anterior. Se o arquivo da chave sumir e a base já tiver elos assinados, a API não sobe e não gera chave nova (era essa geração silenciosa que deixava elos com assinatura inválida). `CUSTODY_SIGNING_KEY_FILE` fixa o caminho da chave independentemente de `UPLOAD_DIR`.

Rode a auditoria somente leitura **antes e depois** da subida e compare os relatórios:

```bash
# antes do 2.2
docker exec forensicauth-app-prod python tools/audit_custody_chains.py --json /tmp/custody-audit-pre.json
docker cp forensicauth-app-prod:/tmp/custody-audit-pre.json "backup/releases/v${VER}/custody-audit-pre-v${VER}.json"
# depois do 2.4
docker exec forensicauth-app-prod python tools/audit_custody_chains.py --json /tmp/custody-audit.json
docker cp forensicauth-app-prod:/tmp/custody-audit.json "backup/releases/v${VER}/custody-audit-v${VER}.json"
python src/backend/tools/compare_custody_audits.py \
  "backup/releases/v${VER}/custody-audit-pre-v${VER}.json" "backup/releases/v${VER}/custody-audit-v${VER}.json" \
  --markdown "backup/releases/v${VER}/custody-audit-comparacao-v${VER}.md"
```

**Fora do Docker** (checkout de desenvolvimento), rode a API, os workers e a auditoria com ambiente limpo (`env -i …`) a partir do próprio checkout. `UPLOAD_DIR`, `RESULTS_DIR` ou `PYTHONPATH` herdados de outro shell apontam para outra chave: o relatório sai com `local_key_fingerprint` diferente e todos os casos como `seal_invalid`, sem nada ter mudado no banco. Confira sempre `local_key_fingerprint` do relatório contra a impressão digital da subida anterior antes de interpretar o resultado.

`compare_custody_audits.py` sai com código 1 se algum caso piorou: sumiu, subiu de gravidade, perdeu elo, teve hash de elo existente alterado ou ganhou assinatura inválida. **Caso pior = rollback** (seção abaixo).

Situações e gravidade: `ok` (0); `origin_unconfirmed` e `divergence_acknowledged` (1); `origin_key_missing` (2: caso importado por VCP de versão que não guardava a chave de origem; o administrador recupera enviando o VCP original em `POST /api/v1/cases/{id}/origin-keys`, conferido pelo `package_sha256`); `links_invalid`, `seal_last_record_mismatch`, `seal_missing`, `seal_invalid`, `signatures_invalid` (3). Nada disso deve ser "consertado" alterando elos: compare com o dump `db-pre-v${VER}.sql.gz` e com VCPs exportados antes, e trate como incidente.

### Pesos (`models/`) e referência (`reference_data/`)

Essas pastas ficam fora do Git e fora do Docker (montadas como volume na PROD-1 e vistas via NFS pela PROD-2).

- Se **não** mudaram nessa versão: não faça nada.
- Se mudaram: **faça cópia dos arquivos anteriores** em `backup/releases/` antes de rodar o `rsync` da DEV para a PROD-1, para não quebrar a reprodutibilidade de laudos antigos (os jobs já registram o SHA-256 dos pesos no `runtime_manifest`).

---

## 3. Na PROD-2 — workers GPU remotos

```bash
VER=X.Y.Z
cd /opt/forensicauth
git fetch origin --tags
git checkout "v${VER}"
git describe --tags --exact-match   # obrigatorio imprimir vX.Y.Z

# Rodar pip install somente se requirements*.txt mudou:
# ~/miniconda3/envs/forensicauth/bin/pip install -r requirements.txt -r requirements-gpu.txt
sudo systemctl restart forensicauth-gpu-prod2-3090.service forensicauth-gpu-prod2-ada.service
```

---

## 4. Conferência e limpeza

- **PROD-1:**
  ```bash
  curl -s http://127.0.0.1:8000/health | grep -o '"version":"[^"]*"'
  systemctl is-active forensicauth-gpu-prod1-3090.service forensicauth-gpu-prod1-ada.service
  ```
- **PROD-2:**
  ```bash
  systemctl is-active forensicauth-gpu-prod2-3090.service forensicauth-gpu-prod2-ada.service
  ```
- Copie `backup/releases/vX.Y.Z/` para o backup externo / NAS. Só depois disso limpe imagens antigas do Docker local na PROD-1:
  ```bash
  docker image prune -f
  ```

---

## Rollback rápido (voltar para a versão anterior)

Se algo falhar logo após o deploy da `vX.Y.Z`, volte para `vANT` (ex.: `v0.1.0`):

1. **PROD-1:**
   ```bash
   ANT=0.1.0
   cd /opt/forensicauth
   git checkout "v${ANT}"
   sed -i "s|^FORENSICAUTH_IMAGE_TAG=.*|FORENSICAUTH_IMAGE_TAG=forensicauth-app:v${ANT}|" .env.production
   docker compose -f docker-compose.prod.yml -f docker-compose.override.yml --env-file .env.production up -d --build
   docker restart forensicauth-frontend-prod
   sudo systemctl restart forensicauth-gpu-prod1-3090.service forensicauth-gpu-prod1-ada.service
   ```
   *(Se a versão nova alterou schema do banco, restaure também `backup/releases/v${VER}/db-pre-v${VER}.sql.gz` antes de subir a API.)*

   **Restaurou o `db-pre`? Instale os gatilhos ANTES de subir a versão antiga.** Um dump tirado antes de `20261223_custody_guard` não tem os gatilhos, e versões anteriores (ex.: `e8b175c`) têm, no startup, uma reconciliação que renumera, refaz o hash e **reassina** cadeias com elo faltando, sem avisar. Ordem obrigatória:

   ```bash
   # 1. parar a API; 2. restaurar o dump
   gunzip -c "backup/releases/v${VER}/db-pre-v${VER}.sql.gz" | docker exec -i forensicauth-db-prod psql -U forensicauth forensicauth
   # 3. instalar e conferir a barreira (SQL gerado pela versão nova e guardado no backup)
   python src/backend/tools/install_custody_guards.py --print-sql > "backup/releases/v${VER}/install-custody-guards.sql"   # na subida
   docker exec -i forensicauth-db-prod psql -U forensicauth -v ON_ERROR_STOP=1 forensicauth < "backup/releases/v${VER}/install-custody-guards.sql"
   docker exec forensicauth-db-prod psql -U forensicauth forensicauth -At -c \
     "SELECT count(*) FROM pg_trigger WHERE tgname IN ('trg_custody_no_update_delete','trg_custody_no_truncate') AND tgenabled <> 'D'"   # tem de ser 2
   # 4. só então subir a versão antiga (comandos acima)
   ```

   Medido em cópia (23/12/2026, dump do banco de desenvolvimento, versão `e8b175c`, um elo do meio removido no caso `1234`): **sem** os gatilhos, a versão antiga subiu e reescreveu e reassinou 60 elos em silêncio. **Com** os gatilhos, a reescrita foi negada, a API antiga recusou subir (`custody_records e somente insercao`) e nenhum elo mudou. Com cadeias íntegras ela sobe normalmente e não altera nada. A recusa é proteção, não defeito: não remova os gatilhos para forçar a subida; investigue o caso apontado pela auditoria. As tabelas `custody_migrations` e `system_alerts` não existem no `db-pre` e a versão antiga não as usa.
2. **PROD-2:**
   ```bash
   ANT=0.1.0
   cd /opt/forensicauth
   git checkout "v${ANT}"
   sudo systemctl restart forensicauth-gpu-prod2-3090.service forensicauth-gpu-prod2-ada.service
   ```

---

## Reproduzir uma versão antiga arquivada

Para recriar no futuro a imagem exata de uma versão arquivada (`vX.Y.Z`):

```bash
docker load < forensicauth-app-vX.Y.Z.tar.gz
```

Conferir o SHA-256 contra `SHA256SUMS.txt` e o `docker_image` registrado no `runtime_manifest` do job (ou em `origin.docker_image` no pacote VCP).
