#!/usr/bin/env python3
"""Benchmark contra a taquigrafia do Senado (ver `legis/benchmark_senado.py`).

Modos:
  cadastro   escreve dados/cidades/senado.yaml a partir da lista oficial de senadores
             em exercício (nome parlamentar e nome civil, com procedência);
  coletar    escolhe sessões recentes, sorteia quartos com fala e baixa o áudio
             oficial de cada um, com a referência taquigráfica ao lado;
  medir      compara cada transcrição com a referência e escreve
             dados/senado/benchmark.json (por quarto e agregado).

A transcrição em si roda pelo pipeline de sempre (`python -m legis.asr senado
q<codigo> --vies ...`), onde estiverem o faster-whisper e os pesos.
"""
from __future__ import annotations

import argparse
import datetime as dt
import http.client
import json
import sys
import time
from collections import Counter
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(RAIZ))

import yaml  # noqa: E402

from legis import benchmark_senado as bs  # noqa: E402
from legis.armazenamento import Armazem, ErroArmazenamento  # noqa: E402
from legis.senado import _get, _lista, cliente_senado  # noqa: E402
from legis.sapl import ErroSapl  # noqa: E402

DISCURSOS = RAIZ / "dados" / "congresso" / "senado" / "sf_discursos.jsonl"
SAIDA = RAIZ / "dados" / "senado" / "benchmark.json"
BLOCOS = RAIZ / "dados" / "senado" / "referencia-blocos"
SAIDA_ATRIB = RAIZ / "dados" / "senado" / "atribuicao.json"
ENCONTROS = RAIZ / "dados" / "senado" / "encontros"


def _slug(s: str) -> str:
    import re
    import unicodedata
    t = unicodedata.normalize("NFKD", s.lower())
    t = "".join(c for c in t if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", "-", t).strip("-")


def cadastro(args) -> int:
    cli = cliente_senado()
    rel: Counter = Counter()
    url = "https://legis.senado.leg.br/dadosabertos/senador/lista/atual.json"
    d = _get(cli, "dadosabertos/senador/lista/atual.json", rel)
    sens = [p.get("IdentificacaoParlamentar") or {} for p in _lista(
        ((d.get("ListaParlamentarEmExercicio") or {}).get("Parlamentares") or {}).get("Parlamentar"))]
    hoje = dt.date.today().isoformat()
    vereadores = []
    for s in sorted(sens, key=lambda s: s.get("NomeParlamentar") or ""):
        nome = s.get("NomeParlamentar")
        civil = s.get("NomeCompletoParlamentar")
        if not nome:
            continue
        fonte = {"fonte": "senado", "url": url, "coletado_em": hoje,
                 "detalhe": f"CodigoParlamentar {s.get('CodigoParlamentar')}"}
        v = {"id": _slug(nome), "nome_parlamentar": nome, "nome_civil": civil,
             "partido": s.get("SiglaPartidoParlamentar"),
             "fontes": {"nome_parlamentar": [{**fonte, "valor": nome}],
                        **({"nome_civil": [{**fonte, "valor": civil}]} if civil else {}),
                        **({"partido": [{**fonte, "valor": s["SiglaPartidoParlamentar"]}]}
                           if s.get("SiglaPartidoParlamentar") else {})}}
        vereadores.append(v)
    cab = (
        "# Senado Federal — cadastro para o BENCHMARK contra a taquigrafia, não uma\n"
        "# 'cidade'. Gerado por pesquisa/scripts/benchmark_senado.py cadastro a partir da lista\n"
        "# oficial de senadores em exercício (dados abertos do Senado). Os campos de\n"
        "# 'vereadores' são o mesmo modelo de dados: a Casa muda, o esquema não.\n"
        "#\n"
        "# O ritual abaixo é o do Plenário do Senado como aparece nas notas\n"
        "# taquigráficas ('Concedo a palavra ao Senador X', 'Com a palavra o\n"
        "# Senador X'). É semente para medir, e a medição dirá se basta.\n")
    cfg = {
        "cidade": "Senado Federal",
        "uf": "DF",
        "canal_youtube": "",
        "procedencia_obrigatoria": True,
        "ritual": {
            "anuncio": [
                r"conced(?:o|eu)\s+a\s+palavra\s+(?:ao|à)\s+(?:nobre\s+)?senador(?:a)?",
                r"com a palavra,?\s+(?:o|a)\s+senador(?:a)?",
                r"(?:o|a)\s+(?:primeiro|primeira|próximo|próxima|segundo|segunda)\s+inscrit[oa]\s+é\s+(?:o|a)\s+senador(?:a)?",
                r"tem a palavra\s+(?:o|a)\s+senador(?:a)?",
            ],
            "fim": ["muito obrigad[oa],? (?:sr\\.?|senhor) presidente", "era o que eu tinha a dizer"],
        },
        "vereadores": vereadores,
    }
    destino = RAIZ / "dados" / "cidades" / "senado.yaml"
    if destino.exists():
        # o ritual e o cabeçalho que o documenta são congelados à parte
        # (tirados do conjunto de desenvolvimento, ver o cabeçalho); renovar
        # a lista de senadores não pode desfazê-los
        atual = destino.read_text(encoding="utf-8")
        cfg["ritual"] = yaml.safe_load(atual)["ritual"]
        cab = "".join(l + "\n" for l in atual.splitlines() if l.startswith("#"))
    destino.write_text(cab + yaml.safe_dump(cfg, allow_unicode=True, sort_keys=False), encoding="utf-8")
    from legis.cadastro import Cadastro
    c = Cadastro.carregar(destino)
    print(json.dumps({"escrito": str(destino), "senadores": len(c)}, ensure_ascii=False))
    return 0


def sessoes_recentes(n: int) -> list[str]:
    vistas: dict[str, str] = {}
    for linha in DISCURSOS.open(encoding="utf-8"):
        r = json.loads(linha)["registro"]
        s, d = str(r.get("sessao") or ""), r.get("data") or ""
        if s and d > vistas.get(s, ""):
            vistas[s] = d
    return [s for s, _ in sorted(vistas.items(), key=lambda x: x[1], reverse=True)[:n]]


def coletar(args) -> int:
    cli = cliente_senado()
    rel: Counter = Counter()
    feitos, falhas = [], []
    for sessao in (args.lista_sessoes or sessoes_recentes(args.sessoes)):
        try:
            notas = _get(cli, f"dadosabertos/taquigrafia/notas/sessao/{sessao}", rel)
        except ErroSapl as e:
            falhas.append({"sessao": sessao, "erro": str(e)[:200]})
            continue
        quartos = bs.quartos_da_sessao(notas)
        escolhidos = bs.amostrar(quartos, args.por_sessao, semente=int(sessao))
        for q in escolhidos:
            try:
                reg = bs.baixar_quarto(q)
                feitos.append({"quarto": bs.sessao_id(q), "sessao": sessao,
                               "bytes": reg["original"]["filesize"]})
            except (ErroArmazenamento, OSError, http.client.HTTPException) as e:
                # download cortado no meio (IncompleteRead) é falha do quarto, não da coleta
                falhas.append({"quarto": bs.sessao_id(q), "erro": str(e)[:200]})
            time.sleep(bs.PAUSA_S)
    print(json.dumps({"quartos": feitos, "falhas": falhas, "requisicoes_api": dict(rel)},
                     ensure_ascii=False))
    return 0 if not falhas else 1


def _excluidas() -> set[str]:
    """Sessões que já servem a outra coisa: o benchmark de transcrição e o
    conjunto de desenvolvimento do ritual. Bloco de atribuição não pode vir delas."""
    s = set()
    for f in (RAIZ / "dados" / "senado" / "referencia").glob("q*.json"):
        s.add(str(json.loads(f.read_text(encoding="utf-8")).get("sessao_codigo")))
    for f in (RAIZ / "dados" / "senado" / "dev-rito").glob("notas-*.json"):
        s.add(f.stem.removeprefix("notas-"))
    return s


def bloco(args) -> int:
    """Blocos de quartos consecutivos de sessões deliberativas, para medir atribuição."""
    import random
    from legis import atribuicao_senado as at
    cli = cliente_senado()
    rel: Counter = Counter()
    BLOCOS.mkdir(parents=True, exist_ok=True)
    prontos = [d for d in BLOCOS.iterdir() if d.is_dir()]
    feitos, falhas = [], []
    if len(prontos) < args.sessoes:
        excluir = _excluidas() | {d.name for d in prontos}
        candidatas = [s for s in sessoes_recentes(400) if s not in excluir]
        random.Random(args.semente).shuffle(candidatas)
        for sessao in candidatas:
            if len(prontos) >= args.sessoes:
                break
            try:
                notas = _get(cli, f"dadosabertos/taquigrafia/notas/sessao/{sessao}", rel)
            except ErroSapl as e:
                falhas.append({"sessao": sessao, "erro": str(e)[:200]})
                continue
            qs = bs.quartos_da_sessao(notas)
            if not qs or "Deliberativa" not in (qs[0].get("sessao_descricao") or ""):
                continue
            escolhidos = at.escolher_bloco(qs, args.quartos, semente=int(sessao))
            if not escolhidos:
                continue
            d = BLOCOS / sessao
            for q in escolhidos:
                bs.escrever_referencia(q, d)
            prontos.append(d)
    # áudio de cada quarto dos blocos (idempotente: o que já existe não volta)
    for d in prontos:
        for ref in sorted(d.glob("q*.json")):
            q = json.loads(ref.read_text(encoding="utf-8"))
            try:
                reg = bs.baixar_quarto({**q, "link_audio": q.get("link_audio") or _link(cli, q, rel)},
                                       raiz_ref=d)
                feitos.append({"quarto": ref.stem, "bytes": reg["original"]["filesize"]})
            except (ErroArmazenamento, OSError, ErroSapl, KeyError, http.client.HTTPException) as e:
                # transferência cortada no meio (IncompleteRead) fica para a próxima volta
                falhas.append({"quarto": ref.stem, "erro": str(e)[:200]})
    print(json.dumps({"blocos": [d.name for d in prontos], "quartos": len(feitos),
                      "falhas": falhas[:5]}, ensure_ascii=False))
    return 0 if not falhas else 1


def encontros(args) -> int:
    """Baixa o que o Senado publicou sobre cada sessão do benchmark e dos blocos
    (inscritos, pauta, finalidade): é a fonte do vocabulário da sessão."""
    cli = cliente_senado()
    rel: Counter = Counter()
    destino = RAIZ / "dados" / "senado" / "encontros"
    destino.mkdir(parents=True, exist_ok=True)
    sessoes = set()
    for f in [*(RAIZ / "dados" / "senado" / "referencia").glob("q*.json"), *BLOCOS.glob("*/q*.json")]:
        sessoes.add(str(json.loads(f.read_text(encoding="utf-8")).get("sessao_codigo")))
    feitos, falhas = 0, []
    for s in sorted(sessoes):
        alvo = destino / f"{s}.json"
        if alvo.exists() and alvo.stat().st_size > 100:
            continue
        try:
            d = _get(cli, f"dadosabertos/plenario/encontro/{s}", rel)
            alvo.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
            feitos += 1
        except ErroSapl as e:
            falhas.append({"sessao": s, "erro": str(e)[:200]})
        time.sleep(bs.PAUSA_S)
    print(json.dumps({"sessoes": len(sessoes), "baixados": feitos, "falhas": falhas}, ensure_ascii=False))
    return 0


def _link(cli, q, rel):
    """A referência guarda o texto, não o link do áudio: busca de novo nas notas da sessão."""
    notas = _get(cli, f"dadosabertos/taquigrafia/notas/sessao/{q['sessao_codigo']}", rel)
    for x in bs.quartos_da_sessao(notas):
        if x["codigo"] == q["codigo"]:
            return x["link_audio"]
    raise KeyError(f"quarto {q['codigo']} sem áudio nas notas")


def atribuicao(args) -> int:
    """Quem falou: sistema (ritual) contra os taquígrafos, nos blocos."""
    from legis import atribuicao_senado as at
    from legis.cadastro import Cadastro
    from legis.procedencia import atribuir, resumo
    cad = Cadastro.carregar(RAIZ / "dados" / "cidades" / "senado.yaml")
    arm = Armazem("senado")
    saida = {"medido_em": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
             "vies": args.vies, "ritual": "dados/cidades/senado.yaml (congelado; ver pesquisa/scripts/avaliar_rito_senado.py)",
             "blocos": []}
    total = {k: Counter() for k in ("publicavel", "maquina")}
    rotuladas = 0
    for d in sorted(p for p in BLOCOS.iterdir() if p.is_dir()) if BLOCOS.exists() else []:
        refs = sorted((json.loads(f.read_text(encoding="utf-8")) for f in d.glob("q*.json")),
                      key=lambda r: int(r.get("sequencia") or 0))
        trans = []
        for r in refs:
            p = arm.dir_transcricoes / f"q{r['codigo']}_{args.modelo}_{args.vies}.json"
            if not p.exists():
                break
            trans.append(json.loads(p.read_text(encoding="utf-8")))
        if len(trans) < len(refs):
            saida["blocos"].append({"sessao": d.name, "pendente": f"{len(trans)}/{len(refs)} transcritos"})
            continue
        segs = at.concatenar(trans)
        data = (refs[0].get("inicio") or "")[:10]
        atribs = atribuir(cad, segs, data)
        rot = at.alinhar_bloco(refs, segs)
        res = at.pontuar(atribs, rot, segs,
                         lambda nome: (cad.resolver_falante(nome.title(), data) or [None])[0])
        res["procedencias"] = resumo(atribs)
        saida["blocos"].append({"sessao": d.name, "descricao": refs[0].get("sessao_descricao"),
                                "quartos": len(refs), **res})
        rotuladas += res["palavras_rotuladas"]
        for k in total:
            total[k].update({c: v for c, v in res[k].items() if isinstance(v, int)})
    saida["total"] = {"palavras_rotuladas": rotuladas, "tipo_2": None}
    for k, c in total.items():
        atrib = c["certo"] + c["tipo_1"]
        saida["total"][k] = {**dict(c), "atribuidas": atrib,
                             "cobertura": round(atrib / rotuladas, 4) if rotuladas else None,
                             "precisao": round(c["certo"] / atrib, 4) if atrib else None}
    SAIDA_ATRIB.write_text(json.dumps(saida, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    print(json.dumps(saida["total"], ensure_ascii=False))
    return 0


def _hipotese(arm: Armazem, sid: str, vies: str, modelo: str, cad=None, sessao: str | None = None) -> str | None:
    """`<vies>-corrigido`: a transcrição `<vies>` com o vocabulário aplicado DEPOIS
    da decodificação (legis/correcao_lexica.py): cadastro + siglas da pauta da
    sessão. Não roda modelo: é a mesma transcrição, reescrita só onde soa igual."""
    corrigir = vies.endswith("-corrigido")
    base = vies[:-len("-corrigido")] if corrigir else vies
    p = arm.dir_transcricoes / f"{sid}_{modelo}_{base}.json"
    if not p.exists():
        return None
    segs = json.loads(p.read_text(encoding="utf-8"))["segmentos"]
    if corrigir and cad is not None:
        from legis import correcao_lexica as cl
        from legis.vocabulario_sessao import ler
        enc_p = ENCONTROS / f"{sessao}.json"
        enc = ler(enc_p) if sessao and enc_p.exists() else None
        segs = cl.corrigir(segs, cl.indice(cl.entradas_do_senado(cad, enc, sessao)))
    return " ".join(s["texto"] for s in segs)


def medir(args) -> int:
    from legis.cadastro import Cadastro
    cad = Cadastro.carregar(RAIZ / "dados" / "cidades" / "senado.yaml")
    nomes = sorted({n for v in cad for n in [v.nome_parlamentar, *(v.variacoes or [])] if n})
    arm = Armazem("senado")
    por_vies: dict[str, list] = {}
    detalhes = []
    if any(v.endswith("-corrigido") for v in args.vieses):
        try:
            import wordfreq  # noqa: F401  (a correção pelo som usa a frequência das palavras)
        except ImportError:
            args.vieses = [v for v in args.vieses if not v.endswith("-corrigido")]
            print("AVISO: wordfreq não instalado; configuração -corrigido fica de fora desta medida "
                  "(pip install wordfreq)", file=sys.stderr)
    for ref_path in sorted((RAIZ / "dados" / "senado" / "referencia").glob("q*.json")):
        sid = ref_path.stem
        ref = json.loads(ref_path.read_text(encoding="utf-8"))
        linha = {"quarto": sid, "sessao": ref.get("sessao_descricao"), "oradores": ref.get("oradores")}
        for vies in args.vieses:
            hip = _hipotese(arm, sid, vies, args.modelo, cad, str(ref.get("sessao_codigo") or ""))
            if hip is None:
                continue
            m = bs.medir_quarto(ref["texto"], hip, nomes, ref.get("texto_anterior") or "",
                                ref.get("texto_seguinte") or "", cad=cad)
            linha[vies] = m
            por_vies.setdefault(vies, []).append(m)
        detalhes.append(linha)
    resultado = {
        "medido_em": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "modelo": args.modelo,
        "referencia": "notas taquigráficas do Senado (texto editado; ver legis/benchmark_senado.py)",
        "agregado": {v: bs.agregar_com_recorte(ms) for v, ms in por_vies.items()},
        "quartos": detalhes,
    }
    SAIDA.parent.mkdir(parents=True, exist_ok=True)
    SAIDA.write_text(json.dumps(resultado, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(resultado["agregado"], ensure_ascii=False))
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="modo", required=True)
    sub.add_parser("cadastro")
    c = sub.add_parser("coletar")
    c.add_argument("--sessoes", type=int, default=6)
    c.add_argument("--por-sessao", type=int, default=4)
    c.add_argument("--lista-sessoes", nargs="+", default=None,
                   help="códigos de sessão explícitos (senão, as mais recentes do arquivo local de discursos)")
    b = sub.add_parser("bloco")
    b.add_argument("--sessoes", type=int, default=2)
    b.add_argument("--quartos", type=int, default=12)
    b.add_argument("--semente", type=int, default=20261105)
    sub.add_parser("encontros")
    at_ = sub.add_parser("atribuicao")
    at_.add_argument("--modelo", default="large-v3")
    at_.add_argument("--vies", default="semprompt")
    m = sub.add_parser("medir")
    m.add_argument("--modelo", default="large-v3")
    m.add_argument("--vieses", nargs="+", default=["semprompt", "hotwords", "hotwords-recuperado",
                                                   "hotwords-pauta-recuperado", "semprompt-corrigido"])
    a = ap.parse_args(argv)
    return {"cadastro": cadastro, "coletar": coletar, "medir": medir, "bloco": bloco,
            "atribuicao": atribuicao, "encontros": encontros}[a.modo](a)


if __name__ == "__main__":
    sys.exit(main())
