#!/usr/bin/env python3
"""Sexo oficial de deputados federais e senadores, para a concordância de gênero dos textos do portal.

Uso: sexo_parlamentar.py --federal <dados/federal.json> --saida <dados/sexo.json>
                         [--camara-csv <arquivo ou URL>] [--senado-json <arquivo ou URL>]

Fontes oficiais (padrão, quando não se passa arquivo):
  Câmara: arquivo de deputados dos Dados Abertos (coluna siglaSexo, "M" ou "F"), um registro por deputado de todas as
          legislaturas: https://dadosabertos.camara.leg.br/arquivos/deputados/csv/deputados.csv
  Senado: lista dos senadores em exercício (IdentificacaoParlamentar.SexoParlamentar, "Masculino" ou "Feminino"):
          https://legis.senado.leg.br/dadosabertos/senador/lista/atual.json

Regra: só entra quem está em dados/federal.json (deputados e senadores do portal), pelo código oficial; valor que não
seja exatamente M/F (Câmara) ou Masculino/Feminino (Senado) fica de fora, e o portal usa texto neutro. Nunca se infere
pelo nome. O arquivo da Câmara traz CPF, data e local de nascimento: nada disso é lido para a saída nem gravado; só o
código (do campo uri) e siglaSexo.
"""
import argparse, csv, io, json, pathlib, sys
from datetime import datetime, timezone

URL_CAMARA = "https://dadosabertos.camara.leg.br/arquivos/deputados/csv/deputados.csv"
URL_SENADO = "https://legis.senado.leg.br/dadosabertos/senador/lista/atual.json"
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2]))
from legis.rede import abrir  # noqa: E402
SEN = {"Masculino": "M", "Feminino": "F"}


def ler(fonte, json_=False):
    if fonte.startswith("https://"):
        dados = abrir(fonte, aceita="application/json" if json_ else "*/*", timeout=90)
    else:
        with open(fonte, "rb") as f:
            dados = f.read()
    txt = dados.decode("utf-8-sig")
    return json.loads(txt) if json_ else txt


def sexo_camara(txt):
    """{código: "M"|"F"} a partir do CSV oficial; só lê uri e siglaSexo."""
    r = csv.DictReader(io.StringIO(txt), delimiter=";")
    if not r.fieldnames or "uri" not in r.fieldnames or "siglaSexo" not in r.fieldnames:
        raise ValueError(f"CSV da Câmara sem as colunas uri/siglaSexo: {r.fieldnames}")
    out = {}
    for linha in r:
        cod = (linha.get("uri") or "").rstrip("/").rsplit("/", 1)[-1]
        s = (linha.get("siglaSexo") or "").strip()
        if cod.isdigit() and s in ("M", "F"):
            out[cod] = s
    return out


def sexo_senado(j):
    """{código: "M"|"F"} a partir da lista oficial de senadores em exercício."""
    p = j["ListaParlamentarEmExercicio"]["Parlamentares"]["Parlamentar"]
    if isinstance(p, dict):
        p = [p]
    out = {}
    for x in p:
        i = x.get("IdentificacaoParlamentar") or {}
        cod, s = str(i.get("CodigoParlamentar") or ""), SEN.get((i.get("SexoParlamentar") or "").strip())
        if cod.isdigit() and s:
            out[cod] = s
    return out


def montar(federal, cam, sen, fontes):
    deps = [str(d["id"]) for d in federal["deputados"]]
    sens = [str(s["id"]) for s in federal["senadores"]]
    c = {i: cam[i] for i in deps if i in cam}
    s = {i: sen[i] for i in sens if i in sen}
    return {
        "gerado_em": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "fontes": fontes,
        "regra": "Sexo como a casa publica: Câmara, coluna siglaSexo do arquivo oficial de deputados (M/F); Senado, "
                 "SexoParlamentar da lista de senadores em exercício (Masculino/Feminino). Quem não tem o campo fica "
                 "de fora e o portal usa texto neutro. Nada é inferido pelo nome.",
        "camara": c, "senado": s,
        "contagens": {"camara": {"no_portal": len(deps), "com_sexo": len(c), "F": sum(v == "F" for v in c.values())},
                      "senado": {"no_portal": len(sens), "com_sexo": len(s), "F": sum(v == "F" for v in s.values())}},
    }


def main(argv=None):
    a = argparse.ArgumentParser()
    a.add_argument("--federal", required=True)
    a.add_argument("--saida", required=True)
    a.add_argument("--camara-csv", default=URL_CAMARA)
    a.add_argument("--senado-json", default=URL_SENADO)
    o = a.parse_args(argv)
    federal = json.load(open(o.federal, encoding="utf-8"))
    cam = sexo_camara(ler(o.camara_csv))
    sen = sexo_senado(ler(o.senado_json, json_=True))
    fontes = {"camara": URL_CAMARA if not o.camara_csv.startswith("https://") else o.camara_csv,
              "senado": URL_SENADO if not o.senado_json.startswith("https://") else o.senado_json}
    out = montar(federal, cam, sen, fontes)
    with open(o.saida, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, separators=(",", ":"))
    ct = out["contagens"]
    print(f"câmara: {ct['camara']['com_sexo']} de {ct['camara']['no_portal']} deputados com sexo oficial; "
          f"senado: {ct['senado']['com_sexo']} de {ct['senado']['no_portal']} senadores")
    falta = ct["camara"]["no_portal"] - ct["camara"]["com_sexo"] + ct["senado"]["no_portal"] - ct["senado"]["com_sexo"]
    return 0 if falta == 0 else 0  # quem falta sai com texto neutro; não é erro


if __name__ == "__main__":
    sys.exit(main())
