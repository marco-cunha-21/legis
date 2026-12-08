"""Troca, depois da decodificação, palavra que soa igual a uma entrada da lista fechada.

Medido no Senado (pesquisa/protocolos/pergunta-e-hipoteses.md, experimentos 0 e 0b): pôr
vocabulário dentro do decodificador (hotwords, lista dos 81 ou da sessão)
piorou o texto em todas as variantes, pulou janelas inteiras, passou a
inventar a sigla-alvo e, uma vez, imprimiu a lista de inscritos como fala.

A alternativa: o Whisper transcreve sem viés, e só depois um trecho da
transcrição é trocado por uma entrada da lista quando as duas soam igual. A
troca não pode inventar nome do nada: ela só reescreve o que o modelo já ouviu
naquele lugar, e só quando (a) o som bate, (b) o que o modelo escreveu não é
palavra comum do português e (c) só uma entrada da lista soa assim (ambiguidade
é vetada, invariante 3). O texto original fica no segmento (`texto_original`)
e cada troca registra de onde veio (`correcoes`): procedência viaja com o dado.

Chave sonora (português do Brasil, regras escritas antes de medir):
  - sem acento, minúsculas;
  - R inicial e RR soam como H ("Rubo" e "Hubo" abrem igual);
  - C antes de E/I, Ç, Z, SS, SC antes de E/I -> S; C, QU, K, CK -> K;
    X final e CS -> KS ("fepex" = "Fepecs"); G antes de E/I -> J;
    PH -> F; W -> V; Y -> I; LH -> L; NH -> N; CH -> X; M final -> N;
  - consoantes repetidas viram uma;
  - o esqueleto é só a sequência de consoantes: vogal é onde o ASR mais varia
    ("escis" e "Escs" têm o mesmo esqueleto S K S).
Esqueleto com menos de `MIN_CONSOANTES` consoantes não troca nada: curto
demais para ser prova.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from typing import Any, Iterable, Sequence

MIN_CONSOANTES = 3
ZIPF_COMUM = 3.0          # palavra do português com frequência acima disto não é trocada
ZIPF_SIGLA = 1.0          # sigla só troca o que não é palavra ("escis", "fepex"); "sedação" (2,7) não vira SUDECO
MAX_TOKENS = 4

_VOGAIS = set("aeiou")


def _sem_acento(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", s.lower()) if not unicodedata.combining(c))


def chave(palavra: str) -> str:
    """Grafia aproximada pelo som de uma palavra."""
    p = re.sub(r"[^a-zç]", "", _sem_acento(palavra).replace("ç", "ç"))
    if not p:
        return ""
    p = p.replace("ç", "s")
    if p.startswith("r"):
        p = "h" + p[1:]
    p = p.replace("rr", "h")
    p = re.sub(r"ph", "f", p)
    p = re.sub(r"ch", "x", p)
    p = re.sub(r"lh", "l", p)
    p = re.sub(r"nh", "n", p)
    p = re.sub(r"sc(?=[ei])", "s", p)
    p = re.sub(r"c(?=[ei])", "s", p)
    p = re.sub(r"ck|qu|q|c|k", "k", p)
    p = re.sub(r"ks|x$", "ks", p)
    p = re.sub(r"g(?=[ei])", "j", p)
    p = p.replace("z", "s").replace("w", "v").replace("y", "i")
    p = re.sub(r"m$", "n", p)
    p = re.sub(r"(.)\1+", r"\1", p)
    # h só conta no começo (aspirado, ou R inicial); no meio é mudo
    p = p[0] + p[1:].replace("h", "") if p else p
    return p


def esqueleto(texto: str) -> str:
    return "".join(c for w in texto.split() for c in chave(w) if c not in _VOGAIS)


def esqueleto_escrito(texto: str) -> str:
    """Consoantes como estão escritas (sem acento, sem h, sem repetição).

    Sigla é dita como palavra e o ASR a escreve com as letras que ouviu:
    "Escs" sai "escis". Pelo som, "escis" é "essis"; pela escrita, as
    consoantes são as mesmas. Casa por qualquer um dos dois esqueletos.
    """
    t = re.sub(r"[^a-z ]", "", _sem_acento(texto))
    return re.sub(r"(.)\1+", r"\1", "".join(c for c in t if c not in _VOGAIS and c not in " h"))


@dataclass(frozen=True)
class Entrada:
    forma: str        # como escrever
    fonte: str        # "cadastro:<id>" | "pauta:<sessao>"


def indice(entradas: Iterable[Entrada]) -> dict[str, list[Entrada]]:
    """esqueleto -> entradas (mais de uma = ambígua, não troca)."""
    out: dict[str, list[Entrada]] = {}
    for e in entradas:
        for k in {"som:" + esqueleto(e.forma), "esc:" + esqueleto_escrito(e.forma)}:
            if len(k.split(":", 1)[1]) < MIN_CONSOANTES:
                continue
            lst = out.setdefault(k, [])
            if all(_sem_acento(x.forma) != _sem_acento(e.forma) for x in lst):
                lst.append(e)
    return out


def _candidatos(trecho: str, idx: dict[str, list[Entrada]]) -> list[Entrada]:
    """Entradas que soam ou se escrevem como o trecho; mais de uma = ambígua."""
    vistos: dict[str, Entrada] = {}
    for k in ("som:" + esqueleto(trecho), "esc:" + esqueleto_escrito(trecho)):
        for e in idx.get(k, []):
            vistos.setdefault(_sem_acento(e.forma), e)
    return list(vistos.values())


def _comum(palavra: str) -> bool:
    # com acento: sem ele "redução" vira "reducao", que não existe, e parece rara
    from wordfreq import zipf_frequency
    return zipf_frequency(palavra.lower(), "pt") >= ZIPF_COMUM


def _nao_e_palavra(trecho: str) -> bool:
    from wordfreq import zipf_frequency
    return all(zipf_frequency(w.lower(), "pt") < ZIPF_SIGLA for w in trecho.split())


def _casa_palavra_a_palavra(trecho: str, forma: str) -> bool:
    """Cada palavra do trecho soa (ou se escreve) como a palavra da entrada na
    mesma posição. Casar a frase inteira deixava "da redução" virar
    "<nome>" (d+r+d+s = d+r+d+s); palavra a palavra, "da" não é "Dra"."""
    ws, es = trecho.split(), forma.split()
    if len(ws) != len(es):
        return False
    return all(esqueleto(w) == esqueleto(e) or esqueleto_escrito(w) == esqueleto_escrito(e)
               for w, e in zip(ws, es))


_TOKEN = re.compile(r"[A-Za-zÀ-ÿ]+")


def corrigir_texto(texto: str, idx: dict[str, list[Entrada]]) -> tuple[str, list[dict[str, str]]]:
    toks = list(_TOKEN.finditer(texto))
    trocas: list[tuple[int, int, Entrada, str]] = []
    i = 0
    while i < len(toks):
        feito = False
        for n in range(min(MAX_TOKENS, len(toks) - i), 0, -1):
            span = toks[i:i + n]
            trecho = texto[span[0].start():span[-1].end()]
            # entre os tokens só espaço (não atravessa vírgula nem ponto)
            if n > 1 and any(texto[a.end():b.start()].strip() for a, b in zip(span, span[1:])):
                continue
            cands = _candidatos(trecho, idx)
            if not cands or len(cands) != 1:
                continue
            e = cands[0]
            if _sem_acento(trecho) == _sem_acento(e.forma):
                break                       # já está certo
            if n != len(e.forma.split()) or not _casa_palavra_a_palavra(trecho, e.forma):
                continue                    # palavra a palavra: artigo não entra na troca
            raras = [t.group() for t in span if not _comum(t.group())]
            if not raras:
                continue                    # tudo palavra comum: não mexe
            if e.fonte.startswith("pauta:") and not _nao_e_palavra(trecho):
                continue                    # sigla: só o que não é palavra do português
            trocas.append((span[0].start(), span[-1].end(), e, trecho))
            i += n
            feito = True
            break
        if not feito:
            i += 1
    if not trocas:
        return texto, []
    partes, pos, regs = [], 0, []
    for a, b, e, trecho in trocas:
        partes += [texto[pos:a], e.forma]
        pos = b
        regs.append({"de": trecho, "para": e.forma, "fonte": e.fonte})
    partes.append(texto[pos:])
    return "".join(partes), regs


def corrigir(segmentos: Sequence[dict[str, Any]], idx: dict[str, list[Entrada]]) -> list[dict[str, Any]]:
    """Segmentos novos; o original fica em `texto_original`, as trocas em `correcoes`."""
    out = []
    for s in segmentos:
        novo, regs = corrigir_texto(s.get("texto") or "", idx)
        if regs:
            out.append({**s, "texto": novo, "texto_original": s.get("texto"), "correcoes": regs})
        else:
            out.append(s)
    return out


def entradas_do_senado(cad: Any, encontro: dict | None, sessao: str | None) -> list[Entrada]:
    """Cadastro do Senado + siglas da pauta da sessão (publicadas antes dela)."""
    out = []
    for v in cad:
        for n in [v.nome_parlamentar, *(v.variacoes or [])]:
            if n:
                out.append(Entrada(n, f"cadastro:{v.id}"))
    if encontro:
        from legis.vocabulario_sessao import termos
        for t in termos(encontro, maximo=30):
            out.append(Entrada(t, f"pauta:{sessao}"))
    return out
