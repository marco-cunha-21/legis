"""Perguntas aos cadastros fictícios gerados (scripts/gerar_cadastros_teste.py).

Os testes não supõem nome nenhum: pedem ao cadastro gerado uma pessoa com a forma que querem exercitar (título,
partícula, sufixo, nome de uma palavra, prenome repetido, cargo da Mesa, conflito) e afirmam sobre ela.
"""
from __future__ import annotations

import re
import unicodedata
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
CASAS = RAIZ / "tests" / "cadastros"
TITULOS = ("Coronel", "Doutora", "Doutor", "Major", "Professor", "Professora", "Sargento", "Cabo", "Pastor", "Delegado")
PARTICULAS = ("da", "de", "do", "dos")


def carregar(casa: str):
    from legis.cadastro import Cadastro
    return Cadastro.carregar(CASAS / f"{casa}.yaml")


def sem_acento(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", s) if unicodedata.category(c) != "Mn")


def titulo(v) -> str | None:
    w = v.nome_parlamentar.split()[0]
    return w if w in TITULOS else None


def sem_titulo(v) -> str:
    return v.nome_parlamentar.split(" ", 1)[1] if titulo(v) else v.nome_parlamentar


def titulado(cad):
    """Pessoa com título e a variação abreviada (Dr., Cel....)."""
    return next(v for v in cad if titulo(v) and any(x.split()[0].endswith(".") for x in v.variacoes))


def uma_palavra(cad):
    return next(v for v in cad if not titulo(v) and len(v.nome_parlamentar.split()) == 1)


def com_particula(cad):
    return next(v for v in cad if not titulo(v) and any(p in v.nome_parlamentar.split() for p in PARTICULAS))


def com_sufixo(cad, sufixo: str | None = None):
    sufs = (sufixo,) if sufixo else ("Jr", "Filho", "Neto")
    return next(v for v in cad if not titulo(v) and v.nome_parlamentar.split()[-1] in sufs)


def comuns(cad):
    """Pessoas sem título, partícula nem sufixo, de duas palavras."""
    return [v for v in cad if not titulo(v) and len(v.nome_parlamentar.split()) == 2
            and v.nome_parlamentar.split()[-1] not in ("Jr", "Filho", "Neto")]


def comum(cad, n: int = 0):
    return comuns(cad)[n]


def par_mesmo_prenome(cad):
    vistos = {}
    for v in cad:
        p = sem_titulo(v).split()[0]
        if p in vistos:
            return vistos[p], v, p
        vistos[p] = v
    raise LookupError("cadastro gerado sem par de prenome repetido")


def com_cargo(cad, comeco: str):
    """(pessoa, data de início do cargo) de quem tem o cargo que começa por `comeco`."""
    return next((v, c.inicio.isoformat()) for v in cad for c in v.cargos if c.cargo.startswith(comeco))


def com_conflito(cad):
    return next(v for v in cad if v.conflito)


def anterior(cad):
    """Ex-vereador citável (entidade vereador_anterior)."""
    return next(e for e in cad.config.entidades if e.tipo == "vereador_anterior")


def palavra_do_nome(v, i: int = -1) -> str:
    return re.findall(r"[A-Za-zÀ-ÿ]+", sem_titulo(v))[i]


def unico(cad):
    """Pessoa comum cujo prenome e sobrenome não aparecem em mais ninguém do cadastro."""
    palavras = {}
    for v in cad:
        for w in sem_titulo(v).split():
            palavras[w] = palavras.get(w, 0) + 1
    return next(v for v in comuns(cad) if all(palavras[w] == 1 for w in v.nome_parlamentar.split()))


def unicos(cad):
    """Todas as pessoas comuns cujas palavras do nome não aparecem em mais ninguém."""
    palavras = {}
    for v in cad:
        for w in sem_titulo(v).split():
            palavras[w] = palavras.get(w, 0) + 1
    return [v for v in comuns(cad) if all(palavras[w] == 1 for w in v.nome_parlamentar.split())]
