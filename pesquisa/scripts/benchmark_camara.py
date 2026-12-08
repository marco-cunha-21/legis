#!/usr/bin/env python3
"""Benchmark contra a taquigrafia da Câmara dos Deputados (ver `legis/benchmark_camara.py`).

Modos:
  amostra    lista as sessões deliberativas do Plenário na janela e sorteia, com semente fixa, dois conjuntos
             DISJUNTOS por sessão: TESTE (áudio + referência; nada é ajustado olhando para ele) e
             DESENVOLVIMENTO (só texto, para escrever o ritual de anúncio da Câmara). Grava
             dados/camara-deputados/amostra.json. Rodar uma vez; rodar de novo não muda o sorteio se a lista
             de sessões for a mesma, e o arquivo guarda a lista usada.
  coletar    teste: baixa as notas de cada sessão, sorteia k trechos com fala e baixa o áudio oficial de cada
             um (referência ao lado); desenvolvimento: guarda só as notas em dados/camara-deputados/dev-rito/.
  cadastro   escreve dados/cidades/camara-deputados.yaml com os deputados em exercício na janela (dados abertos),
             nome parlamentar e nome civil com procedência. O ritual escrito à mão no arquivo é preservado.

A transcrição roda pelo pipeline de sempre, onde estiverem o faster-whisper e os pesos (`python -m legis.asr camara-deputados q<id> --vies ...`), e a
medida usa `pesquisa/scripts/benchmark_senado.py medir --casa camara-deputados` quando existir; até lá, `medir` aqui.

Regras escritas antes de olhar qualquer transcrição (pesquisa/benchmarks.md): semente 20261111; janela
01/02/2025 a 10/11/2026; 10 sessões de teste com 3 trechos cada (trecho com pelo menos 120 palavras faladas);
10 sessões de desenvolvimento; a lista de nomes vem do cadastro da Câmara, nunca do texto da referência.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import random
import sys
import time
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(RAIZ))

import yaml  # noqa: E402

from legis import benchmark_camara as bc  # noqa: E402
from legis.rede import Bloqueio, abrir  # noqa: E402

API = "https://dadosabertos.camara.leg.br/api/v2"
DIR = RAIZ / "dados" / bc.CASA
SEMENTE = 20261111
JANELA = ("2025-02-01", "2026-11-10")


def slug(s: str) -> str:
    import re
    import unicodedata
    t = unicodedata.normalize("NFKD", s.lower())
    t = "".join(c for c in t if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", "-", t).strip("-")


def _json(url: str, tent: int = 4):
    for t in range(tent):
        try:
            j = json.loads(abrir(url))
            time.sleep(0.8)
            return j
        except Bloqueio:
            raise
        except Exception:  # noqa: BLE001
            if t == tent - 1:
                raise
            time.sleep(10 * (t + 1))


def _texto(url: str) -> str:
    corpo = abrir(url, aceita="*/*", timeout=120).decode("utf-8", "replace")
    time.sleep(bc.PAUSA_S)
    return corpo


def _trimestres(d0: str, d1: str):
    a = dt.date.fromisoformat(d0)
    fim = dt.date.fromisoformat(d1)
    while a <= fim:
        b = min(fim, (a.replace(day=1) + dt.timedelta(days=95)).replace(day=1) - dt.timedelta(days=1))
        yield a.isoformat(), b.isoformat()
        a = b + dt.timedelta(days=1)


def amostra(args) -> int:
    ev = []
    for d0, d1 in _trimestres(*JANELA):
        url = f"{API}/eventos?idOrgao=180&dataInicio={d0}&dataFim={d1}&itens=100&ordem=ASC&ordenarPor=dataHoraInicio"
        while url:
            j = _json(url)
            ev += [e for e in j["dados"] if "Deliberativa" in (e.get("descricaoTipo") or "") and e.get("situacao") == "Encerrada"]
            url = next((l["href"] for l in j.get("links") or [] if l.get("rel") == "next"), None)
    ids = sorted({int(e["id"]) for e in ev})
    rng = random.Random(SEMENTE)
    sorteio = rng.sample(ids, args.teste + args.dev)
    out = {"semente": SEMENTE, "janela": JANELA, "sessoes_elegiveis": ids,
           "teste": sorted(sorteio[:args.teste]), "desenvolvimento": sorted(sorteio[args.teste:]),
           "regra": "sessões deliberativas encerradas do Plenário na janela; sorteio único; teste e desenvolvimento disjuntos",
           "gerado_em": dt.date.today().isoformat()}
    DIR.mkdir(parents=True, exist_ok=True)
    destino = DIR / "amostra.json"
    if destino.exists() and not args.forcar:
        print(f"{destino} já existe; o sorteio é feito uma vez só (use --forcar só se a lista mudou por erro)")
        return 1
    destino.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(len(ids), "sessões elegíveis;", "teste", out["teste"], "| dev", out["desenvolvimento"])
    return 0


def coletar(args) -> int:
    A = json.loads((DIR / "amostra.json").read_text(encoding="utf-8"))
    dev = DIR / "dev-rito"; dev.mkdir(parents=True, exist_ok=True)
    sem_notas = []
    for ev in A["desenvolvimento"]:
        p = dev / f"notas-{ev}.json"
        if p.exists():
            continue
        try:
            qs = bc.quartos_do_escriba(_texto(bc.ESCRIBA.format(evento=ev)), ev)
        except Exception as e:  # noqa: BLE001  sessão sem notas no Escriba: fica de fora e registrada
            sem_notas.append({"evento": ev, "conjunto": "desenvolvimento", "erro": str(e)[:120]}); continue
        p.write_text(json.dumps(qs, ensure_ascii=False), encoding="utf-8")
        print("dev", ev, len(qs), "trechos", flush=True)
    feitos = 0
    for ev in A["teste"]:
        try:
            qs = bc.quartos_do_escriba(_texto(bc.ESCRIBA.format(evento=ev)), ev)
        except Exception as e:  # noqa: BLE001
            sem_notas.append({"evento": ev, "conjunto": "teste", "erro": str(e)[:120]}); continue
        escolhidos = bc.amostrar(qs, args.k, SEMENTE + int(ev))
        for q in escolhidos:
            if args.sem_audio:
                bc.escrever_referencia(q, RAIZ / bc.RAIZ_REF)
            else:
                bc.baixar_quarto(q, raiz_ref=RAIZ / bc.RAIZ_REF)
            feitos += 1
        print("teste", ev, len(qs), "trechos;", len(escolhidos), "sorteados", flush=True)
    (DIR / "sem-notas.json").write_text(json.dumps(sem_notas, ensure_ascii=False, indent=1), encoding="utf-8")
    print(feitos, "trechos de teste com referência;", len(sem_notas), "sessões sem notas no Escriba;", "sem áudio" if args.sem_audio else "com áudio")
    return 0


def cadastro(args) -> int:
    url = f"{API}/deputados?dataInicio={JANELA[0]}&dataFim={JANELA[1]}&itens=100&ordem=ASC&ordenarPor=nome"
    deps = []
    while url:
        j = _json(url); deps += j["dados"]
        url = next((l["href"] for l in j.get("links") or [] if l.get("rel") == "next"), None)
    hoje = dt.date.today().isoformat()
    vistos, ver = set(), []
    for d in sorted({d["id"]: d for d in deps}.values(), key=lambda d: d["nome"]):
        det = _json(f"{API}/deputados/{d['id']}")["dados"]
        nome, civil = det["ultimoStatus"].get("nomeEleitoral") or d["nome"], det.get("nomeCivil")
        fonte = {"fonte": "camara-deputados", "url": f"{API}/deputados/{d['id']}", "coletado_em": hoje, "detalhe": f"id {d['id']}"}
        i = slug(nome)
        if i in vistos:
            i = f"{i}-{d['id']}"
        vistos.add(i)
        ver.append({"id": i, "nome_parlamentar": nome, "nome_civil": civil, "partido": d.get("siglaPartido"),
                    "fontes": {"nome_parlamentar": [{**fonte, "valor": nome}],
                               **({"nome_civil": [{**fonte, "valor": civil}]} if civil else {}),
                               **({"partido": [{**fonte, "valor": d["siglaPartido"]}]} if d.get("siglaPartido") else {})}})
    destino = RAIZ / "dados" / "cidades" / f"{bc.CASA}.yaml"
    cab = ("# Câmara dos Deputados — cadastro para o BENCHMARK contra a taquigrafia, não uma 'cidade'.\n"
           "# Gerado por pesquisa/scripts/benchmark_camara.py cadastro (dados abertos da Câmara, deputados em exercício\n"
           "# entre 01/02/2025 e 10/11/2026). O ritual é escrito SÓ olhando dados/camara-deputados/dev-rito/.\n")
    ritual = {"anuncio": [], "fim": []}
    if destino.exists():
        atual = destino.read_text(encoding="utf-8")
        ritual = yaml.safe_load(atual).get("ritual") or ritual
        cab = "".join(l + "\n" for l in atual.splitlines() if l.startswith("#"))
    cfg = {"cidade": "Câmara dos Deputados", "uf": "DF", "canal_youtube": "", "procedencia_obrigatoria": True,
           "ritual": ritual, "vereadores": ver}
    destino.write_text(cab + yaml.safe_dump(cfg, allow_unicode=True, sort_keys=False), encoding="utf-8")
    print(json.dumps({"escrito": str(destino), "deputados": len(ver)}, ensure_ascii=False))
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="modo", required=True)
    s = sub.add_parser("amostra"); s.add_argument("--teste", type=int, default=10); s.add_argument("--dev", type=int, default=10)
    s.add_argument("--forcar", action="store_true")
    s = sub.add_parser("coletar"); s.add_argument("--k", type=int, default=3); s.add_argument("--sem-audio", action="store_true")
    sub.add_parser("cadastro")
    a = ap.parse_args(argv)
    return {"amostra": amostra, "coletar": coletar, "cadastro": cadastro}[a.modo](a)


if __name__ == "__main__":
    sys.exit(main())
