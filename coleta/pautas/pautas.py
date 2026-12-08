#!/usr/bin/env python3
"""Pautas: o que os dados do Legis têm de notícia, com rascunho de frases-modelo.

Uso: pautas.py <pasta dados do portal> <saida pautas.json>

Regras (escritas antes de olhar a lista final):
  municipal, votação nominal de plenário (arquivos votos-municipais-<UF>.json):
    - dividida: Sim+Não >= 5 e o lado menor tem >= 25% de Sim+Não;
    - isolado: Sim+Não >= 5 e exatamente um vereador votou do lado oposto
      a todos os outros;
    - rejeitada: o resultado publicado contém "rejeit" e a matéria não é veto
      (o sentido de "rejeitado" em votação de veto varia por câmara; não
      interpretamos). Veto = sigla de veto (a mesma regra do portal, ehVeto),
      ementa que fala em veto ou resultado que fala em veto (12/11/2026: 91
      vetos com sigla VT, V, MVT, MSV, OFEXE... saíam como "rejeita");
    - dividida e isolado sobre veto levam o aviso de que o sentido do Sim e do
      Não varia por câmara.
  federal, fidelidade (federal.json): deputado com >= 50 votos com orientação
    do partido no ano mais recente e alinhamento < 70%.
Cada fato do rascunho é uma frase-modelo preenchida com o dado e leva o link
do registro oficial. Nada é escrito por modelo de linguagem. Valores de voto e
resultado vão como a fonte publica. Nenhuma pauta é publicada como notícia:
o portal mostra como rascunho até decisão humana.
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import re
import sys
from collections import defaultdict

# Mesma regra de ehVeto() do portal (a página do portal), mais "veto" em qualquer ponto da ementa ou do
# resultado: em votação de veto, "rejeitado" pode ser derrubar ou manter, conforme a câmara.
RX_VETO_SIGLA = re.compile(r"^(?:M?A?VETO?|VT\b|VT-|VTO|VTP|VETP|RVT|REVET)", re.I)
RX_VETO_TXT = re.compile(r"\bvet(?:o|os|a|ad[oa]s?|ar)\b", re.I)   # "Veta integralmente o Projeto..." (MVT)


def e_veto(materia, resultado=""):
    m = materia or {}
    return bool(RX_VETO_SIGLA.match(str(m.get("sigla") or "").strip()) or RX_VETO_TXT.search(str(m.get("ementa") or ""))
                or RX_VETO_TXT.search(str(resultado or "")))


def fmt_mat(m):
    if not m or not m.get("sigla"):
        return "matéria sem identificação na API"
    return f"{m['sigla']} {m.get('numero')}/{m.get('ano')}"


def placar(t):
    s = f"{t.get('sim', 0)} votos sim e {t.get('nao', 0)} não"
    if t.get("abstencoes"):
        s += f", com {t['abstencoes']} {'abstenção' if t['abstencoes'] == 1 else 'abstenções'}"
    return s


def main(dados, saida):
    mun = {m["ibge"]: m for m in json.load(open(os.path.join(dados, "municipal.json")))["municipios"]}
    nomes = {(v["c"], int(v["id"])): (v["n"], v.get("p")) for v in json.load(open(os.path.join(dados, "vereadores.json")))["vereadores"]}
    out = []
    for f in sorted(glob.glob(os.path.join(dados, "votos", "votos-municipais-[A-Z][A-Z].json"))):
        d = json.load(open(f, encoding="utf-8"))
        for x in d.get("parlamentares_fora_da_lista") or []:
            nomes.setdefault((str(x["c"]), int(x["id"])), (x.get("n") or x.get("nome"), x.get("p")))
        for v in d["votacoes"]:
            c = str(v["c"]); cid = mun.get(c, {})
            cidade, uf = cid.get("m", c), cid.get("uf", "")
            sim = [p for p, x in v["votos"] if x == "Sim"]
            nao = [p for p, x in v["votos"] if x == "Não"]
            n = len(sim) + len(nao)
            m = v.get("materia") or {}
            mat = fmt_mat(m)
            base_fatos = [
                {"t": f"Em {v['data'][8:10]}/{v['data'][5:7]}/{v['data'][:4]}, a Câmara Municipal de {cidade} votou {mat}"
                      + (f": {m['ementa']}" if m.get("ementa") else "."), "u": m.get("u") or v["u"]},
                {"t": f"Resultado publicado: {v['resultado']}. Placar publicado: {placar(v['totais'])}.", "u": v["u"]},
            ]
            def quem(ids):
                return ", ".join(sorted(f"{nomes.get((c, int(i)), ('vereador id ' + str(i), None))[0]}"
                                        + (f" ({nomes[(c, int(i))][1]})" if nomes.get((c, int(i)), (0, None))[1] else "")
                                        for i in ids))
            tipos = []
            if n >= 5 and min(len(sim), len(nao)) / n >= 0.25:
                tipos.append(("dividida", 1 - abs(len(sim) - len(nao)) / n,
                              f"Câmara de {cidade} dividida: {len(sim)} a {len(nao)} em {mat}"))
            if n >= 5 and min(len(sim), len(nao)) == 1:
                lado, so = ("Não", nao) if len(nao) == 1 else ("Sim", sim)
                nm = quem(so)
                tipos.append(("isolado", 0.5, f"{nm} foi o único voto {lado} na Câmara de {cidade} em {mat}"))
            veto = e_veto(m, v.get("resultado"))
            if "rejeit" in (v.get("resultado") or "").lower() and not veto:
                tipos.append(("rejeitada", 0.7, f"Câmara de {cidade} rejeita {mat}"))
            for tipo, peso, titulo in tipos:
                fatos = list(base_fatos)
                if sim:
                    fatos.append({"t": f"Votaram Sim: {quem(sim)}.", "u": v["u"]})
                if nao:
                    fatos.append({"t": f"Votaram Não: {quem(nao)}.", "u": v["u"]})
                outros = defaultdict(list)
                for p, x in v["votos"]:
                    if x not in ("Sim", "Não"):
                        outros[x].append(p)
                for x, ids in sorted(outros.items()):
                    fatos.append({"t": f"{x} (como a câmara publica): {quem(ids)}.", "u": v["u"]})
                if veto:
                    fatos.append({"t": "Votação sobre veto: o sentido do Sim e do Não varia por câmara (Sim pode ser manter ou derrubar o veto); conferir na fonte antes de usar.", "u": v["u"]})
                fatos.append({"t": "Partido entre parênteses: o da lista atual de vereadores da câmara, que pode não ser o da data da votação.",
                              "u": f"https://{v['u'].split('/')[2]}/parlamentar/"})
                diverge = (len(sim) != v["totais"].get("sim") or len(nao) != v["totais"].get("nao"))
                if diverge:
                    fatos.append({"t": "Atenção: o placar publicado difere da contagem dos votos individuais; conferir na fonte antes de usar.", "u": v["u"]})
                out.append({"id": f"m-{c}-{v['id']}-{tipo}", "tipo": tipo, "nivel": "municipal", "uf": uf, "ibge": c,
                            "lugar": cidade, "data": v["data"], "titulo": titulo, "peso": round(peso, 3),
                            "tw": v.get("tw"), "fatos": fatos, "conferir": diverge,
                            "ref": {"c": c, "votacao": v["id"]}})
    fed = json.load(open(os.path.join(dados, "federal.json"), encoding="utf-8"))
    ult = max(fed["fidelidade_anos"])
    def br(d):
        return f"{d[8:10]}/{d[5:7]}/{d[:4]}" if d else "?"
    for dep in fed["deputados"]:
        a = dep["anos"].get(ult)
        if not a:
            continue
        # Uma pauta por partido no ano: quem trocou de partido tem em pp uma linha
        # por partido, com o próprio denominador; a regra (>= 50 com orientação e < 70%) vale para cada linha
        linhas = dep.get("pp", {}).get(ult) or [[a[0], a[1], a[2], a[3], a[4], a[5], None, None]]
        for partido, votos, com, alin, _cg, _ag, de, ate in linhas:
            if not (com >= 50 and alin / com < 0.70):
                continue
            pct = round(100 * alin / com)
            troca = len(linhas) > 1
            quando = f"de {br(de)} a {br(ate)}, quando votou pelo {partido}" if troca else f"em {ult}"
            out.append({"id": f"f-fid-{dep['id']}-{ult}" + (f"-{partido}" if troca else ""), "tipo": "fidelidade", "nivel": "federal", "uf": dep["uf"],
                        "lugar": "Câmara dos Deputados", "data": min(f"{ult}-12-31", __import__("datetime").date.today().isoformat()), "peso": round(1 - alin / com, 3),
                        "titulo": f"{dep['n']} ({partido}-{dep['uf']}) seguiu o partido em {pct}% das votações de {ult}" + (f" em que votou pelo {partido}" if troca else ""),
                        "fatos": [{"t": f"{quando[0].upper() + quando[1:]}, {dep['n']} deu {votos} votos em votações nominais de plenário; em {com} delas havia orientação válida para o {partido} (da bancada do partido ou de bloco ou federação que o inclui), e o voto coincidiu com ela em {alin} ({pct}%)."
                                        + (f" No mesmo ano votou também por {', '.join(l[0] for l in linhas if l[0] != partido)}; essas votações contam à parte, cada partido com o próprio total." if troca else ""),
                                   "u": f"https://www.camara.leg.br/deputados/{dep['id']}"},
                                  {"t": "Regra do indicador: " + fed["regras_fidelidade"] + ".",
                                   "u": "https://dadosabertos.camara.leg.br/arquivos/votacoesOrientacoes"}],
                        "conferir": False, "ref": {"deputado": dep["id"], "ano": ult, **({"partido": partido} if troca else {})}})
    out.sort(key=lambda p: (p["data"], p["peso"]), reverse=True)
    cont = defaultdict(int)
    for p in out:
        cont[p["tipo"]] += 1
    regras = __doc__.split("Regras")[1].strip()
    json.dump({"regras": regras, "contagem": cont, "pautas": out},
              open(saida, "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))
    # para o portal: um arquivo por UF (carregado sob demanda) e um de destaques
    pasta = os.path.join(os.path.dirname(saida), "pautas")
    os.makedirs(pasta, exist_ok=True)
    por_uf = defaultdict(list)
    for p in out:
        por_uf[p["uf"] or "BR"].append(p)
    for uf, ps in por_uf.items():
        json.dump({"pautas": ps}, open(os.path.join(pasta, f"pautas-{uf}.json"), "w", encoding="utf-8"),
                  ensure_ascii=False, separators=(",", ":"))
    recentes = sorted(out, key=lambda p: (p["data"][:7], p["peso"]), reverse=True)
    vistos, destaques = set(), []
    for p in recentes:                       # no máximo uma por câmara nos destaques
        k = p.get("ibge") or p["id"]
        if k in vistos or p["conferir"]:
            continue
        vistos.add(k)
        destaques.append(p)
        if len(destaques) == 60:
            break
    json.dump({"regras": regras, "contagem": cont, "por_uf": {u: len(v) for u, v in por_uf.items()}, "destaques": destaques},
              open(os.path.join(pasta, "destaques.json"), "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))
    print(len(out), dict(cont))


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("dados", help="pasta dados do portal")
    ap.add_argument("saida", help="arquivo pautas.json")
    a = ap.parse_args()
    main(a.dados, a.saida)
