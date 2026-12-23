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

Logo após a subida (2.4), rode a auditoria somente leitura e arquive o relatório junto da versão:

```bash
docker exec forensicauth-app-prod python tools/audit_custody_chains.py --json /tmp/custody-audit.json
docker cp forensicauth-app-prod:/tmp/custody-audit.json "backup/releases/v${VER}/custody-audit-v${VER}.json"
```

Código de saída 0 = todos os casos `ok`. Qualquer outra situação (`links_invalid`, `seal_last_record_mismatch`, `seal_invalid`, `signatures_invalid`) **não deve ser "consertada"**: compare com o dump `db-pre-v${VER}.sql.gz` e com VCPs exportados antes, e trate como incidente. `seal_missing` só aparece se o startup não pôde selar (cadeia inválida); o log informa cada selo criado.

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

   *Voltando para versão anterior a `20261223_custody_guard`:* os gatilhos de custódia continuam no banco. A versão antiga ainda tem a reconciliação de startup que reassinava cadeias inconsistentes; com os gatilhos, essa reescrita é negada e a API antiga **não sobe** se houver cadeia inconsistente. Isso é proteção, não defeito: não remova os gatilhos para forçar a subida. Investigue o caso apontado pela auditoria.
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
