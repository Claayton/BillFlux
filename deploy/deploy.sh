#!/usr/bin/env bash
# Publica uma versão da main na loja. Guia completo: docs/deploy.md
#
#   deploy/deploy.sh <commit>    publica o commit (imagens já montadas pelo GitHub)
#   deploy/deploy.sh --voltar    volta para a versão que rodava antes
#
# O GitHub chama este script por SSH com uma chave que só executa ele: o
# commit chega em SSH_ORIGINAL_COMMAND e a senha do registro, na entrada padrão.
set -Eeuo pipefail
# se a conexão com o GitHub cair no meio, termina mesmo assim
trap '' HUP PIPE

REGISTRO="${BILLFLUX_REGISTRO:-ghcr.io/claayton}"
ESPERA="${BILLFLUX_ESPERA:-90}" # segundos para o sistema responder
MANTER_BACKUPS=10

cd "$(dirname "$(readlink -f "$0")")/.."
COMPOSE=(docker compose -f docker-compose-prod.yml)

diz() { echo "==> $*" || true; }
erro() {
  echo "ERRO: $*" >&2 || true
  exit 1
}

container() { "${COMPOSE[@]}" ps -q "$1" 2>/dev/null | head -n 1; }

# O site e a API respondem? Passa pelo nginx, como um caixa de verdade.
# (/api/auth/csrf só responde depois das migrações e da conexão com o banco.)
responde() {
  local limite=$((SECONDS + ESPERA))
  while ((SECONDS < limite)); do
    if "${COMPOSE[@]}" exec -T web sh -c '
      wget -q -T 5 -O /dev/null http://127.0.0.1/ &&
      wget -q -T 5 -O - http://127.0.0.1/api/auth/csrf | grep -q csrf_token
    ' </dev/null >/dev/null 2>&1; then
      return 0
    fi
    sleep 2
  done
  return 1
}

# Em subshell: a permissão restrita vale só para o backup.
backup() (
  umask 077
  arquivo="backups/billflux-$(date +%Y%m%d-%H%M%S).dump"
  mkdir -p backups
  # shellcheck disable=SC2016 # as variáveis são do container do banco
  "${COMPOSE[@]}" exec -T postgres sh -c \
    'pg_dump -Fc -U "$POSTGRES_USER" -d "$POSTGRES_DB"' </dev/null >"$arquivo.parcial" ||
    erro "o backup do banco falhou. Nada foi alterado."
  # confere se o arquivo abre e se tem mesmo as vendas da loja
  "${COMPOSE[@]}" exec -T postgres pg_restore --list <"$arquivo.parcial" |
    grep -c 'TABLE DATA public orders ' >/dev/null ||
    erro "o backup não tem a tabela de vendas. Nada foi alterado."
  mv "$arquivo.parcial" "$arquivo"
  diz "Backup: $PWD/$arquivo ($(du -h "$arquivo" | cut -f1))"
  # shellcheck disable=SC2012 # nomes gerados aqui, sem caracteres especiais
  ls -1t backups/billflux-*.dump | tail -n +$((MANTER_BACKUPS + 1)) | xargs -r rm -f --
)

# Troca só api e web: o banco não reinicia.
sobe() { "${COMPOSE[@]}" "$@" up -d --no-build --no-deps api web </dev/null; }

volta() {
  docker image inspect billflux-api:anterior billflux-web:anterior >/dev/null 2>&1 ||
    erro "não há versão anterior guardada."
  export BILLFLUX_API_IMAGE=billflux-api:anterior BILLFLUX_WEB_IMAGE=billflux-web:anterior
  # A versão antiga não conhece as migrações da nova e não subiria: por isso
  # volta sem migrar. O banco fica como está (nenhuma venda é apagada).
  sobe -f deploy/compose-sem-migracao.yml && responde
}

publica() {
  local commit="$1" servico id registro
  export BILLFLUX_API_IMAGE="$REGISTRO/billflux-api:$commit"
  export BILLFLUX_WEB_IMAGE="$REGISTRO/billflux-web:$commit"
  "${COMPOSE[@]}" config -q || erro "configuração inválida (confira o .env)."

  backup

  for servico in api web; do
    id="$(container "$servico")"
    [[ -n "$id" ]] || continue
    # só guarda como "anterior" se for outra versão (permite repetir o deploy)
    if [[ "$(docker inspect -f '{{.Config.Image}}' "$id")" != "$REGISTRO/billflux-$servico:$commit" ]]; then
      docker tag "$(docker inspect -f '{{.Image}}' "$id")" "billflux-$servico:anterior"
    fi
  done

  diz "Trocando a versão"
  if sobe && responde; then
    diz "Versão ${commit:0:7} no ar"
    # limpa imagens antigas deste sistema (as em uso não são removidas)
    docker images --format '{{.Repository}}:{{.Tag}}' |
      grep -E "^$REGISTRO/billflux-(api|web):" | grep -v ":$commit\$" |
      xargs -r docker rmi >/dev/null 2>&1 || true
    return 0
  fi

  # O log fica só no servidor: os registros do GitHub Actions são públicos.
  registro="backups/falha-$(date +%Y%m%d-%H%M%S).log"
  "${COMPOSE[@]}" logs --no-color --tail 200 api web >"$registro" 2>&1 </dev/null || true
  echo "A versão nova não respondeu. O motivo está no servidor, em $registro" >&2 || true
  diz "Voltando para a versão anterior"
  volta || erro "a versão anterior TAMBÉM não respondeu. O sistema está fora do ar: veja docs/deploy.md."
  erro "deploy desfeito: a versão anterior está no ar."
}

prepara() {
  local commit="$1" senha="" servico cfg
  [[ "$commit" =~ ^[0-9a-f]{40}$ ]] || erro "informe o commit completo (40 caracteres)."
  # sem isto, uma pasta errada criaria uma loja nova com o banco vazio
  [[ -n "$(container postgres)" ]] ||
    erro "o banco da loja não está rodando a partir desta pasta ($PWD)."
  [[ -z "$(git status --porcelain --untracked-files=no)" ]] ||
    erro "há arquivos alterados à mão nesta pasta. Veja com: git status"

  git fetch -q origin main </dev/null
  git merge-base --is-ancestor "$commit" FETCH_HEAD || erro "este commit não está na main."
  if [[ "$(git rev-parse HEAD)" != "$commit" ]] && git merge-base --is-ancestor "$commit" HEAD; then
    erro "a loja já tem uma versão mais nova. Para voltar, use --voltar."
  fi

  if [[ ! -t 0 ]]; then IFS= read -r -t 10 senha || true; fi
  cfg="$(mktemp -d)"
  # shellcheck disable=SC2064 # expande agora: cfg é local
  trap "rm -rf '$cfg'" EXIT
  if [[ -n "$senha" ]]; then
    docker --config "$cfg" login "${REGISTRO%%/*}" -u github --password-stdin \
      <<<"$senha" >/dev/null 2>&1 || erro "o registro de imagens recusou o acesso."
  fi
  diz "Baixando a versão ${commit:0:7}"
  for servico in api web; do
    docker --config "$cfg" pull -q "$REGISTRO/billflux-$servico:$commit" >/dev/null ||
      erro "não consegui baixar a imagem $servico. Nada foi alterado."
  done
  rm -rf "$cfg"

  git checkout -q --detach "$commit"
  # continua com o script da versão que está sendo publicada
  exec "$PWD/deploy/deploy.sh" --publicar "$commit" </dev/null
}

principal() {
  local acao="${1:-${SSH_ORIGINAL_COMMAND:-}}"
  # uma publicação por vez; a trava passa para o script da versão nova
  if [[ -z "${BILLFLUX_TRAVA:-}" ]]; then
    exec 9>".git/billflux-deploy.lock"
    flock -n 9 || erro "já existe um deploy em andamento."
    export BILLFLUX_TRAVA=1
  fi
  case "$acao" in
    --publicar) publica "$2" ;;
    --voltar)
      volta || erro "a versão anterior não respondeu. Veja docs/deploy.md."
      diz "Versão anterior no ar"
      ;;
    *) prepara "$acao" ;;
  esac
}

principal "$@"
exit
