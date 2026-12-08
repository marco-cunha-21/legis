#!/usr/bin/env python3
"""Empacota os Dados Abertos do Legis: CSV + JSON, dicionário de campos, manifesto com sha256.

Uso: empacotar.py <pasta dados do portal> <pasta dados/cadastros> <saida> --versao 0.1.0

Nada é publicado aqui: a pasta de saída fica pronta para ser enviada ao repositório de dados.
Só entram dados que já estão no portal (sem contato pessoal; votos secretos não existem nos arquivos).
"""
import argparse, csv, datetime as dt, glob, hashlib, json, os, sys, zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from legis.causa_pessoal import causa_publica  # noqa: E402

DIC = {
    "votacoes-municipais.csv": ("Uma linha por votação nominal de plenário de câmara municipal, desde 01/02/2025 (até 150 por câmara).",
        {"ibge": "código IBGE do município", "municipio": "nome do município", "uf": "estado", "votacao_id": "id da votação no SAPL da câmara (único só dentro da câmara)",
         "data": "data da sessão (AAAA-MM-DD)", "sessao_id": "id da sessão no SAPL", "tipo_sessao": "tipo de sessão como a câmara registra",
         "materia_sigla": "sigla do tipo de matéria", "materia_numero": "número", "materia_ano": "ano", "ementa": "ementa (contatos mascarados)",
         "resultado": "resultado como a câmara publica", "placar_sim": "total de Sim publicado", "placar_nao": "total de Não publicado",
         "placar_abstencoes": "total de abstenções publicado", "placar_bate": "1 se os votos individuais somam o placar publicado",
         "temas_palavras": "temas do portal cujas palavras aparecem na ementa (busca por palavra, não classificação)",
         "url_sessao": "resumo da sessão no SAPL", "url_materia": "matéria no SAPL"}),
    "votos-municipais.csv": ("Uma linha por voto de vereador em votação nominal municipal.",
        {"ibge": "código IBGE", "votacao_id": "id da votação (junte com votacoes-municipais.csv por ibge+votacao_id)",
         "parlamentar_id": "id do vereador no SAPL da câmara", "nome": "nome parlamentar", "voto": "voto como a câmara publica (Sim, Não, Abstenção, Não Votou...)"}),
    "vereadores.csv": ("Vereadores em exercício nas câmaras com SAPL aberto (regra: presença em ao menos uma das 5 sessões mais recentes).",
        {"ibge": "código IBGE", "parlamentar_id": "id no SAPL", "nome": "nome parlamentar", "partido": "partido como a câmara publica",
         "url": "página do vereador no SAPL", "foto": "foto oficial publicada pela câmara (quando há)"}),
    "cadeiras-federais.csv": ("Quem ocupa cada cadeira da Câmara e do Senado na data de coleta, e quem é suplente.",
        {"casa": "camara ou senado", "id": "id oficial na Casa", "nome": "nome parlamentar", "partido": "sigla", "uf": "estado",
         "condicao": "Titular, 1º/2º Suplente, Efetivado, Suplente", "no_lugar_de": "titular substituído (Senado)",
         "motivo_saida_titular": "causa publicada pelo Senado (renúncia, falecimento, cargo no Executivo...); licença de saúde, de família ou particular sai só como Licença, e outro afastamento por saúde ou família como Afastamento (docs/privacidade.md)", "data_saida_titular": "data",
         "coletado_em": "data da coleta"}),
    "fidelidade-camara.csv": ("Fidelidade à orientação do partido e do governo por deputado e ano, votações nominais de plenário 2003–2026 (regra em docs/verificacoes.md).",
        {"deputado_id": "id na Câmara", "nome": "nome", "uf": "estado", "ano": "ano", "partido": "partido em que mais votou no ano",
         "votos": "votos válidos no ano", "com_orientacao_partido": "votos com orientação válida para o partido", "alinhados_partido": "votos iguais à orientação",
         "com_orientacao_governo": "votos com orientação do governo", "alinhados_governo": "votos iguais à orientação do governo"}),
    "mudancas-federais.csv": ("Mudanças na lei federal registradas na tramitação da Câmara (escala de etapas em docs/portal.md).",
        {"proposicao_id": "id na Câmara", "sigla": "tipo", "numero": "número", "ano": "ano", "data": "data do evento", "etapa": "etapa na escala única",
         "orgao": "órgão do evento", "evento_oficial": "descrição oficial do evento", "url_evento": "documento do evento", "ementa": "ementa", "temas": "temas oficiais da Câmara agrupados no portal"}),
}


def sha(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("dados"); ap.add_argument("cadastros"); ap.add_argument("saida"); ap.add_argument("--versao", required=True)
    a = ap.parse_args(argv)
    D, C, O = Path(a.dados), Path(a.cadastros), Path(a.saida)
    O.mkdir(parents=True, exist_ok=True)
    mun = {m["ibge"]: m for m in json.load(open(D / "municipal.json", encoding="utf-8"))["municipios"]}
    ver = json.load(open(D / "vereadores.json", encoding="utf-8"))["vereadores"]
    nomes = {(str(v["c"]), int(v["id"])): v["n"] for v in ver}
    cont = {}
    with open(O / "votacoes-municipais.csv", "w", newline="", encoding="utf-8") as fv, open(O / "votos-municipais.csv", "w", newline="", encoding="utf-8") as fo:
        wv, wo = csv.writer(fv), csv.writer(fo)
        wv.writerow(DIC["votacoes-municipais.csv"][1]); wo.writerow(DIC["votos-municipais.csv"][1])
        nv = no = 0
        for f in sorted(glob.glob(str(D / "votos" / "votos-municipais-[A-Z][A-Z].json"))):
            d = json.load(open(f, encoding="utf-8"))
            for x in d.get("parlamentares_fora_da_lista") or []:
                nomes.setdefault((str(x["c"]), int(x["id"])), x.get("n") or x.get("nome"))
            for v in d["votacoes"]:
                c = str(v["c"]); m = v.get("materia") or {}; t = v.get("totais") or {}
                secreta = v.get("tipo_votacao") == 3      # voto individual de votação secreta nunca entra no pacote
                votos = [] if secreta else v["votos"]
                s = sum(1 for _, x in votos if x == "Sim"); n = sum(1 for _, x in votos if x == "Não"); ab = sum(1 for _, x in votos if x == "Abstenção")
                wv.writerow([c, mun.get(c, {}).get("m"), mun.get(c, {}).get("uf"), v["id"], v["data"], v.get("s"), v.get("tipo_sessao"),
                             m.get("sigla"), m.get("numero"), m.get("ano"), m.get("ementa"), v.get("resultado"), t.get("sim"), t.get("nao"), t.get("abstencoes"),
                             None if secreta else int((s, n, ab) == (t.get("sim"), t.get("nao"), t.get("abstencoes"))), ";".join(sorted((v.get("tw") or {}).keys())), v.get("u"), m.get("u")])
                nv += 1
                for pid, voto in votos:
                    wo.writerow([c, v["id"], pid, nomes.get((c, int(pid))), voto]); no += 1
        cont["votacoes-municipais.csv"], cont["votos-municipais.csv"] = nv, no
    with open(O / "vereadores.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f); w.writerow(DIC["vereadores.csv"][1])
        for v in ver:
            w.writerow([v["c"], v["id"], v["n"], v.get("p"), v.get("u"), v.get("f")])
        cont["vereadores.csv"] = len(ver)
    with open(O / "cadeiras-federais.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f); w.writerow(DIC["cadeiras-federais.csv"][1]); n = 0
        cond = {}
        for arq in sorted(C.glob("camara-condicao-*.json")):
            cond = json.load(open(arq, encoding="utf-8"))
        for casa in ("camara", "senado"):
            d = json.load(open(C / f"{casa}.json", encoding="utf-8"))
            for m in d["membros"]:
                t = m.get("titular") or {}; sd = t.get("saida") or {}
                condicao = m.get("participacao") or (cond.get(m["id"], {}).get("condicao") if casa == "camara" else None)
                w.writerow([casa, m["id"], m["nome"], m.get("partido"), m.get("uf"), condicao, t.get("nome"), causa_publica(sd.get("causa")), sd.get("data"), d["coletado_em"][:10]]); n += 1
        cont["cadeiras-federais.csv"] = n
    fed = json.load(open(D / "federal.json", encoding="utf-8"))
    with open(O / "fidelidade-camara.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f); w.writerow(DIC["fidelidade-camara.csv"][1]); n = 0
        for dep in fed["deputados"]:
            for ano, x in sorted(dep["anos"].items()):
                w.writerow([dep["id"], dep["n"], dep["uf"], ano] + list(x)); n += 1
        cont["fidelidade-camara.csv"] = n
    mf = D / "mudou-federal.json"
    if mf.exists():
        M = json.load(open(mf, encoding="utf-8"))
        with open(O / "mudancas-federais.csv", "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f); w.writerow(DIC["mudancas-federais.csv"][1]); n = 0
            for i in M["mudancas"]:
                p = M["proposicoes"][str(i["p"])] if str(i["p"]) in M["proposicoes"] else M["proposicoes"][i["p"]]
                w.writerow([i["p"], p["s"], p["n"], p["a"], i["d"], i["e"], i.get("org"), i.get("t"), i.get("u"), p.get("em"), ";".join(p.get("tm") or [])]); n += 1
            cont["mudancas-federais.csv"] = n
    # dicionário e manifesto
    with open(O / "DICIONARIO.md", "w", encoding="utf-8") as f:
        f.write(f"# Dados Abertos do Legis {a.versao}: dicionário\n\n")
        for arq, (desc, campos) in DIC.items():
            if (O / arq).exists():
                f.write(f"## {arq}\n\n{desc} Linhas: {cont.get(arq, 0):,}.\n\n| campo | o que é |\n|---|---|\n".replace(",", "."))
                for k, v in campos.items():
                    f.write(f"| `{k}` | {v} |\n")
                f.write("\n")
    arquivos = sorted(p.name for p in O.glob("*.csv"))
    with zipfile.ZipFile(O / f"legis-dados-{a.versao}.zip", "w", zipfile.ZIP_DEFLATED) as z:
        for n in arquivos + ["DICIONARIO.md"]:
            z.write(O / n, n)
    man = {"nome": "Dados Abertos do Legis", "versao": a.versao, "gerado_em": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
           "arquivos": {n: {"linhas": cont.get(n), "sha256": sha(O / n), "bytes": os.path.getsize(O / n)} for n in arquivos},
           "zip": {"arquivo": f"legis-dados-{a.versao}.zip", "sha256": sha(O / f"legis-dados-{a.versao}.zip")},
           "licenca": "CC-BY-4.0",
           "fontes": ["dadosabertos.camara.leg.br", "legis.senado.leg.br/dadosabertos", "API REST do SAPL de cada câmara municipal", "dadosabertos.almg.gov.br"]}
    json.dump(man, open(O / "manifesto.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(json.dumps({k: v["linhas"] for k, v in man["arquivos"].items()}, ensure_ascii=False))


if __name__ == "__main__":
    main()
