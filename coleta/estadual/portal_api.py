#!/usr/bin/env python3
"""ALEPE (PE) e ALRN (RN) no portal: deputados em dados/estadual.json e votações nominais da ALRN em
dados/votos/votos-estaduais.json, no mesmo formato das assembleias do SAPL.

Uso: portal_api.py <pasta dados do portal> <pasta dos cadastros (al-pe.json, al-rn.json)> <acervo dados/assembleias>

- Deputados: vêm do cadastro diário (coleta/cadastros/atualizar.py: alepe(), alrn()), que já cruza a API de cada
  casa com a página pública dela. Aqui se confere de novo, antes de gravar: número igual às cadeiras, nome, partido,
  foto e página oficial em todos, foto e página no domínio da própria casa. Se algo falhar, nada é gravado.
  Só entram uf, nome, partido, foto, página e data da coleta: nenhum contato, CPF ou nascimento.
- Votos (RN): os registros de coleta/assembleias_api.py rn votos (dados/assembleias/RN/votos). Entram só as
  votações nominais de plenário desde 01/02/2025 (o recorte que a página anuncia); as sem voto por deputado são
  simbólicas e entram só na contagem. Cada nominal passa de novo pela conferência de assembleias_api.py
  (conferir_votacao) e só vai ao portal sem veto (veto_portal): quem votou estava presente na sessão, nenhum
  deputado repetido, nenhum voto fora do enum do portal, e nenhuma votação marcada secreta com voto aberto por
  deputado (essas ficam fora e contadas à parte). Placar diferente não veta: vai marcado, como nas do SAPL.
  Votação secreta não é nominal (o placar publicado não tem voto individual que o sustente, por definição): sai de `votacoes` e vai para `secretas`, com a participação de cada deputado ("Votou"), e
  a casa diz quantas são (n_secretas_so_participacao). Assim não entra na contagem por pessoa nem aparece como nominal. Nome e partido saem do cadastro atual da casa, pelo id do parlamentar,
  como nas do SAPL. A votação secreta não tem Sim/Não por deputado: o voto de cada um é "Votou" e o placar
  conferido é o total. A ALEPE não publica voto por deputado: entra como casa sem votação publicada.
- A presença em plenário da ALRN não tem lugar no formato do portal: fica no acervo (próximo passo).

Idempotente: roda de novo sobre a própria saída e troca só PE, RN e PB (PB por mandato oficial, ver CASAS["PB"]).
"""
from __future__ import annotations

import argparse
import datetime as dt
import importlib.util
import json
import sys
from collections import Counter
from pathlib import Path

DESDE = "2025-02-01"
_SPEC = importlib.util.spec_from_file_location("assembleias_api", Path(__file__).resolve().parents[1] / "assembleias_api.py")
AA = importlib.util.module_from_spec(_SPEC)
sys.modules.setdefault("assembleias_api", AA)
_SPEC.loader.exec_module(AA)
CASAS = {
    "PE": {"arquivo": "al-pe.json", "cadeiras": 49, "dominio": "www.alepe.pe.gov.br",
           "lista": "https://www.alepe.pe.gov.br/parlamentares/", "dados_abertos": "https://dadosabertos.alepe.pe.gov.br/",
           "obs": "Lista do cadastro diário do Legis: a API de dados abertos (/api/v1/parlamentares/, nome e partido) cruzada "
                  "com os cartões da página /parlamentares/ (perfil e foto); a coleta só é gravada se nome e partido baterem nos "
                  "{n}. {n} = cadeiras. A ALEPE não publica titular ou suplente de forma estruturada. Sem SAPL. Votação por "
                  "deputado: não publicada nos dados abertos nem no site (levantamento de 11/11/2026)."},
    "RN": {"arquivo": "al-rn.json", "cadeiras": 24, "dominio": "www.al.rn.leg.br",
           "lista": "https://www.al.rn.leg.br/deputados",
           "dados_abertos": "https://api-transparencialegislativa.al.rn.leg.br/elegis-api-transp-legislativa/",
           "obs": "Lista do cadastro diário do Legis: a API do portal da transparência legislativa (id e filiação partidária "
                  "vigente) cruzada com os cartões da página /deputados (nome, perfil e foto), um cartão por deputado. {n} = "
                  "cadeiras. A ALRN não publica titular ou suplente de forma estruturada. Sem SAPL. Votações nominais e "
                  "presença em plenário pela mesma API (transparencialegislativa.al.rn.leg.br)."},
}
# PB (12/11/2026): a lista do portal vinha do `ativo` do SAPL (36 pessoas), que errava nos dois sentidos. Agora vem de
# dados/cadastros/al-pb.json lido por mandato oficial vigente (coleta/cadastros/atualizar.py, sapl_assembleia por_mandato):
# os 36 titulares com mandato vigente fecham com as 36 cadeiras, e os suplentes com mandato vigente vêm junto, marcados.
CASAS["PB"] = {"arquivo": "al-pb.json", "cadeiras": 36, "dominio": "sapl3.al.pb.leg.br", "por_mandato": True,
               "lista": "https://sapl3.al.pb.leg.br/api/parlamentares/legislatura/20/parlamentares/",
               "dados_abertos": "https://sapl3.al.pb.leg.br/api/",
               "obs": "Lista do cadastro diário do Legis, lida pelo mandato oficial vigente no SAPL da Assembleia "
                      "(/api/parlamentares/mandato/), ligado ao parlamentar pelo id, e não pelo campo `ativo`, que a casa "
                      "preenche à mão e que deixava de fora deputados em exercício. Os 36 mandatos de titular vigentes "
                      "fecham com as 36 cadeiras; {n} = titulares e suplentes com mandato vigente, os suplentes marcados "
                      "no cadastro."}
RN_HOST = "transparencialegislativa.al.rn.leg.br"
TIPO_SESSAO = {"Sessão Plenária Ordinária": "Ordinária", "Sessão Plenária Extraordinária": "Extraordinária",
               "Sessão Extraordinária - Vetos": "Extraordinária (vetos)"}


class Recusado(Exception):
    pass


def conferir_cadastro(uf: str, cad: dict) -> list[dict]:
    """Membros do cadastro, conferidos. Levanta Recusado com o motivo."""
    c = CASAS[uf]
    ms = cad.get("membros") or []
    if c.get("por_mandato"):
        # lista por mandato oficial: o arquivo antigo (por `ativo`) não vale, e quem fecha com as cadeiras são os titulares
        if cad.get("criterio") != "mandato_oficial_vigente":
            raise Recusado(f"{uf}: cadastro não foi lido por mandato oficial (sem criterio)")
        tit = sum(1 for m in ms if m.get("participacao") == "Titular")
        if tit != c["cadeiras"] or cad.get("n") != len(ms) or any(m.get("participacao") not in ("Titular", "Suplente") for m in ms):
            raise Recusado(f"{uf}: {tit} titulares para {c['cadeiras']} cadeiras")
    elif len(ms) != c["cadeiras"] or cad.get("n") != len(ms):
        raise Recusado(f"{uf}: {len(ms)} deputados para {c['cadeiras']} cadeiras")
    for m in ms:
        if m.get("uf") != uf:
            raise Recusado(f"{uf}: {m.get('nome')} com uf {m.get('uf')}")
        for k in ("nome", "partido", "foto", "u"):
            if not m.get(k):
                raise Recusado(f"{uf}: {m.get('nome')} sem {k}")
        for k in ("foto", "u"):
            if not m[k].startswith(f"https://{c['dominio']}/"):
                raise Recusado(f"{uf}: {k} de {m['nome']} fora de https://{c['dominio']}/")
        if m.get("partido_pagina"):
            raise Recusado(f"{uf}: partido de {m['nome']} diverge entre API e página ({m['partido']} x {m['partido_pagina']})")
    nomes = Counter(m["nome"] for m in ms)
    rep = [n for n, k in nomes.items() if k > 1]
    if rep:
        raise Recusado(f"{uf}: nome repetido {rep}")
    return ms


def aplicar_estadual(est: dict, cads: dict[str, dict]) -> dict:
    novos = {uf: conferir_cadastro(uf, cad) for uf, cad in cads.items()}
    ordem = [c["uf"] for c in est["casas"]]
    deps = [d for d in est["deputados"] if d["uf"] not in novos]
    for uf, ms in novos.items():
        em = (cads[uf].get("coletado_em") or "")[:10]
        deps += [{"uf": uf, "n": m["nome"], "p": m["partido"], "f": m["foto"], "u": m["u"], "em": em} for m in ms]
    deps.sort(key=lambda d: (ordem.index(d["uf"]) if d["uf"] in ordem else 99, d["n"]))
    for c in est["casas"]:
        if c["uf"] in novos:
            k = CASAS[c["uf"]]
            c.update({"lista_deputados_fonte": k["lista"], "dados_abertos": k["dados_abertos"], "coletados": len(novos[c["uf"]]),
                      "status": "coletado", "observacao": k["obs"].format(n=len(novos[c["uf"]])),
                      "lista_coletada_em": (cads[c["uf"]].get("coletado_em") or "")[:10]})
    return {**est, "deputados": deps}


# --- votos (RN) --------------------------------------------------------------------------------------------------


def materia(g: dict) -> dict:
    e = g.get("emenda")
    if not e:
        # A ALRN publica a mensagem do governo sem sigla; vale o tipo por extenso ("MENSAGEM"), como ela escreve
        return {"sigla": g["sigla"] or g.get("tipo") or None, "numero": g["numero"], "ano": g["ano"], "ementa": g["ementa"], "u": g["link_materia"]}
    de = ", ".join(x for x in (e.get("tipo") and f"emenda {e['tipo'].lower()}", e.get("autoria") and f"de autoria de {e['autoria']}") if x)
    ementa = f"Emenda {e.get('numero')}/{e.get('ano')}{f' ({de})' if de else ''} ao {g['sigla'] or g.get('tipo') or 'processo'} {g['numero']}/{g['ano']}: {e.get('ementa') or g['ementa'] or ''}".strip()
    return {"sigla": "EMENDA", "numero": e.get("numero"), "ano": e.get("ano"), "ementa": ementa, "u": g["link_materia"]}


def votacao_portal(g: dict, nomes: dict[str, tuple[str, str | None]]) -> dict:
    votos = []
    for v in g["votos"]:
        n, p = nomes.get(v["id"], (v["nome"], None))
        votos.append([n, p, v["voto"]])
    r = g["resumo"]
    t = {"sim": r.get("sim"), "nao": r.get("nao"), "abstencoes": r.get("abstencao")}
    ct = Counter(x for *_, x in votos)
    secreta = g["tipo_votacao"] == "S"
    bate = len(votos) == sum(x or 0 for x in t.values()) if secreta else \
        (ct.get("Sim", 0), ct.get("Não", 0), ct.get("Abstenção", 0)) == (t["sim"], t["nao"], t["abstencoes"])
    return {"id": g["resultado_votacao_id"], "data": g["data"], "tipo_sessao": TIPO_SESSAO.get(g["tipo_sessao"], g["tipo_sessao"]),
            "materia": materia(g), "resultado": g["resultado"] + (" (votação secreta)" if secreta else ""),
            "totais": t, "u": g["link"], "fonte": g["fonte"], "votos": votos, "bate": bate}


def votos_rn(acervo: Path, cad_rn: dict) -> tuple[list[dict], dict]:
    base = acervo / "RN"
    regs = [json.loads(p.read_text(encoding="utf-8")) for p in sorted((base / "votos").glob("*/[0-9]*.json"))]
    regs = [g for g in regs if (g.get("data") or "") >= DESDE]
    if not regs:
        raise Recusado("RN: nenhuma votação em disco desde " + DESDE + " (rodar assembleias_api.py rn votos)")
    nomes = {str(m["id"]): (m["nome"], m["partido"]) for m in cad_rn["membros"]}
    pres = AA._presenca_disco(base)
    nom, vet = [], Counter()
    for g in regs:
        if not g["nominal"]:
            continue
        m = AA.veto_portal(AA.conferir_votacao(g, pres.get(g["reuniao"])))
        if m:
            vet.update(m)
            vet["_total"] += 1
        else:
            nom.append(g)
    n_simb = sum(1 for g in regs if not g["nominal"])
    ordem = lambda v: (v["data"] or "", v["id"])   # noqa: E731
    out = sorted((votacao_portal(g, nomes) for g in nom if g["tipo_votacao"] != "S"), key=ordem, reverse=True)
    secretas = sorted((votacao_portal(g, nomes) for g in nom if g["tipo_votacao"] == "S"), key=ordem, reverse=True)
    casa = {"host": RN_HOST, "n_nominais": len(out), "n_simbolicas": n_simb, "cap_atingido": False,
            "n_secretas_so_participacao": len(secretas), "secretas": secretas,
            "n_nominais_fora": vet.pop("_total", 0), "motivos_fora": dict(vet),
            "status": "ok", "cadastro_em": (cad_rn.get("coletado_em") or "")[:10], "sistema": "API do portal da transparência legislativa da ALRN",
            "fora_do_cadastro": sorted({v["id"] for g in nom for v in g["votos"] if v["id"] not in nomes})}
    return out, casa


def aplicar_votos(ve: dict, votacoes_rn: list[dict], casa_rn: dict, cad_pe: dict | None) -> dict:
    ve = json.loads(json.dumps(ve))
    casa_rn = dict(casa_rn)
    ve.setdefault("secretas", {})["RN"] = casa_rn.pop("secretas", [])
    ve["casas"]["RN"] = casa_rn
    ve["votacoes"]["RN"] = votacoes_rn
    if cad_pe is not None:
        ve["casas"]["PE"] = {"host": "dadosabertos.alepe.pe.gov.br", "n_nominais": 0, "n_simbolicas": None, "cap_atingido": False,
                             "status": "sem_votacao_publicada", "cadastro_em": (cad_pe.get("coletado_em") or "")[:10]}
    ve["fonte"] = "API REST do SAPL de cada assembleia; ALRN: API do portal da transparência legislativa"
    ve["regra"] = ("votações nominais de plenário; até 150 por Casa nas do SAPL; na ALRN, todas as nominais desde "
                   f"{DESDE} (as secretas ficam em `secretas`, só com a participação: não são nominais); partido = "
                   "cadastro atual da Casa")
    return ve


def main(dados: str, cadastros: str, acervo: str) -> int:
    D, C = Path(dados), Path(cadastros)
    cads = {uf: json.loads((C / k["arquivo"]).read_text(encoding="utf-8")) for uf, k in CASAS.items() if (C / k["arquivo"]).exists()}
    if "RN" not in cads:
        raise Recusado("RN: cadastro al-rn.json ausente")
    if "PB" in cads:     # PB é acréscimo: cadastro ainda no critério antigo não derruba PE e RN, só deixa a lista anterior
        try:
            conferir_cadastro("PB", cads["PB"])
        except Recusado as e:
            print(f"PB mantida como estava: {e}", file=sys.stderr)
            del cads["PB"]
    est = json.loads((D / "estadual.json").read_text(encoding="utf-8"))
    est2 = aplicar_estadual(est, cads)
    ve_p = D / "votos" / "votos-estaduais.json"
    ve = json.loads(ve_p.read_text(encoding="utf-8"))
    vr, casa = votos_rn(Path(acervo), cads["RN"])
    ve2 = aplicar_votos(ve, vr, casa, cads.get("PE"))
    (D / "estadual.json").write_text(json.dumps(est2, ensure_ascii=False, indent=1), encoding="utf-8")
    ve_p.write_text(json.dumps(ve2, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(json.dumps({"deputados": {uf: len(m["membros"]) for uf, m in cads.items()},
                      "RN": {k: casa[k] for k in ("n_nominais", "n_simbolicas", "n_nominais_fora", "motivos_fora")},
                      "placar_nao_bate": sum(not v["bate"] for v in vr), "fora_do_cadastro": casa["fora_do_cadastro"],
                      "data": dt.date.today().isoformat()}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    try:
        ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
        ap.add_argument("dados", help="pasta dados do portal")
        ap.add_argument("cadastros", help="pasta dos cadastros (al-pe.json, al-rn.json)")
        ap.add_argument("acervo", help="acervo dados/assembleias")
        a = ap.parse_args()
        raise SystemExit(main(a.dados, a.cadastros, a.acervo))
    except Recusado as e:
        print(f"RECUSADO: {e}", file=sys.stderr)
        raise SystemExit(2)
