*[Read in English](README.en.md)*

# sales-engine

[![testes](https://github.com/Cris-ss/sales-engine/actions/workflows/testes.yml/badge.svg)](https://github.com/Cris-ss/sales-engine/actions/workflows/testes.yml)

Sistema de prospecção B2B: organiza leads em um funil e conduz conversas de venda pelo WhatsApp com ajuda de IA,
sob controle de um operador. A IA escreve o texto; **o código decide o que pode ser enviado, para quem e por qual preço**.

**Problema que resolve:** quem prospecta sozinho perde contatos em planilhas, esquece retornos e responde tarde. Aqui o
lead entra por CSV, passa pelo funil, recebe o primeiro contato em ritmo limitado e a conversa fica registrada, com
passagem para uma pessoa sempre que necessário.

> Projeto pessoal, para um operador, rodando em `127.0.0.1` e sem login. Os nomes, telefones, preços e conversas deste
> repositório são inventados.

## Telas

Imagens feitas com o banco de demonstração (`scripts/popular_demo.py`).

**Conversa com a IA:** proposta vigente, controle da conversa e botões para assumir, pausar ou bloquear.

![Caixa de entrada do WhatsApp](docs/img/whatsapp.png)

**Funil:** cada mudança acrescenta uma linha ao histórico; nada é sobrescrito.

![Quadro Kanban](docs/img/funil.png)

**Carteira de leads e métricas**

![Lista de leads](docs/img/leads.png)
![Métricas](docs/img/metricas.png)

## Arquitetura

```mermaid
flowchart LR
    CSV[CSV de leads] --> IMP[Importação] --> DB[(PostgreSQL)]
    UI[Interface React] <--> API[API FastAPI] <--> DB
    DB <--> W[Worker Python] <--> LLM[LLM DeepSeek]
    DB <--> G[Gateway Node + Baileys] <--> WA[WhatsApp]
    DB <--> P[Prévias de site] --> OP{Operador aprova} --> CF[Cloudflare]
```

| Parte | Tecnologia | Responsabilidade |
|---|---|---|
| Interface | React, TypeScript, Vite | leads, Kanban, mapa, métricas, conversas, tela de sistema |
| API | FastAPI, SQLAlchemy, Alembic | regras do funil, autorização de números, política comercial, exportação |
| Worker | Python | lê eventos, chama o LLM, valida a resposta e grava na fila de saída |
| Gateway | Node, TypeScript, Baileys | mantém a sessão do WhatsApp e envia a fila de saída |
| Prévias | Python, Claude Code, Cloudflare | gera a prévia de um site; só publica depois de aprovada |

Worker e gateway não se chamam: conversam pelo PostgreSQL. O worker nunca envia e o gateway nunca decide o conteúdo.

## Decisões técnicas

- **O preço não vem da IA.** O modelo escolhe o pacote; `calcular_orcamento` faz a conta com a política versionada. Um
  valor no texto que não bate com o catálogo ou a proposta reprova a resposta ([decisao.py](etapa7_whatsapp/decisao.py)).
- **Fila de saída no banco (transactional outbox).** Resposta e mudança de estado são gravadas na mesma transação. Se o
  processo cai no meio do envio, a mensagem vira "incerta" e nunca é reenviada às cegas.
- **Checagem repetida no instante do envio.** Entre gerar e enviar, o cliente pode pedir para parar. Por isso as travas
  existem no worker ([guards.py](etapa7_whatsapp/guards.py)) e de novo no gateway
  ([guard.ts](services/whatsapp-gateway/src/guard.ts)).
- **Texto do cliente é dado, não instrução.** O prompt separa os dois, e as regras críticas ficam no código, fora do
  alcance de uma tentativa de prompt injection.
- **Concorrência no funil.** A tela envia a versão que viu; a API trava a linha (`FOR UPDATE`) e responde `409` se outra
  mudança chegou antes.
- **Sessão do WhatsApp criptografada** no banco (AES-256-GCM), com a chave fora dele.

## WhatsApp: integração não oficial e proteções contra spam

O gateway usa [Baileys](https://github.com/WhiskeySockets/Baileys), uma biblioteca **não oficial** que se conecta como o
WhatsApp Web. Ela não tem vínculo com a Meta nem aprovação dela; o uso pode violar os termos do WhatsApp e levar ao
bloqueio do número. Para uso comercial, o caminho correto é a WhatsApp Business Platform, a API oficial.

O projeto não foi feito para disparo em massa:

- **Autorização por número:** nada é iniciado sem o operador autorizar aquele telefone. Receber mensagem não autoriza.
- **Pedido de parada:** bloqueia o contato em todos os números conectados e cancela o que estava na fila.
- **Limites:** novos contatos por dia (10 na política de exemplo), intervalo entre eles, mensagens por minuto, respostas
  por conversa e horário comercial.
- **Copiloto por padrão:** a IA só sugere, e o operador envia. O envio automático precisa ser ligado na política.
- **Parada de emergência** pela interface e por arquivo local, que funciona mesmo com a API fora.
- **Modo seguro:** se o WhatsApp sinaliza excesso, os primeiros contatos param; no terceiro sinal, só o operador libera.

Os limites reduzem abuso, mas não garantem conformidade: consentimento e LGPD são responsabilidade de quem opera.

## Testes

O [GitHub Actions](.github/workflows/testes.yml) roda tudo sem segredos: WhatsApp e LLM são substituídos por versões falsas.

| Conjunto | Testes |
|---|---|
| Python (regras, API, fila, jornadas completas de conversa) | 634 |
| Gateway (travas em SQL, ritmo, fila de saída) | 60 |
| Interface no navegador, com Playwright | 37 |

Os testes recusam qualquer banco cujo nome não termine em `_test`. Detalhes em [docs/testes.md](docs/testes.md).

## Ver a interface com dados inventados

Requer Python 3.11, Node 22 e PostgreSQL 16. Não precisa de WhatsApp nem de chave de IA.

```bash
pip install -r requirements.txt
cp etapa7_whatsapp/politica.example.py etapa7_whatsapp/politica.py
cp etapa7_whatsapp/roteiro.example.py etapa7_whatsapp/roteiro.py
(cd web && npm ci && npm run build)

createdb sales_engine_demo
export DATABASE_URL=postgresql+psycopg2://usuario:senha@127.0.0.1:5432/sales_engine_demo
python -m scripts.popular_demo          # apaga e recria as tabelas; só aceita banco terminado em _demo
uvicorn api.app:app --host 127.0.0.1 --port 8010
```

Abra `http://127.0.0.1:8010`. Para usar de verdade, veja [docs/operacao.md](docs/operacao.md).

## Limitações

- Sem login nem controle de acesso: só é seguro em `127.0.0.1`.
- Baileys pode parar de funcionar quando o WhatsApp muda, e o número pode ser bloqueado.
- A validação cobre preço, desconto, prazo e formato; um texto ruim, mas dentro das regras, ainda pode passar.
- Os scripts de operação (PM2, app de desktop) são para Windows.
- `politica.py` e `roteiro.py` usados na prática são privados; aqui há exemplos funcionais e fictícios.
- As etapas antigas (`etapa1_busca`, `etapa2_validacao`, `etapa6_whatsapp`) continuam no código, mas o fluxo principal
  hoje é CSV → fila → conversa.

## Estrutura

```
api/                          API FastAPI
web/                          interface React
etapa7_whatsapp/              worker: decisão, travas, política, fila, prévias
services/whatsapp-gateway/    gateway Node + Baileys
importacao/                   importação de leads por CSV
migrations/                   Alembic
tests/                        pytest (unidade, integração, e2e)
desktop/, scripts/            início do sistema no Windows e dados de demonstração
```

Licença [MIT](LICENSE). Efeitos visuais de terceiros: [LICENCAS_EFEITOS.md](etapa7_whatsapp/LICENCAS_EFEITOS.md).
