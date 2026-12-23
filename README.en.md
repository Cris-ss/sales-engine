*[Leia em português](README.md)*

# sales-engine

[![tests](https://github.com/Cris-ss/sales-engine/actions/workflows/testes.yml/badge.svg)](https://github.com/Cris-ss/sales-engine/actions/workflows/testes.yml)

A B2B prospecting system: it organises leads in a funnel and runs WhatsApp sales conversations with AI assistance, under
an operator's control. The AI writes the text; **the code decides what may be sent, to whom and at what price**.

**Problem it solves:** people who prospect alone lose contacts in spreadsheets, forget follow-ups and reply late. Here a
lead comes in through CSV, moves through the funnel, gets a rate-limited first contact, and the whole conversation is
recorded, with a handover to a person whenever needed.

> Personal, single-operator project running on `127.0.0.1` without login. Every name, phone number, price and conversation
> in this repository is made up. The interface and code comments are in Brazilian Portuguese.

## Screens

Taken with the demo database (`scripts/popular_demo.py`).

![WhatsApp inbox](docs/img/whatsapp.png)
![Kanban board](docs/img/funil.png)
![Lead list](docs/img/leads.png)
![Metrics](docs/img/metricas.png)

## Architecture

```mermaid
flowchart LR
    CSV[Leads CSV] --> IMP[Import] --> DB[(PostgreSQL)]
    UI[React UI] <--> API[FastAPI] <--> DB
    DB <--> W[Python worker] <--> LLM[DeepSeek LLM]
    DB <--> G[Node gateway + Baileys] <--> WA[WhatsApp]
    DB <--> P[Site previews] --> OP{Operator approves} --> CF[Cloudflare]
```

The worker and the gateway never call each other: they communicate through PostgreSQL. The worker never sends, and the
gateway never decides content.

## Technical decisions

- **Prices never come from the AI.** The model picks a package; `calcular_orcamento` does the maths from a versioned
  policy. Any amount in the text that does not match the catalogue or the proposal rejects the reply.
- **Transactional outbox.** The reply and the state change are saved in one transaction. If the process dies mid-send, the
  message becomes "uncertain" and is never blindly resent.
- **Guards run again at send time.** The customer may opt out between generation and sending, so the checks exist in the
  worker ([guards.py](etapa7_whatsapp/guards.py)) and again in the gateway
  ([guard.ts](services/whatsapp-gateway/src/guard.ts)).
- **Customer text is data, not instructions.** Critical rules live in code, out of reach of prompt injection.
- **Funnel concurrency.** The UI sends the version it saw; the API locks the row and answers `409` if it is stale.
- **Encrypted WhatsApp session** in the database (AES-256-GCM), with the key kept elsewhere.

## WhatsApp: unofficial integration and anti-spam protections

The gateway uses [Baileys](https://github.com/WhiskeySockets/Baileys), an **unofficial** library that connects like
WhatsApp Web. It is neither affiliated with nor approved by Meta; using it may breach WhatsApp's terms and get the number
banned. The proper route for commercial use is the official WhatsApp Business Platform.

This project is not meant for bulk messaging:

- **Per-number authorization:** nothing starts until the operator authorizes that phone number.
- **Opt-out:** blocks the contact on every connected number and cancels queued messages.
- **Limits:** new contacts per day (10 in the example policy), interval between them, messages per minute, replies per
  conversation, and business hours.
- **Copilot by default:** the AI only suggests and the operator sends. Automatic sending must be enabled in the policy.
- **Emergency stop** in the UI and through a local file, which works even when the API is down.
- **Safe mode:** if WhatsApp signals rate limiting, first contacts stop; after the third signal only the operator can resume.

These limits reduce abuse but do not guarantee compliance: consent and data protection are the operator's responsibility.

## Tests

[GitHub Actions](.github/workflows/testes.yml) runs everything without secrets, using fakes for WhatsApp and the LLM: 634
Python tests, 60 gateway tests and 37 browser tests (Playwright). Tests refuse any database whose name does not end in `_test`.

## Run the UI with made-up data

Requires Python 3.11, Node 22 and PostgreSQL 16. No WhatsApp or AI key needed.

```bash
pip install -r requirements.txt
cp etapa7_whatsapp/politica.example.py etapa7_whatsapp/politica.py
cp etapa7_whatsapp/roteiro.example.py etapa7_whatsapp/roteiro.py
(cd web && npm ci && npm run build)

createdb sales_engine_demo
export DATABASE_URL=postgresql+psycopg2://user:password@127.0.0.1:5432/sales_engine_demo
python -m scripts.popular_demo          # drops and recreates the tables; only accepts databases ending in _demo
uvicorn api.app:app --host 127.0.0.1 --port 8010
```

## Limitations

- No login or access control: only safe on `127.0.0.1`.
- Baileys may break when WhatsApp changes, and the number may be banned.
- Validation covers price, discount, deadline and format; a poor reply that follows the rules can still get through.
- The operation scripts (PM2, desktop app) target Windows.
- The policy and script used in practice are private; this repository ships working, fictitious examples.

[MIT](LICENSE) licensed.
