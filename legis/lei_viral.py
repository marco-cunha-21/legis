"""Acha o mesmo projeto de lei aparecendo em várias câmaras.

Projeto de lei municipal costuma viajar: um modelo pronto (de associação, de
empresa, de partido, de um vereador que copiou o vizinho) é protocolado quase
igual em dezenas de cidades. Ver isso de cima é o tipo de coisa que só um
acervo nacional mostra.

O que se compara é a ementa, não o texto integral (que o SAPL guarda em PDF).
A página diz isso. Método:

  1. normalizar: minúsculas, sem acento, sem número, sem o nome da própria
     cidade (senão "Institui no Município de Caruaru" e "...de Olinda" nunca
     casam), espaços colapsados;
  2. conjuntos de 4 palavras seguidas (shingles) e semelhança de Jaccard;
  3. MinHash + LSH em Python puro para não comparar todos com todos;
  4. grupo = componentes ligados por Jaccard >= limiar, confirmados par a par
     contra o representante (evita corrente A~B~C com A e C diferentes).

Ementa curta demais ("Denomina rua") casaria com tudo: abaixo de
MIN_PALAVRAS não entra.
"""
from __future__ import annotations

import hashlib
import re
import unicodedata
from collections import defaultdict
from typing import Any, Iterable

K = 4
N_HASH = 64
BANDAS = 16
LIMIAR = 0.7
MIN_PALAVRAS = 9
MIN_CAMARAS = 3
_RUIDO = re.compile(r"[^a-z ]+")
# Leis que toda câmara vota com o mesmo texto, por obrigação ou rotina: não é
# projeto viajando, é o calendário. Primeira prévia (27/10/2026) achou só a LOA.
ROTINA = re.compile(
    r"estima a receita|fixa a despesa|diretrizes orcamentarias|diretrizes para a elaboracao|"
    r"plano plurianual|credito (adicional|suplementar|especial)|abre (ao|no)? ?.*credito|"
    r"titulo de cidadao|cidadania honoraria|utilidade publica|denomina|da nome|"
    r"revisao geral anual|subsidio|prestacao de contas|contas do (prefeito|executivo)|"
    r"parecer previo|julga as contas")


def normalizar(ementa: str, municipio: str = "") -> list[str]:
    t = unicodedata.normalize("NFKD", ementa or "").encode("ascii", "ignore").decode().lower()
    if municipio:
        m = unicodedata.normalize("NFKD", municipio).encode("ascii", "ignore").decode().lower()
        if len(m) >= 3:     # só o nome inteiro, como palavra(s)
            t = re.sub(r"\b" + re.escape(m) + r"\b", " ", t)
    t = _RUIDO.sub(" ", t)
    return t.split()


def shingles(palavras: list[str], k: int = K) -> set[str]:
    if len(palavras) < k:
        return {" ".join(palavras)} if palavras else set()
    return {" ".join(palavras[i:i + k]) for i in range(len(palavras) - k + 1)}


def jaccard(a: set, b: set) -> float:
    return len(a & b) / len(a | b) if a and b else 0.0


def _h(s: str, semente: int) -> int:
    return int.from_bytes(hashlib.blake2b(f"{semente}:{s}".encode(), digest_size=8).digest(), "big")


def minhash(sh: set[str]) -> tuple[int, ...]:
    return tuple(min(_h(s, i) for s in sh) for i in range(N_HASH))


def agrupar(itens: Iterable[dict[str, Any]], limiar: float = LIMIAR,
            min_camaras: int = MIN_CAMARAS) -> list[dict[str, Any]]:
    """`itens`: dicts com ibge, municipio, uf, ementa, data, ref (qualquer).
    Devolve grupos com pelo menos `min_camaras` câmaras distintas."""
    xs = []
    for it in itens:
        p = normalizar(it.get("ementa") or "", it.get("municipio") or "")
        if len(p) < MIN_PALAVRAS or ROTINA.search(" ".join(p)):
            continue
        sh = shingles(p)
        xs.append({**it, "_sh": sh, "_mh": minhash(sh)})
    r = N_HASH // BANDAS
    baldes: dict = defaultdict(list)
    for i, x in enumerate(xs):
        for b in range(BANDAS):
            baldes[(b, x["_mh"][b * r:(b + 1) * r])].append(i)
    pai = list(range(len(xs)))

    def raiz(i: int) -> int:
        while pai[i] != i:
            pai[i] = pai[pai[i]]
            i = pai[i]
        return i

    vistos = set()
    for membros in baldes.values():
        if len(membros) < 2:
            continue
        for a in range(len(membros)):
            for b in range(a + 1, len(membros)):
                i, j = membros[a], membros[b]
                if (i, j) in vistos:
                    continue
                vistos.add((i, j))
                if jaccard(xs[i]["_sh"], xs[j]["_sh"]) >= limiar:
                    pai[raiz(i)] = raiz(j)
    comp: dict = defaultdict(list)
    for i in range(len(xs)):
        comp[raiz(i)].append(xs[i])
    grupos = []
    for membros in comp.values():
        membros.sort(key=lambda x: (x.get("data") or "9999", x.get("ibge") or ""))
        rep = membros[0]
        # confirmação contra o representante: corrente frouxa não forma grupo
        firmes = [m for m in membros if m is rep or jaccard(m["_sh"], rep["_sh"]) >= limiar]
        camaras = {m.get("ibge") for m in firmes}
        if len(camaras) < min_camaras:
            continue
        grupos.append({
            "ementa": rep.get("ementa"), "camaras": len(camaras), "primeira": rep.get("data"),
            "itens": [{k: v for k, v in m.items() if not k.startswith("_")} for m in firmes]})
    grupos.sort(key=lambda g: (-g["camaras"], g["primeira"] or ""))
    return grupos


def coletar(acervo_dir, descoberta: dict) -> list[dict[str, Any]]:
    """Matérias de todas as câmaras do acervo SAPL."""
    from pathlib import Path
    from legis.sapl_ingestao import Acervo
    out = []
    for pasta in sorted(Path(acervo_dir).iterdir()):
        if not (pasta / "materias.jsonl").exists():
            continue
        info = descoberta.get(pasta.name, {})
        for d in Acervo(pasta).registros("materias").values():
            m = d["registro"]
            out.append({"ibge": pasta.name, "municipio": info.get("municipio", pasta.name),
                        "uf": info.get("uf", ""), "ementa": (m.get("ementa") or "").strip(),
                        "data": (m.get("data_apresentacao") or "")[:10] or None,
                        "numero": m.get("numero"), "ano": m.get("ano"), "materia": m.get("id"),
                        "fonte": d.get("fonte")})
    return out
