"""Dados derivados que as páginas do portal leem, gravados na pasta de dados do portal.
1. votos-municipais-indice.json ganha meta.temas (copiado do meta.temas dos arquivos por UF, que precisa ser igual em todos).
2. temas-contagens.json: contagens por tema do portal, para os cabeçalhos das páginas sem baixar as proposições (5,6 MB)
   nem os arquivos de votações por UF.
O mapeamento oficial vem de coleta/temas/temas.py (MAPA_OFICIAL), só lido.
Uso: python3 derivar_dados.py <pasta dados do portal>"""
import argparse, json, glob, os, sys, importlib.util, datetime, collections, pathlib

_ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
_ap.add_argument("dados", help="pasta dados do portal (votos/, proposicoes-2025-2026.json...)")


def main():
    global DADOS, ano_max
    DADOS = pathlib.Path(_ap.parse_args().dados)
    _TEMAS = pathlib.Path(__file__).resolve().parents[2] / "coleta" / "temas" / "temas.py"
    spec = importlib.util.spec_from_file_location("temas_ref", str(_TEMAS))
    temas_ref = importlib.util.module_from_spec(spec); spec.loader.exec_module(temas_ref)
    MAPA, NOMES = temas_ref.MAPA_OFICIAL, temas_ref.NOMES
    IDS = list(NOMES)
    ler = lambda p: json.load(open(DADOS / p, encoding="utf-8"))

    # 1. meta.temas no índice
    ufs = sorted(glob.glob(str(DADOS / "votos" / "votos-municipais-??.json")))
    metas = {}
    arqs = {}
    for f in ufs:
        d = json.load(open(f, encoding="utf-8")); arqs[os.path.basename(f)[-7:-5]] = d
        metas[json.dumps(d["meta"].get("temas"), sort_keys=True)] = d["meta"].get("temas")
    assert len(metas) == 1 and None not in metas.values(), f"meta.temas difere entre arquivos de UF ({len(metas)} versões)"
    meta_temas = next(iter(metas.values()))
    idx = ler("votos-municipais-indice.json")
    idx["meta"]["temas"] = meta_temas
    json.dump(idx, open(DADOS / "votos-municipais-indice.json", "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))

    # 2. contagens
    props = ler("proposicoes-2025-2026.json"); fed = ler("federal.json")
    nomes_tema = props["temas_nomes"]
    uf_dep = {str(d["id"]): d["uf"] for d in fed["deputados"]}
    # quem tem ficha e nenhum voto (sem_voto, ex.: ministro licenciado) não tem ultimo_ano e não entra na bancada por votos
    ano_max = max(d["ultimo_ano"] for d in fed["deputados"] if d.get("ultimo_ano"))
    bancada_n = collections.Counter(d["uf"] for d in fed["deputados"] if d.get("ultimo_ano") == ano_max)
    fed_tema = collections.Counter(); fed_tipo = collections.defaultdict(collections.Counter)
    banc = collections.defaultdict(collections.Counter); banc_total = collections.Counter()
    sem_macro = 0; sem_autor_dep = 0
    for r in props["proposicoes"]:
        macros = {MAPA[nomes_tema[i]] for i in (r[6] or []) if nomes_tema[i] in MAPA}
        if not macros: sem_macro += 1
        for m in macros: fed_tema[m] += 1; fed_tipo[m][r[1]] += 1
        aut = r[7] or []
        uf = uf_dep.get(str(aut[0])) if aut and isinstance(aut[0], int) else None   # primeiro na ordem de assinatura
        if uf is None: sem_autor_dep += 1; continue
        banc_total[uf] += 1
        for m in macros: banc[uf][m] += 1

    mun_uf = {}; por_camara = {}; mun_tema = collections.Counter(); mun_total = 0
    for uf, d in sorted(arqs.items()):
        t = collections.Counter(); n = 0; cam = collections.defaultdict(lambda: [0, collections.Counter()])
        for v in d["votacoes"]:
            n += 1; c = cam[str(v["c"])]; c[0] += 1
            for k in (v.get("tw") or {}): t[k] += 1; c[1][k] += 1
        mun_uf[uf] = {"camaras": sum(1 for x in d["camaras"] if x.get("status") == "ok"), "votacoes": n, "por_tema": dict(t)}
        for ibge, (nv, tt) in cam.items(): por_camara[ibge] = {"n": nv, "t": dict(tt)}
        mun_tema.update(t); mun_total += n

    out = {
        "meta": {
            "gerado_em": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%MZ"),
            "temas": NOMES,
            "mapa_oficial": MAPA,
            "temas_municipais": meta_temas,
            "regra_federal": "Proposições de 2025-2026 (proposicoes-2025-2026.json). Tema do portal = temas oficiais da Câmara agrupados por mapa_oficial; uma proposição pode ter mais de um tema.",
            "regra_bancada": "Proposição conta para a UF do deputado que é o primeiro autor na ordem de assinatura (federal.json, UF do mandato mais recente). Proposições cujo primeiro autor não é deputado (Executivo, Senado, comissões) não contam para nenhuma UF.",
            "regra_municipal": "Votações nominais com palavras do tema na ementa (campo tw dos arquivos votos-municipais-<UF>.json). Busca por palavras, não classificação.",
            "fontes": ["proposicoes-2025-2026.json", "federal.json", "votos/votos-municipais-<UF>.json"],
        },
        "federal": {"proposicoes": len(props["proposicoes"]), "sem_tema_do_portal": sem_macro, "por_tema": dict(fed_tema),
                    "por_tipo": {k: dict(v) for k, v in fed_tipo.items()}, "primeiro_autor_nao_deputado": sem_autor_dep},
        "bancada": {uf: {"deputados_com_voto_no_ano": bancada_n.get(uf, 0), "ano": ano_max, "proposicoes_primeiro_autor": banc_total[uf], "por_tema": dict(banc[uf])} for uf in sorted(set(bancada_n) | set(banc_total))},
        "municipal": {"votacoes": mun_total, "por_tema": dict(mun_tema), "por_uf": mun_uf, "por_camara": por_camara},
    }
    json.dump(out, open(DADOS / "temas-contagens.json", "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))
    print("índice com meta.temas:", meta_temas["aceitos"])
    print("temas-contagens.json:", round(os.path.getsize(DADOS / "temas-contagens.json") / 1024), "KB")
    print("federal:", dict(fed_tema), "sem tema:", sem_macro)
    print("bancada GO:", out["bancada"].get("GO"), "| primeiro autor não deputado:", sem_autor_dep)
    print("municipal:", mun_total, dict(mun_tema))


if __name__ == "__main__":
    main()
