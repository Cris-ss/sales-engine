"""Recria o schema no banco de TEST_DATABASE_URL (os testes do gateway Node precisam das tabelas prontas).

Uso: TEST_DATABASE_URL=postgresql://.../sales_engine_test python -m scripts.criar_banco_teste
Recusa qualquer banco cujo nome não termine em `_test`.
"""

from __future__ import annotations

import os

from api import settings
from api.persistence import geo_models, prospeccao_models, whatsapp_models  # noqa: F401  (registram as tabelas)
from db.models import Base, get_engine


def main() -> None:
    url = os.environ["TEST_DATABASE_URL"]
    if not settings.banco_eh_de_teste(url):
        raise SystemExit("RECUSADO: o nome do banco deve terminar em _test.")
    eng = get_engine(url)
    Base.metadata.drop_all(eng)
    Base.metadata.create_all(eng)
    print(f"schema recriado em {settings.nome_do_banco(url)}")


if __name__ == "__main__":
    main()
