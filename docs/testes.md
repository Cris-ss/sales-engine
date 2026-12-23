# Testes

Nenhum teste usa WhatsApp, IA ou banco reais.

| Camada | Como rodar |
|---|---|
| Unidade e integração | `python -m pytest -q --ignore=tests/e2e` |
| Gateway | `python -m scripts.criar_banco_teste` e, em `services/whatsapp-gateway`, `npm test` |
| Interface (Playwright) | `npm run build` em `web/` e `python -m pytest tests/e2e -q` |

Antes, copie `politica.example.py` e `roteiro.example.py` (em `etapa7_whatsapp/`) para `politica.py` e `roteiro.py`.

`TEST_DATABASE_URL` aponta para o banco de teste. As tabelas são recriadas a cada sessão, e por isso os testes recusam
qualquer banco cujo nome não termine em `_test`. Para o gateway, use a URL sem `+psycopg2`.

Bons pontos de partida em `tests/etapa7/`:

| Arquivo | Cobre |
|---|---|
| `test_whatsapp.py` | autorização, pedido de parada, parada de emergência, fila de saída, ingestão |
| `test_jornada_completa.py` | conversa inteira com um LLM falso: contato, prévia, preço e aceite |
| `test_varios_numeros.py` | distribuição entre números e bloqueio global |
| `test_previas.py` | geração, validação do HTML e aprovação |
