# Deploy automático

O que acontece quando um commit entra na `main`:

1. O GitHub roda os testes. Se algum falhar, para aqui.
2. Monta as imagens da API e do site e guarda no GHCR (registro do GitHub).
3. **Espera a sua aprovação** (ambiente `producao`).
4. Entra no servidor por SSH e roda `deploy/deploy.sh`, que:
   - faz o backup do banco em `backups/` (guarda os 10 últimos);
   - troca a API e o site, sem reiniciar o banco;
   - confere se o sistema respondeu. Se não, volta para a versão anterior.

Aprove com a loja parada: na troca o sistema fica fora do ar por alguns
segundos. Uma NFC-e em andamento tem até 2 minutos para terminar.

## Configuração (uma vez)

O deploy fica **desligado** até existir a variável `DEPLOY_ATIVO`. Por isso ela é
o último passo.

### 1. No servidor

Entre com o mesmo usuário que você já usa para atualizar a loja, na pasta onde
ela roda hoje. Tem que ser a mesma pasta: em outra, o Docker criaria um banco
novo e vazio (o script confere isso e se recusa a continuar).

```bash
git status --short --untracked-files=no
```

Não pode aparecer nada. Confira também o processador:

```bash
uname -m
```

Tem que dar `x86_64`. Se der `aarch64` (ARM), o workflow precisa montar as
imagens para ARM antes de você continuar.

Depois, baixe o script (isto não mexe na loja, que
continua na versão atual):

```bash
git pull origin main
```

O `git pull` não pode pedir senha. Se pedir, use o endereço público:

```bash
git remote set-url origin https://github.com/Claayton/BillFlux.git
```

### 2. A chave

No seu computador, crie uma chave só para isto:

```bash
ssh-keygen -t ed25519 -N '' -C deploy-billflux -f ~/deploy-billflux
```

No servidor, acrescente **uma linha** ao `~/.ssh/authorized_keys`, trocando o
caminho da pasta e colando o conteúdo de `~/deploy-billflux.pub` no fim:

```
restrict,command="/caminho/do/BillFlux/deploy/deploy.sh" ssh-ed25519 AAAA... deploy-billflux
```

Com `restrict,command=`, essa chave não abre um terminal: ela só publica commits
que estão na `main` ou volta para a versão anterior.

### 3. No GitHub (Settings do repositório)

**Environments → New environment → `producao`**

- Marque **Required reviewers** e escolha você.
- Em **Deployment branches**, deixe só a `main`.
- Em **Environment secrets**, crie:

| Segredo | Valor |
|---|---|
| `DEPLOY_SSH_KEY` | conteúdo do arquivo `~/deploy-billflux` (a chave privada). Depois apague o arquivo do computador |
| `DEPLOY_HOST` | endereço do servidor |
| `DEPLOY_USER` | usuário do servidor |
| `DEPLOY_PORT` | porta do SSH (só se não for a 22) |
| `DEPLOY_KNOWN_HOSTS` | a identidade do servidor (abaixo) |

São segredos, e não variáveis, porque o repositório é público e os registros do
Actions também.

Para a `DEPLOY_KNOWN_HOSTS`, rode no servidor, trocando `ENDERECO` pelo mesmo
valor da `DEPLOY_HOST` (se a porta não for a 22, use `[ENDERECO]:PORTA`):

```bash
echo "ENDERECO $(cut -d' ' -f1,2 /etc/ssh/ssh_host_ed25519_key.pub)"
```

**Secrets and variables → Actions → Variables**

Crie `DEPLOY_ATIVO` com o valor `sim`. **Deixe por último: é o que liga o
deploy.** Para desligar, apague a variável.

### 4. Primeira publicação

Com o caixa fechado: **Actions → CI →** última execução da `main` **→ Re-run all
jobs**. Quando parar em `publicar`, clique em **Review deployments → Approve**.

## Aprovar e recusar

O GitHub avisa por e-mail e pelo aplicativo. Para não publicar, recuse ou
ignore. Aprovar uma execução antiga não volta a loja no tempo: o script recusa
versões mais velhas que a atual.

Para publicar sem aprovação, desmarque **Required reviewers**.

## Voltar para a versão anterior

No servidor, na pasta da loja:

```bash
deploy/deploy.sh --voltar
```

O banco fica como está e nenhuma venda é apagada. A versão antiga sobe sem rodar
migrações, o que funciona enquanto elas só **acrescentam** tabelas e colunas
opcionais. Uma migração que apaga ou renomeia algo precisa ser feita em duas
publicações: primeiro o código para de usar, depois a migração remove.

## Se um deploy falhar

O log da versão que falhou fica no servidor, em `backups/falha-*.log`. Ele não
aparece no GitHub, porque os registros de lá são públicos.

Se a versão anterior também não subir, veja o motivo:

```bash
docker compose -f docker-compose-prod.yml logs --tail 50 api
```

**Último recurso:** restaurar o backup. Isto **apaga tudo o que foi lançado
depois dele**. Troque o nome do arquivo:

```bash
docker compose -f docker-compose-prod.yml stop api web
```

```bash
docker compose -f docker-compose-prod.yml exec -T postgres sh -c 'pg_restore --clean --if-exists --exit-on-error --single-transaction -U "$POSTGRES_USER" -d "$POSTGRES_DB"' < backups/ARQUIVO.dump
```

```bash
deploy/deploy.sh --voltar
```

Os backups do deploy ficam no próprio servidor. Eles não substituem o backup
diário por e-mail ([backup-email.md](backup-email.md)).

## Atualizar à mão

O jeito antigo continua funcionando, mas sem backup nem volta automática:

```bash
docker compose -f docker-compose-prod.yml up -d --build
```
