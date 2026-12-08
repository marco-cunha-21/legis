"""Monta senado-votos.json: as votações nominais do Plenário do Senado desde 2019, com o voto de cada senador.

Lê o que baixar_votacoes.py deixou no cache (carregar.py), aplica as regras de regras.py, tira a votação de
requerimento registrada duas vezes e marca as dos últimos JANELA_DIAS dias como em atualização.
"""
import collections, datetime, json, os, re, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from legis.causa_pessoal import CODIGO_VOTO_LICENCA, CODIGOS_VOTO_LICENCA, codigo_voto_publico  # noqa: E402
from rede import get_json, BASE
from carregar import load_all
from regras import CODIGOS, REGRAS

DA = "https://legis.senado.leg.br/dadosabertos"
VOTO = {"Sim", "Não", "Abstenção"}
SHORT = {"Sim": "S", "Não": "N", "Abstenção": "A"}  # not used in output; codes kept verbatim


def short(t, n=180):
    t = " ".join((t or "").split())
    if len(t) <= n:
        return t
    return t[:n].rsplit(" ", 1)[0] + "…"


# votações dos últimos JANELA_DIAS dias antes da geração: o Senado ainda pode completar o registro (regras.py)
JANELA_DIAS = int(os.environ.get("SENADO_JANELA_DIAS", "3"))
RQ_CITADO = re.compile(r"Requerimento\s+n[º°o.]*\s*([\d.]+)\s*,?\s*de\s*(\d{4})", re.I)


def _lista(v):
    return tuple(sorted((y["codigoParlamentar"], y["siglaVotoParlamentar"]) for y in v.get("votos") or []))


def duplicadas(V):
    """A mesma votação de requerimento publicada duas vezes (regras.py, "VOTAÇÃO REGISTRADA DUAS VEZES"): lista de
    {mantida, descartada, ...} com o motivo. Fica o registro do RQS; sai o da matéria a que ele se refere."""
    grupos = collections.defaultdict(list)
    for v in V:
        if v.get("votos"):
            grupos[(v.get("codigoSessao"), v["dataSessao"], v.get("resultadoVotacao"), v.get("votacaoSecreta"), _lista(v))].append(v)
    out, fora = [], set()
    for g in grupos.values():
        for r in (v for v in g if v.get("sigla") == "RQS"):
            for o in g:
                if o is r or o.get("sigla") == "RQS" or o["codigoSessaoVotacao"] in fora:
                    continue
                cit = {(int(n.replace(".", "")), int(a)) for n, a in RQ_CITADO.findall(o.get("descricaoVotacao") or "")}
                if (int(r["numero"]), int(r["ano"])) not in cit:
                    continue
                fora.add(o["codigoSessaoVotacao"])
                out.append({"mantida": r["codigoSessaoVotacao"], "descartada": o["codigoSessaoVotacao"], "data": r["dataSessao"],
                            "materia_mantida": r["identificacao"], "materia_descartada": o["identificacao"],
                            "sequencialVotacao": {"mantida": r.get("sequencialVotacao"), "descartada": o.get("sequencialVotacao")},
                            "motivo": (f"mesma sessão (codigoSessao {r.get('codigoSessao')}), mesmo resultado e a mesma lista nominal voto a voto "
                                       f"({len(r['votos'])} nomes); a descrição do registro {o['codigoSessaoVotacao']} ({o['identificacao']}) "
                                       f"cita o {r['identificacao']}, que é o registro {r['codigoSessaoVotacao']}")})
    return sorted(out, key=lambda x: x["descartada"])


def marcar_janela(votacoes, hoje, dias=JANELA_DIAS):
    """Marca 'em_atualizacao' nas votações dos últimos 'dias' dias antes de 'hoje' e devolve o bloco de meta."""
    desde = (hoje - datetime.timedelta(days=dias)).isoformat()
    ids = []
    for x in votacoes:
        if (x["data"] or "")[:10] >= desde:
            x["em_atualizacao"] = True
            ids.append(x["id"])
    return {"dias": dias, "desde": desde, "texto": "registro em atualização pelo Senado", "votacoes": ids,
            "regra": "Votação dos últimos dias antes da geração: o Senado ainda pode completar o registro (ex.: 'NCom' que vira 'P-NRV'). Os meses recentes são baixados de novo a cada execução."}


def main():
    V, st = load_all()
    V.sort(key=lambda v: (v["dataSessao"], v["codigoSessaoVotacao"]))
    dup = duplicadas(V)
    sai = {d["descartada"] for d in dup}
    tambem = collections.defaultdict(list)
    for d in dup:
        tambem[d["mantida"]].append({"id": d["descartada"], "materia": d["materia_descartada"]})
    V = [v for v in V if v["codigoSessaoVotacao"] not in sai]
    _, cur = get_json(f"{DA}/senador/lista/atual")
    cur = cur["ListaParlamentarEmExercicio"]["Parlamentares"]["Parlamentar"]
    period_end = max(x["url"].split("dataFim=")[1] for x in st.values())

    seen_codes = collections.Counter()
    votacoes = []
    for v in V:
        for y in v["votos"] or []:
            seen_codes[y["siglaVotoParlamentar"]] += 1
        m = {"sigla": v["sigla"], "numero": v["numero"], "ano": v["ano"], "codigo": v["codigoMateria"],
             "identificacao": v["identificacao"], "ementa": short(v["ementa"])}
        votacoes.append({
            "id": v["codigoSessaoVotacao"], "data": v["dataSessao"], "materia": m,
            "descricao": short(v["descricaoVotacao"], 300),
            "resultado": {"A": "Aprovada", "R": "Rejeitada"}.get(v["resultadoVotacao"], None),
            "totais": {"sim": v["totalVotosSim"], "nao": v["totalVotosNao"], "abstencao": v["totalVotosAbstencao"]},
            "totais_lista": ({"sim": sum(y["siglaVotoParlamentar"] == "Sim" for y in v["votos"]),
                              "nao": sum(y["siglaVotoParlamentar"] == "Não" for y in v["votos"]),
                              "abstencao": sum(y["siglaVotoParlamentar"] == "Abstenção" for y in v["votos"])}
                             if v["votacaoSecreta"] != "S" and v["votos"] else None),
            "secreta": v["votacaoSecreta"] == "S",
            "lista_nominal": bool(v["votos"]),
            "link": f"https://www25.senado.leg.br/web/atividade/materias/-/materia/{v['codigoMateria']}/votacoes#votacao_{v['codigoSessaoVotacao']}",
            **({"tambem_registrada_como": tambem[v["codigoSessaoVotacao"]]} if v["codigoSessaoVotacao"] in tambem else {}),
        })
    gerado = datetime.datetime.now(datetime.timezone.utc).astimezone()
    janela = marcar_janela(votacoes, gerado.date())
    unknown = set(seen_codes) - set(CODIGOS)
    assert not unknown, f"códigos sem regra: {unknown}"

    # party plurality per open vote, excluding self
    senadores = {}
    for p in cur:
        idp = p["IdentificacaoParlamentar"]
        senadores[int(idp["CodigoParlamentar"])] = {
            "nome": idp["NomeParlamentar"], "partido": idp.get("SiglaPartidoParlamentar"), "uf": idp.get("UfParlamentar"),
            "participacao": p["Mandato"].get("DescricaoParticipacao"),
            "votos": [], "secretas_participou": [], "_pv": [],
        }
    acc = {c: collections.Counter() for c in senadores}
    for v in V:
        if not v["votos"]:
            continue
        vid = v["codigoSessaoVotacao"]
        if v["votacaoSecreta"] == "S":
            for y in v["votos"]:
                c = y["codigoParlamentar"]
                if c in senadores:
                    acc[c]["sec_eleg"] += 1
                    if y["siglaVotoParlamentar"] == "Votou":
                        senadores[c]["secretas_participou"].append(vid)
                        acc[c]["sec_part"] += 1
            continue
        byparty = collections.defaultdict(collections.Counter)
        for y in v["votos"]:
            if y["siglaVotoParlamentar"] in VOTO:
                byparty[y["siglaPartidoParlamentar"]][y["siglaVotoParlamentar"]] += 1
        for y in v["votos"]:
            c = y["codigoParlamentar"]
            if c not in senadores:
                continue
            code = y["siglaVotoParlamentar"]
            s = senadores[c]
            s["votos"].append([vid, codigo_voto_publico(code)])   # licença sem o tipo (regras.py)
            s["_pv"].append((v["dataSessao"], y["siglaPartidoParlamentar"]))
            a = acc[c]
            a["eleg"] += 1
            a["code:" + codigo_voto_publico(code)] += 1
            g = CODIGOS[code][0]
            a["grp:" + g] += 1
            if code in VOTO:
                cnt = byparty[y["siglaPartidoParlamentar"]].copy()
                cnt[code] -= 1  # remove self
                cnt = +cnt
                if cnt:
                    top = cnt.most_common()
                    if len(top) > 1 and top[0][1] == top[1][1]:
                        a["conc_empate"] += 1
                    else:
                        a["conc_n"] += 1
                        a["conc_ok"] += (top[0][0] == code)
                else:
                    a["conc_sem_colega"] += 1

    def pct(x, y):
        return round(100 * x / y, 1) if y else None

    for c, s in senadores.items():
        runs = []  # consecutive runs of the same party label, in vote order
        for d, pt in sorted(s.pop("_pv")):
            if runs and runs[-1][0] == pt:
                runs[-1][2] = d; runs[-1][3] += 1
            else:
                runs.append([pt, d, d, 1])
        s["partido_na_votacao"] = runs
        a = acc[c]
        nv = a["grp:VOTO"]
        just = a["grp:AUSENCIA_JUSTIFICADA"] + a["code:Presidente (art. 51 RISF)"]
        s["resumo"] = {
            "n_votacoes_nominais": a["eleg"],
            "votos_registrados": nv,
            "presenca": pct(nv, a["eleg"]),
            "presenca_sem_justificadas": pct(nv, a["eleg"] - just),
            "pct_sim": pct(a["code:Sim"], nv), "pct_nao": pct(a["code:Não"], nv), "pct_abstencao": pct(a["code:Abstenção"], nv),
            "por_codigo": {k[5:]: n for k, n in sorted(a.items()) if k.startswith("code:")},
            "concordancia_partido": pct(a["conc_ok"], a["conc_n"]),
            "n_concordancia": a["conc_n"],
            "fora_concordancia": {"empate": a["conc_empate"], "sem_colega_votante": a["conc_sem_colega"]},
            "secretas_elegiveis": a["sec_eleg"], "secretas_participou": a["sec_part"],
            "participacao_secretas": pct(a["sec_part"], a["sec_eleg"]),
        }

    out = {
        "meta": {
            "titulo": "Votos nominais dos senadores em exercício — Plenário do Senado Federal",
            "gerado_em": gerado.isoformat(timespec="seconds"),
            "periodo": {"inicio": "2019-02-01", "fim": period_end, "legislaturas": [56, 57]},
            "fontes": [
                f"{DA}/senador/lista/atual",
                f"{DA}/votacao?dataInicio=AAAA-MM-01&dataFim=AAAA-MM-DD (uma consulta por mês, {len(st)} meses)",
                f"{DA}/plenario/lista/tiposComparecimento",
                f"{DA}/v3/api-docs (documentação OpenAPI, versão consultada: 4.1.3.113)",
            ],
            "regras": REGRAS,
            "codigos": {k: {"grupo": g, "significado": d,
                            "ocorrencias": (sum(seen_codes.get(x, 0) for x in CODIGOS_VOTO_LICENCA) if k == CODIGO_VOTO_LICENCA
                                            else seen_codes.get(k, 0))} for k, (g, d) in CODIGOS.items()},
            "tabela_oficial_comparecimento": {x["Sigla"]: x["Descricao"] for x in get_json(f"{DA}/plenario/lista/tiposComparecimento")[1]["ListaTiposComparecimento"]["TiposComparecimento"]["TipoComparecimento"]},
            "formato": "senadores[codigo].partido_na_votacao = [partido, primeira data, última data, n votações abertas] segundo o registro de cada voto; senadores[codigo].partido = partido atual. senadores[codigo].votos = lista de [id da votação, código]; só votações abertas. secretas_participou = ids de votações secretas em que a fonte registra 'Votou'.",
            "contagens": {
                "votacoes": len(votacoes), "abertas": sum(not x["secreta"] for x in votacoes),
                "secretas": sum(x["secreta"] for x in votacoes),
                "sem_lista_nominal": [x["id"] for x in votacoes if not x["lista_nominal"]],
                "senadores": len(senadores),
                "duplicadas_descartadas": len(dup),
                "em_atualizacao": len(janela["votacoes"]),
            },
            "duplicadas": dup,
            "janela_atualizacao": janela,
        },
        "votacoes": votacoes,
        "senadores": {str(c): s for c, s in senadores.items()},
    }
    p = os.path.join(BASE, "senado-votos.json")
    json.dump(out, open(p, "w"), ensure_ascii=False, separators=(",", ":"))
    print("wrote", p, os.path.getsize(p), out["meta"]["contagens"] | {"sem_lista_nominal": len(out["meta"]["contagens"]["sem_lista_nominal"])})


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.epilog = "Lê o cache de baixar_votacoes.py (BASE/bulk_status.json) e grava BASE/senado-votos.json."
    ap.parse_args()
    main()
