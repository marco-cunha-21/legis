#!/usr/bin/env python3
"""Cadeiras municipais para o portal: dados/cadeiras-municipais.json (compacto).

Uso: portal_mandatos.py <mandatos-municipais.json> <saida> [--mesma-pessoa <vereadores-mandato.json>]
Só câmaras com status ok. Cada evento leva o link da página oficial do mandato.

Mandatos vigentes (vig) e quem tem presença registrada nas sessões recentes (pres) vêm da coleta de
coleta/cadastros/mandatos_sapl.py (mesma regra: vigente = início ≤ data da coleta ≤ fim, sem afastamento).

--mesma-pessoa: a câmara às vezes cadastra o mesmo vereador com dois códigos no SAPL,
e os dois mandatos contavam como dois (Cacoal-RO: 15 mandatos vigentes para 12 vereadores com presença; a página
atribuía a diferença a "cadastro atrasado"). O par vem do campo mesma_pessoa de vereadores-mandato.json, calculado por
portal/gerador/mandato_vereadores.py (mesmo nome, mesmo mandato de titular no cadastro da câmara, nenhuma votação em
comum e períodos de voto separados). Este script não cria regra nova: só conta uma vez os dois códigos que aquela regra
já diz serem a mesma pessoa. Para cada câmara juntada, a saída guarda:
  vig            mandatos vigentes contando cada pessoa uma vez
  vig_cadastros  mandatos vigentes como a câmara cadastrou (o número anterior)
  dois_cadastros [[código sem ficha, código com ficha], ...]
  confere        recalculado depois de juntar (vigentes = exatamente quem tem presença registrada)
Sem --mesma-pessoa, a saída é a de antes (nada é juntado).
"""
import argparse, json
from pathlib import Path


def vigentes(r, hoje):
    """Códigos com mandato vigente na data da coleta, pela regra de mandatos_sapl.py."""
    return {m["p"] for m in r.get("mandatos") or [] if (m.get("inicio") or "") <= hoje <= (m.get("fim") or "9999") and not m.get("afastamento")}


def juntar(r, hoje, mesma):
    """(vigentes contando cada pessoa uma vez, presença, pares juntados) ou None se a coleta não fecha.
    mesma: {"<ibge>-<código>": {"para": "<ibge>-<código>"}} (campo mesma_pessoa de vereadores-mandato.json)."""
    vig = vigentes(r, hoje)
    if len(vig) != r["vigentes_hoje"]:
        return None     # a regra daqui não reproduz a da coleta: não mexe no número
    ex = (vig - set(r.get("so_no_mandato") or [])) | set(r.get("so_na_presenca") or [])
    if len(ex) != r["em_exercicio_presenca"]:
        return None
    ib, pares, um = str(r["ibge"]), [], set()
    for p in vig:
        x = mesma.get(f"{ib}-{p}")
        para = x and str(x.get("para") or "")
        if para and para.split("-")[0] == ib and para.split("-", 1)[1].isdigit() and int(para.split("-", 1)[1]) in vig:
            pares.append([p, int(para.split("-", 1)[1])])
            um.add(int(para.split("-", 1)[1]))
        else:
            um.add(p)
    return um, ex, sorted(pares)


def main(argv=None):
    a = argparse.ArgumentParser()
    a.add_argument("entrada"); a.add_argument("saida")
    a.add_argument("--mesma-pessoa", help="vereadores-mandato.json (campo mesma_pessoa, de portal/gerador/mandato_vereadores.py)")
    o = a.parse_args(argv)
    M = json.load(open(o.entrada, encoding="utf-8"))
    mesma = json.load(open(o.mesma_pessoa, encoding="utf-8")).get("mesma_pessoa") or {} if o.mesma_pessoa else {}
    hoje = M["gerado_em"]
    cam, ev = {}, []
    n_juntadas = 0
    for r in M["camaras"]:
        if r["status"] != "ok":
            cam[r["ibge"]] = {"st": r["status"]}
            continue
        L = r["legislatura"]
        k = {"st": "ok", "leg": [L["inicio"], L["fim"]], "vig": r["vigentes_hoje"], "pres": r["em_exercicio_presenca"],
             "confere": r["confere"], "h": r["host"]}
        j = juntar(r, hoje, mesma) if mesma else None
        if j and j[2]:
            um, ex, pares = j
            k.update({"vig": len(um), "vig_cadastros": r["vigentes_hoje"], "dois_cadastros": pares, "confere": um == ex})
            n_juntadas += 1
        cam[r["ibge"]] = k
        for e in r["eventos"]:
            x = {"c": r["ibge"], "d": e["d"], "t": e["tipo"], "n": e["n"], "u": e["u"]}
            if e.get("causa"):
                x["causa"] = e["causa"]
            if e["tipo"] == "entrou":
                x["tit"] = bool(e.get("titular"))
            ev.append(x)
    ev.sort(key=lambda e: (e["d"] or "0000", e["c"]), reverse=True)
    cont = dict(M["contagens"])
    regra = M["regra"]
    if o.mesma_pessoa:
        cont["confere_contando_cadastros"] = M["contagens"].get("confere")
        cont["confere"] = sum(1 for k in cam.values() if k.get("st") == "ok" and k["confere"])
        cont["camaras_com_dois_cadastros_da_mesma_pessoa"] = n_juntadas
        regra += ("; o mesmo vereador com dois códigos no SAPL (mesma_pessoa de vereadores-mandato.json, regra de "
                  "portal/gerador/mandato_vereadores.py) conta uma vez em vig; vig_cadastros guarda o número da câmara")
    out = {"gerado_em": M["gerado_em"], "fonte": M["fonte"], "regra": regra, "contagens": cont, "camaras": cam, "eventos": ev}
    tmp = Path(str(o.saida) + ".tmp")
    tmp.write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    tmp.replace(o.saida)      # arquivo novo: não reescreve no lugar (a prévia usa ligações de arquivo)
    print(len(cam), "câmaras;", len(ev), "eventos;", n_juntadas, "câmaras com dois cadastros da mesma pessoa")


if __name__ == "__main__":
    main()
