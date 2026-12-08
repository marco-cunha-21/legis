"""Monta vereadores.json a partir de resultados/*.json."""
import json, os, glob, collections, datetime as dt
import coletar

BASE = coletar.BASE
REGRA = ("Vereador(a) em exercício = registrado(a) como presente (SessaoPlenariaPresenca, API do SAPL) "
         "em pelo menos uma das K=5 sessões plenárias mais recentes da própria câmara com data entre "
         "01/02/2025 e a data da coleta. Câmara sem nenhuma sessão nesse intervalo na API = "
         "'sem sessão recente', ninguém listado. O campo 'ativo' e os mandatos do SAPL não são usados "
         "(não são confiáveis). Foto: só a URL 'fotografia' devolvida pelo próprio SAPL para aquele "
         "registro de parlamentar, sem construir nem casar por nome. Partido: o que o endpoint "
         "/api/parlamentares/legislatura/<id>/parlamentares/ devolve (filiação vigente segundo o SAPL), "
         "ou null.")


# sessao mais recente da camara ha mais de 90 dias da coleta: a lista diz quem estava
# em exercicio naquela epoca, nao necessariamente hoje. O corte e o fim da coleta (coletar.HOJE, que vai para
# meta.ate) menos 90 dias; era a data fixa "2026-08-12", que ficaria errada na coleta seguinte.
DIAS_ANTIGA = 90


def corte_antiga(ate):
    return (dt.date.fromisoformat(str(ate)[:10]) - dt.timedelta(days=DIAS_ANTIGA)).isoformat()


CORTE_ANTIGA = corte_antiga(coletar.HOJE)

# Registros que a regra de presenca pega mas que nao sao vereadores: participantes de
# sessao da Camara Mirim (criancas) e registro de teste. Achados pela checagem de cadeiras.
# So o id vai para o meta (nao publicar nome de crianca).
import re
EXCLUIR = [(re.compile(r"\bmirim\b", re.I), "camara_mirim"),
           (re.compile(r"^\W*teste\b", re.I), "registro_de_teste")]


def excluir(v):
    for rx, mot in EXCLUIR:
        if rx.search(v.get("n") or ""):
            return mot
    return None


def main():
    rs = []
    for p in sorted(glob.glob(os.path.join(BASE, "resultados", "*.json"))):
        rs.append(json.load(open(p)))
    mot = collections.Counter(r.get("motivo") for r in rs if r["status"] == "inacessivel")
    camaras, vers, excl = [], [], []
    for r in sorted(rs, key=lambda r: r["ibge"]):
        if r.get("vereadores"):
            keep = []
            for v in r["vereadores"]:
                mo = excluir(v)
                if mo:
                    excl.append({"c": v["c"], "id": v["id"], "motivo": mo})
                else:
                    keep.append(v)
            if len(keep) != len(r["vereadores"]):
                r["n_excluidos"] = len(r["vereadores"]) - len(keep)
                r["vereadores"] = keep
                r["n_vereadores"] = len(keep)
                if not keep:
                    r["status"] = "so_registros_excluidos"
        c = {"ibge": r["ibge"], "host": r["host"], "status": r["status"],
             "sessoes_usadas": [s["data"] for s in r.get("sessoes_usadas") or []],
             "n_vereadores": r.get("n_vereadores") or 0}
        if r["status"] == "inacessivel":
            c["motivo"] = r.get("motivo")
        if r.get("n_excluidos"):
            c["n_excluidos"] = r["n_excluidos"]
        if r.get("sessoes_usadas"):
            c["presentes_por_sessao"] = [s.get("presentes") for s in r["sessoes_usadas"]]
            if r["status"] == "ok" and r["sessoes_usadas"][0]["data"] < CORTE_ANTIGA:
                c["janela_antiga"] = True
        camaras.append(c)
        for v in r.get("vereadores") or []:
            vers.append({k: v[k] for k in ("c", "id", "n", "p", "f", "u", "ult", "fonte")})
    st = collections.Counter(r["status"] for r in rs)
    meta = {
        "regra": REGRA, "K": coletar.K, "desde": coletar.DESDE, "ate": coletar.HOJE,
        "gerado_em": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "contagens": {
            "camaras_tentadas": len(rs),
            "camaras_viva_tentadas": sum(1 for r in rs if r.get("viva")),
            "com_lista": st.get("ok", 0),
            "sem_sessao_recente": st.get("sem_sessao_recente", 0),
            "sem_presenca_registrada": st.get("sem_presenca_registrada", 0),
            "so_registros_excluidos": st.get("so_registros_excluidos", 0),
            "inacessiveis": st.get("inacessivel", 0),
            "inacessiveis_por_motivo": dict(mot.most_common()),
            "vereadores": len(vers),
            "com_foto": sum(1 for v in vers if v["f"]),
            "com_partido": sum(1 for v in vers if v["p"]),
            "com_lista_janela_antiga": sum(1 for x in camaras if x.get("janela_antiga")),
            "vereadores_em_janela_antiga": sum(x["n_vereadores"] for x in camaras if x.get("janela_antiga")),
            "registros_excluidos": len(excl),
            "com_lista_e_sessao_sem_presenca_na_janela": sum(1 for x in camaras if x["status"] == "ok" and 0 in (x.get("presentes_por_sessao") or [])),
        },
        "janela_antiga": ("camaras[].janela_antiga = true quando a sessão mais recente da câmara na API é anterior a "
                          f"{CORTE_ANTIGA} (mais de 90 dias antes da coleta): a lista mostra quem estava em exercício "
                          "naquela época; a câmara provavelmente deixou de alimentar o SAPL."),
        "excluidos": {"regra": "nome com 'Mirim' (sessão da Câmara Mirim, participantes crianças) ou começando por 'Teste'",
                      "registros": excl},
        "fonte": "API REST pública do SAPL (Interlegis) de cada câmara; robots.txt e Crawl-delay respeitados.",
    }
    out = {"meta": meta, "camaras": camaras, "vereadores": vers}
    with open(os.path.join(BASE, "vereadores.json"), "w") as f:
        json.dump(out, f, ensure_ascii=False, separators=(",", ":"))
    print(json.dumps(meta["contagens"], ensure_ascii=False, indent=1))


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.epilog = "Pasta de trabalho: VEREADORES_DIR (padrão dados/vereadores-api)."
    ap.parse_args()
    main()
