# Operação (Windows)

## Configurar

1. Crie um banco PostgreSQL 16. O `iniciar-sistema.bat` procura os binários em `%USERPROFILE%\SalesEngine\pgsql\bin` e os
   dados em `%USERPROFILE%\SalesEngine\pgdata`, na porta 5434.
2. Copie `.env.example` para `.env` e preencha. Copie `politica.example.py` e `roteiro.example.py`, em `etapa7_whatsapp/`,
   para `politica.py` e `roteiro.py` e adapte ao seu negócio. Os três são ignorados pelo git.
3. Instale e prepare:

```powershell
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
cd web; npm ci; npm run build; cd ..
cd services\whatsapp-gateway; npm ci; npm run build; cd ..\..
npm install -g pm2
```

O schema inicial é anterior ao Alembic (a migração `0001` é vazia). Em um banco novo, crie as tabelas pelos modelos e
marque a versão:

```powershell
.venv\Scripts\python -c "from api.persistence import geo_models, prospeccao_models, whatsapp_models; from api import settings; from db.models import init_db; init_db(settings.database_url())"
.venv\Scripts\alembic stamp head
```

Nas atualizações seguintes, use `alembic upgrade head`.

## Processos (PM2)

`iniciar-sistema.bat` liga o banco, sobe só o que estiver parado e abre a interface. À mão: `pm2 start ecosystem.config.cjs`.

| Nome | O que roda |
|---|---|
| `sales-api` | API e interface em `127.0.0.1:8010` |
| `sales-worker` | decisões e chamadas ao LLM |
| `sales-gateway` | conexão com o WhatsApp |
| `sales-previas` | fila de prévias de site |

`pm2 status` mostra a situação e `pm2 logs <nome>` mostra os logs. A tela **Sistema** faz o mesmo e executa comandos na
máquina: mais um motivo para nunca expor a API fora do `127.0.0.1`.

## Importar leads

```powershell
.venv\Scripts\python -m importacao.leads_csv leads.csv            # simulação
.venv\Scripts\python -m importacao.leads_csv leads.csv --aplicar  # grava
```

Cada nicho do CSV precisa estar em `config/nichos.yaml` (campo `csv`). Reimportar não duplica.

## Parar envios

- Botão **Pausar toda a automação WhatsApp** na interface.
- Arquivo `PAUSA` em `services/whatsapp-gateway/`: funciona mesmo com a API fora.

## Backup

O worker faz um backup por dia com `pg_dump` em `BACKUP_DIR` e guarda os últimos 7. Se ele não for encontrado, defina
`PG_DUMP` no `.env`.
