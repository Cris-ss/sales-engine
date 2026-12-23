"""Aviso de queda de conexão com o banco, sem encher o log.

Antes, cada tentativa (a cada poucos segundos) imprimia uma linha ou um traceback inteiro: uma queda de algumas horas
virava centenas de MB em `logs/*.err.log`. Agora: uma linha quando cai, um lembrete a cada `lembrete_seg` enquanto
continua fora e uma linha quando volta, com quanto tempo ficou fora.
"""

from __future__ import annotations

import sys
import time
from typing import Callable, TextIO


class AvisoDeQueda:
    def __init__(self, nome: str, lembrete_seg: float = 300.0, relogio: Callable[[], float] = time.monotonic,
                 saida: TextIO | None = None):
        self.nome = nome
        self.lembrete_seg = lembrete_seg
        self.relogio = relogio
        self.saida = saida
        self.caiu_em: float | None = None
        self.ultimo_aviso: float = 0.0
        self.tentativas = 0

    def _escrever(self, texto: str) -> None:
        print(f"[{self.nome}] {texto}", file=self.saida or sys.stderr, flush=True)

    def falhou(self, exc: BaseException) -> None:
        agora = self.relogio()
        self.tentativas += 1
        motivo = (str(exc).strip().splitlines() or [type(exc).__name__])[0][:150]
        if self.caiu_em is None:
            self.caiu_em = self.ultimo_aviso = agora
            self._escrever(f"conexão com o banco caiu; tentando de novo em silêncio: {motivo}")
        elif agora - self.ultimo_aviso >= self.lembrete_seg:
            self.ultimo_aviso = agora
            self._escrever(f"banco ainda fora há {int(agora - self.caiu_em)} s ({self.tentativas} tentativas): {motivo}")

    def funcionou(self) -> None:
        if self.caiu_em is None:
            return
        fora = int(self.relogio() - self.caiu_em)
        self._escrever(f"conexão com o banco voltou depois de {fora} s ({self.tentativas} tentativas).")
        self.caiu_em, self.tentativas = None, 0
