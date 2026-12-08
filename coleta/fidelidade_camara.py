#!/usr/bin/env python3
"""Fidelidade à orientação do partido e ao governo, deputado a deputado, por ano.

Uso: coleta/fidelidade_camara.py --anos 2003-2026 [--saida dados/congresso/fidelidade]

Fonte: arquivos anuais dos dados abertos da Câmara (votacoes, votacoesVotos,
votacoesOrientacoes). Um ano por vez: baixa, conta e apaga o bruto.

Regras, escritas antes de olhar resultado:
  - só votação nominal de plenário (siglaOrgao == "PLEN");
  - orientação do partido = linha de orientação cuja bancada é exatamente a
    sigla do partido do deputado naquele voto. Bloco ("Bl UniPpFdr...") e
    federação não são desmontados em partidos: o nome vem abreviado e cortado,
    e adivinhar quem está dentro seria inventar. O quanto isso deixa de fora
    sai na conta (`cobertura_partido`);
  - orientação "Liberado" não conta (não há o que seguir);
  - voto que conta: Sim, Não, Obstrução, Abstenção. "Art. 17" (quem preside)
    não conta;
  - alinhado = voto igual à orientação. Obstrução orientada e o deputado
    ausente não é contado: ausência não está no arquivo de votos;
  - bancada conjunta escrita por extenso ("PL/PSL", "Fdr PT-PCdoB-PV") vale
    para cada partido da lista que não tiver orientação própria;
  - bloco escrito inteiro em CamelCase ("Bl MdbPsdRepPode") é desmontado só
    se toda parte for sigla de partido com voto no ano; sigla abreviada da
    bancada ("Republican", "Solidaried", "Podemos") casa com a do partido;
  - governo: a mesma regra com a bancada "Governo" (nos anos 2000, "GOV.");
  - obstrução: se o partido orienta Obstrução e o deputado presente vota Não,
    conta como desalinhado; quem obstrui saindo do plenário não aparece no
    arquivo de votos e não conta.
  - bloco com nome cortado ("Bl UniPpPsd...") e composição oficial (regra de
    12/11/2026, escrita antes de medir): a Câmara publica, por legislatura, os
    blocos parlamentares com data de criação e de extinção e cada partido com
    data de adesão e de desligamento (SitCamaraWS, ObterPartidosBlocoCD). No
    dia da votação, o nome cortado é ligado a um bloco oficial só se
      (a) as partes escritas antes do corte, tiradas as de federação (partido
          que no dia é membro de federação oficial) e a última parte quando ela
          for ambígua, forem pelo menos 2, e todas membros do bloco no dia;
      (b) só UM bloco parlamentar em vigor no dia satisfizer (a).
    A orientação desse bloco vale então para cada partido membro no dia, com
    adesão antes do dia e desligamento depois dele (o dia da adesão e o do
    desligamento ficam de fora: na dúvida, não). Precedência: linha própria do
    partido > bancada conjunta ou bloco escrito inteiro > bloco oficial > partes
    escritas do nome cortado. Dois blocos oficiais discordando sobre o mesmo
    partido na mesma votação anulam. Partido de federação não ganha orientação
    pela composição oficial (a lista oficial não traz a data em que a federação
    entrou no bloco); continua valendo para ele só a parte escrita do nome.
    Nada é casado por semelhança de nome.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import unicodedata
import xml.etree.ElementTree as ET
from collections import defaultdict
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ))
from legis.rede import Bloqueio, abrir  # noqa: E402
BASE = "https://dadosabertos.camara.leg.br/arquivos/{t}/json/{t}-{a}.json"
VALIDOS = {"sim", "nao", "obstrucao", "abstencao"}


def norm(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", (s or "").strip().lower())
                   if not unicodedata.combining(c)).replace(".", "").replace(" ", "")


# Sigla abreviada da bancada -> sigla do partido. Sem esta tabela, "Republican",
# "Solidaried", "SDD" e "Podemos" não casavam com REPUBLICANOS, SOLIDARIEDADE/SD e
# PODE, e a orientação existente era descartada.
APELIDOS = {"republican": "republicanos", "solidaried": "solidariedade", "sdd": "solidariedade",
            "sd": "solidariedade", "podemos": "pode", "cidadan": "cidadania",
            # partes abreviadas dentro de bloco CamelCase ("Bl MdbPsdRepPode", "NovoCidPv")
            "rep": "republicanos", "cid": "cidadania", "uni": "uniao",
            # 2018: bancada "Patriota", deputado registrado como "PATRI"
            "patri": "patriota"}

# Lista fechada: toda sigla de partido com deputado votando em plenário em
# algum ano de 2003 a 2026 (arquivos anuais da Câmara). Bloco só é desmontado
# se toda parte estiver aqui; antes exigia deputado naquele ano, o que
# derrubava bloco legítimo com partido sem bancada (2013, PTC).
PARTIDOS = frozenset("""avante cidadania dc dem mdb missao novo pan patriota pcdob pdt pen pfl phs pl pmb pmdb
    pmn pmr pode pp ppb ppl pps pr prb prd prona pros prp prtb psb psc psd psdb psdc psl psol pt ptb ptc ptdob
    ptn pv rede republicanos solidariedade uniao""".split())


def canon(s: str) -> str:
    n = norm(s)
    return APELIDOS.get(n, n)


def cortado(bruto: str) -> bool:
    """Nome de bancada cortado pela Câmara ("Bl UniPpFdr...", "PmdbPtPpPrPtbPsc..")."""
    b = bruto.strip()
    return ".." in b or (b.endswith(".") and norm(b) != "gov")


def partidos_do_bloco(bruto: str, conhecidos: set[str]) -> list[str] | None:
    """Bloco escrito inteiro em CamelCase ("Bl MdbPsdRepPode", "PmdbPtc") -> partidos.

    Só desmonta se toda parte, depois dos apelidos, estiver na lista fechada de
    partidos (`PARTIDOS`) ou tiver deputado votando naquele ano. Bloco cortado ("...") ou com parte desconhecida
    fica de fora: adivinhar quem está dentro seria inventar.
    """
    if cortado(bruto):
        return None
    corpo = re.sub(r"^Bl\s+", "", bruto.strip())
    # "PtdoB" (2015-2016) também é uma sigla só
    sigla = r"PCdoB|PTdoB|[A-Z][a-z]*doB|[A-Z][a-z]+"
    if " " in corpo or not re.fullmatch(f"(?:{sigla})+", corpo):
        return None
    partes = [canon(t) for t in re.findall(sigla, corpo)]
    if len(partes) < 2 or any(t not in conhecidos and t not in PARTIDOS for t in partes):
        return None
    return partes


def _casa(t: str, final: bool) -> str | None:
    """Uma parte de nome CamelCase -> sigla da lista fechada, ou None se incerta."""
    n = canon(t)
    cands = sorted(x for x in PARTIDOS if x.startswith(n))
    if final:   # pode estar cortada no meio: só com um candidato possível, e 3 letras ou mais
        return cands[0] if len(cands) == 1 and len(n) >= 3 else None
    if n in PARTIDOS:
        return n
    return cands[0] if len(cands) == 1 and len(n) >= 3 else None


def partidos_certos_do_cortado(bruto: str) -> list[str] | None:
    """Nome cortado ("Bl UniPpFdrPsdbCid...") -> só os partidos escritos antes do corte.

    Pré-registro em docs/verificacoes.md. "Fdr" é pulado; parte do meio casa com
    sigla exata ou prefixo único (>= 3 letras); a última só entra com um
    candidato possível. Qualquer parte do meio desconhecida derruba o bloco.
    """
    if not cortado(bruto):
        return None
    corpo = re.sub(r"^Bl\s+", "", bruto.strip()).rstrip(".")
    sigla = r"PCdoB|PTdoB|[A-Z][a-z]*doB|[A-Z]{2,}(?=[A-Z][a-z]|$)|[A-Z][a-z]+"
    if not corpo or " " in corpo or not re.fullmatch(f"(?:{sigla})+", corpo):
        return None
    toks = re.findall(sigla, corpo)
    out = []
    for i, t in enumerate(toks):
        if t.lower() == "fdr":
            continue
        x = _casa(t, final=(i == len(toks) - 1))
        if x is None:
            if i == len(toks) - 1:
                continue
            return None
        out.append(x)
    return out or None


BLOCOS_URL = ("https://www.camara.leg.br/SitCamaraWS/Deputados.asmx/ObterPartidosBlocoCD"
              "?idBloco=&numLegislatura={l}")


def legislatura(a: int) -> int:
    """Legislatura que cobre o ano (fevereiro a dezembro): 2023-2026 -> 57."""
    return (a - 1795) // 4


def _iso(d: str) -> str | None:
    d = (d or "").strip()
    m = re.fullmatch(r"(\d{2})/(\d{2})/(\d{4})", d)
    return f"{m[3]}-{m[2]}-{m[1]}" if m else None


def ler_blocos_xml(texto: str | bytes) -> list[dict]:
    """XML de ObterPartidosBlocoCD -> [{id, nome, tipo, ini, fim, partidos: [(sigla canônica, ini, fim)]}].

    tipo 1 = bloco parlamentar, 2 = federação (como a Câmara codifica em codTipoBloco)."""
    raiz = ET.fromstring(texto)
    out = []
    for b in raiz.iter("bloco"):
        g = lambda e, t: (e.findtext(t) or "").strip()  # noqa: E731
        ps = [(canon(g(p, "siglaPartido")), _iso(g(p, "dataAdesaoPartido")), _iso(g(p, "dataDesligamentoPartido")))
              for p in b.iter("partido")]
        out.append({"id": g(b, "idBloco"), "nome": g(b, "nomeBloco"), "tipo": g(b, "codTipoBloco"),
                    "ini": _iso(g(b, "dataCriacaoBloco")), "fim": _iso(g(b, "dataExtincaoBloco")), "partidos": ps})
    return out


def _vigente(dia: str, ini: str | None, fim: str | None) -> bool:
    """Estritamente depois do início e antes do fim: o próprio dia da mudança fica de fora."""
    return bool(dia) and bool(ini) and ini < dia and (not fim or dia < fim)


def membros_no_dia(bloco: dict, dia: str) -> set[str]:
    if not _vigente(dia, bloco["ini"], bloco["fim"]):
        return set()
    return {s for s, i, f in bloco["partidos"] if _vigente(dia, i, f)}


def bloco_oficial_do_cortado(bruto: str, dia: str, blocos: list[dict]) -> tuple[str, list[str]] | None:
    """Nome cortado + dia -> (id do bloco oficial, partidos membros no dia), ou None se não der para ter certeza."""
    if not blocos or not dia or not cortado(bruto):
        return None
    corpo = re.sub(r"^Bl\s+", "", bruto.strip()).rstrip(".")
    sigla = r"PCdoB|PTdoB|[A-Z][a-z]*doB|[A-Z]{2,}(?=[A-Z][a-z]|$)|[A-Z][a-z]+"
    if not corpo or " " in corpo or not re.fullmatch(f"(?:{sigla})+", corpo):
        return None
    toks = re.findall(sigla, corpo)
    federados = set()
    for b in blocos:
        if b["tipo"] == "2":
            federados |= membros_no_dia(b, dia)
    escritos = []
    for i, t in enumerate(toks):
        if t.lower() == "fdr":
            continue
        x = _casa(t, final=(i == len(toks) - 1))
        if x is None:
            if i == len(toks) - 1:
                continue        # última parte cortada e ambígua: não serve para identificar
            return None
        if x not in federados:
            escritos.append(x)
    if len(escritos) < 2:
        return None
    cands = []
    for b in blocos:
        if b["tipo"] != "1":
            continue
        m = membros_no_dia(b, dia)
        if m and all(x in m for x in escritos):
            cands.append((b["id"], sorted(m)))
    return cands[0] if len(cands) == 1 else None


def carregar_blocos(a: int, pasta: Path, rede: bool = True) -> list[dict]:
    """Blocos oficiais das legislaturas que tocam o ano (a anterior, por causa de janeiro), com cache em `pasta`."""
    out = []
    for leg in sorted({legislatura(a), legislatura(a) - 1}):
        arq = pasta / f"ObterPartidosBlocoCD-{leg}.xml"
        if not arq.exists():
            if not rede:
                continue
            pasta.mkdir(parents=True, exist_ok=True)
            dados = abrir(BLOCOS_URL.format(l=leg), aceita="*/*", timeout=120)
            ler_blocos_xml(dados)          # só grava o que se lê
            arq.write_bytes(dados)
            time.sleep(10)                 # Crawl-delay de www.camara.leg.br
        out += ler_blocos_xml(arq.read_bytes())
    return out


def baixar(t: str, a: int, pasta: Path) -> list[dict] | None:
    destino = pasta / f"{t}-{a}.json"
    for tentativa in range(3):
        try:
            destino.write_bytes(abrir(BASE.format(t=t, a=a), timeout=600))
            d = json.loads(destino.read_bytes())["dados"]
            destino.unlink()
            return d
        except Bloqueio:
            raise
        except Exception as e:  # noqa: BLE001  (rede: vira falha registrada do ano)
            if getattr(e, "code", None) == 404:
                return None
            time.sleep(5 * (tentativa + 1))
    return None


def ano(a: int, pasta: Path, blocos: list[dict] | None = None) -> dict:
    vot = baixar("votacoes", a, pasta)
    ori = baixar("votacoesOrientacoes", a, pasta)
    vos = baixar("votacoesVotos", a, pasta)
    if not vot or not vos or not ori:   # inclui arquivo que chega com "dados": []
        # sem orientações o ano sairia com cobertura zero, sem aviso
        return {"ano": a, "ausente": True, "motivo": "arquivo faltando: " + ", ".join(
            n for n, x in (("votacoes", vot), ("votacoesOrientacoes", ori), ("votacoesVotos", vos)) if not x)}
    plen = {v["id"]: v.get("data") for v in vot if v.get("siglaOrgao") == "PLEN"}
    conhecidos = {canon((v.get("deputado_") or {}).get("siglaPartido")) for v in vos}
    orient: dict[str, dict[str, str]] = defaultdict(dict)
    ligados: dict[str, dict] = {}    # nome cortado -> {bloco oficial: votações}, para conferência
    for o in ori or []:
        if o["idVotacao"] not in plen:
            continue
        bruto, val = o.get("siglaBancada") or "", norm(o.get("orientacao"))
        ov = orient[o["idVotacao"]]
        ov[canon(bruto)] = val
        if not val:
            continue   # linha conjunta em branco não tapa, por herança, a orientação real de outra linha
        # Bancada conjunta escrita por extenso ("PL/PSL", "Fdr PT-PCdoB-PV"):
        # cada partido da lista herda a orientação, salvo se tiver a própria.
        # Nome cortado ("Bl UniPpFdr...") não é desmontado.
        if not cortado(bruto) and re.search(r"[/-]", bruto):
            for parte in re.split(r"[/-]", re.sub(r"^(Fdr|Federa\S*)\s+", "", bruto.strip())):
                ov.setdefault("~" + canon(parte), val)
        else:
            for parte in partidos_do_bloco(bruto, conhecidos) or []:
                ov.setdefault("~" + parte, val)
            # Nome cortado: só as partes escritas antes do corte, com precedência
            # menor; conflito entre dois cortados na mesma votação anula.
            for parte in partidos_certos_do_cortado(bruto) or []:
                k = "\u2248" + parte
                ov[k] = val if ov.get(k, val) == val else "?"
            # Nome cortado com composição oficial do bloco no dia (regra de 12/11/2026, no cabeçalho)
            achado = bloco_oficial_do_cortado(bruto, str(plen[o["idVotacao"]] or "")[:10], blocos or [])
            if cortado(bruto):
                lg = ligados.setdefault(bruto, {})
                lg[achado[0] if achado else "-"] = lg.get(achado[0] if achado else "-", 0) + 1
            for parte in (achado[1] if achado else []):
                k = "\u00a7" + parte
                ov[k] = val if ov.get(k, val) == val else "?"
    dep: dict[str, dict] = {}
    tot = defaultdict(int)
    # Por partido do voto: quem trocou de partido no ano tem uma linha
    # por partido; e o voto "Não" com o partido em Obstrução, que a regra conta como não seguir, sai contado à parte
    desal, obst = defaultdict(int), defaultdict(int)
    cob_pp: dict[str, list[int]] = defaultdict(lambda: [0, 0, 0])   # sigla -> [votos, com orientação, pelo bloco oficial]
    for v in vos:
        if v["idVotacao"] not in plen:
            continue
        voto = norm(v.get("voto"))
        if voto not in VALIDOS:
            continue
        d = v.get("deputado_") or {}
        did = str(d.get("id"))
        reg = dep.setdefault(did, {"id": did, "nome": d.get("nome"), "uf": d.get("siglaUf"),
                                   "partidos": defaultdict(int), "por_partido": {}, "votos": 0,
                                   "com_orientacao_partido": 0, "alinhados_partido": 0,
                                   "com_orientacao_governo": 0, "alinhados_governo": 0})
        reg["votos"] += 1
        tot["votos"] += 1
        p = canon(d.get("siglaPartido"))
        sig = d.get("siglaPartido") or "?"
        reg["partidos"][sig] += 1
        # [votos, com orientação do partido, alinhados, com orientação do governo, alinhados, primeiro e último dia]
        pp = reg["por_partido"].setdefault(sig, [0, 0, 0, 0, 0, None, None])
        pp[0] += 1
        dia = str(plen[v["idVotacao"]] or "")[:10]
        if dia:
            pp[5] = min(pp[5] or dia, dia)
            pp[6] = max(pp[6] or dia, dia)
        o = orient.get(v["idVotacao"], {})
        # Linha própria do partido em branco quer dizer "sem orientação" e não
        # pode cair para a do bloco; por isso a precedência é por presença da chave, não por valor verdadeiro.
        fonte = p if p in o else "~" + p if "~" + p in o else "\u00a7" + p if "\u00a7" + p in o else "\u2248" + p
        op = o[p] if p in o else (o["~" + p] if "~" + p in o else (o["\u00a7" + p] if "\u00a7" + p in o
                                                                 else o.get("\u2248" + p)))
        if op == "?":
            op = None
        cob_pp[sig][0] += 1
        if op and op != "liberado":
            cob_pp[sig][1] += 1
            cob_pp[sig][2] += fonte.startswith("\u00a7")
        if op and op != "liberado":
            reg["com_orientacao_partido"] += 1
            tot["com_orientacao_partido"] += 1
            reg["alinhados_partido"] += voto == op
            pp[1] += 1
            pp[2] += voto == op
            if voto != op:
                desal[sig] += 1
                if op == "obstrucao" and voto == "nao":
                    obst[sig] += 1
        og = o.get("governo") or o.get("gov")   # "GOV." nos anos 2000
        if og and og != "liberado":
            reg["com_orientacao_governo"] += 1
            tot["com_orientacao_governo"] += 1
            reg["alinhados_governo"] += voto == og
            pp[3] += 1
            pp[4] += voto == og
    for r in dep.values():
        r["partidos"] = dict(r["partidos"])
    nominais = len({v["idVotacao"] for v in vos if v["idVotacao"] in plen})
    return {"ano": a, "votacoes_plenario": len(plen), "votacoes_nominais": nominais, "votos_validos": tot["votos"],
            "cobertura_partido": round(tot["com_orientacao_partido"] / tot["votos"], 4) if tot["votos"] else None,
            "cobertura_governo": round(tot["com_orientacao_governo"] / tot["votos"], 4) if tot["votos"] else None,
            "desalinhados_por_partido": dict(sorted(desal.items())), "obstrucao_nao_por_partido": dict(sorted(obst.items())),
            "cobertura_por_partido": {k: v for k, v in sorted(cob_pp.items())},
            "blocos_cortados": {k: dict(sorted(v.items())) for k, v in sorted(ligados.items())},
            "blocos_oficiais_lidos": bool(blocos),
            "deputados": sorted(dep.values(), key=lambda r: r["nome"] or "")}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--anos", default="2003-2026")
    ap.add_argument("--saida", default=str(RAIZ / "dados" / "congresso" / "fidelidade"))
    ap.add_argument("--tmp", default=os.environ.get("TMPDIR", "/tmp"))
    ap.add_argument("--blocos", default=str(RAIZ / "dados" / "congresso" / "camara" / "blocos"),
                    help="cache dos blocos oficiais (ObterPartidosBlocoCD-<legislatura>.xml); baixa o que faltar")
    ap.add_argument("--sem-blocos", action="store_true", help="não usa a composição oficial dos blocos")
    a = ap.parse_args(argv)
    i, f = (int(x) for x in a.anos.split("-"))
    out = Path(a.saida)
    out.mkdir(parents=True, exist_ok=True)
    for y in range(i, f + 1):
        r = ano(y, Path(a.tmp), None if a.sem_blocos else carregar_blocos(y, Path(a.blocos)))
        (out / f"{y}.json").write_text(json.dumps(r, ensure_ascii=False), encoding="utf-8")
        print(y, {k: r.get(k) for k in ("votacoes_plenario", "votos_validos", "cobertura_partido",
                                         "cobertura_governo", "ausente")}, len(r.get("deputados", [])), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
