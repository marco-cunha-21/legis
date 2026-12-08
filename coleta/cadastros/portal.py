#!/usr/bin/env python3
"""Exporta os cadastros para o portal: quem é suplente, por quê, e o que mudou.

Uso: portal.py <pasta dados/cadastros> <saida cadeiras.json> [--condicao camara-condicao-*.json]
Só nome, partido, UF, ids, datas e causas publicadas; nada de contato. Causa de saúde ou de família e licença
particular saem como "Licença" ou "Afastamento" (legis/causa_pessoal.py).
"""
import argparse, glob, json, os, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from legis.causa_pessoal import causa_publica  # noqa: E402


def _titular(t):
    """O titular com a causa de saída que pode sair por pessoa: vale também para cadastro gravado antes da regra."""
    if t and isinstance(t.get("saida"), dict) and "causa" in t["saida"]:
        t = dict(t, saida=dict(t["saida"], causa=causa_publica(t["saida"]["causa"])))
    return t


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("pasta"); ap.add_argument("saida"); ap.add_argument("--condicao")
    a = ap.parse_args(argv)
    p = Path(a.pasta)
    sen = json.loads((p / "senado.json").read_text(encoding="utf-8"))
    cam = json.loads((p / "camara.json").read_text(encoding="utf-8"))
    out = {"gerado_em": max(sen["coletado_em"], cam["coletado_em"]),
           "fontes": {"senado": "https://legis.senado.leg.br/dadosabertos/senador/lista/atual",
                      "camara": "https://dadosabertos.camara.leg.br/api/v2/deputados"},
           "senado": {}, "camara": {}, "mudancas": []}
    for m in sen["membros"]:
        out["senado"][m["id"]] = {"participacao": m.get("participacao"), "titular": _titular(m.get("titular")),
                                  "suplentes": m.get("suplentes", []), "mandato": m.get("mandato")}
    cond = a.condicao or (sorted(glob.glob(str(p / "camara-condicao-*.json"))) or [None])[-1]
    if cond:
        out["camara_condicao_em"] = os.path.basename(cond)[16:26]
        for i, s in json.loads(Path(cond).read_text(encoding="utf-8")).items():
            if s.get("condicao") and s["condicao"] != "Titular":
                out["camara"][i] = {k: s.get(k) for k in ("condicao", "situacao", "descricao", "data")}
    out["assembleias"] = {}
    for f in sorted(p.glob("al-*.json")):
        d = json.loads(f.read_text(encoding="utf-8"))
        out["assembleias"][f.stem] = {"casa": d["casa"], "n": d["n"], "cadeiras": d["cadeiras_legais"], "coletado_em": d["coletado_em"],
                                      "suplentes": [{"id": m["id"], "nome": m["nome"], "partido": m.get("partido"), "u": m.get("u")}
                                                    for m in d["membros"] if m.get("participacao") == "Suplente"],
                                      "informa_suplente": bool(d["membros"]) and all(m.get("participacao") for m in d["membros"])}
        # informa_suplente só quando a casa diz a condição de todos: PE e RN trazem a chave nula (12/11/2026), e "nenhum
        # suplente em exercício, segundo o sistema da casa" seria falso para PE (a biografia oficial de um deputado diz que ele é suplente)
    lm = p / "mudancas.jsonl"
    if lm.exists():
        ev = [json.loads(l) for l in lm.read_text(encoding="utf-8").splitlines() if l.strip()]
        keep = ("em", "casa", "tipo", "id", "nome", "partido", "partido_antes", "uf", "status", "na_posse", "n", "detalhe")
        out["mudancas"] = [{k: e[k] for k in keep if k in e} for e in ev][-300:]
    Path(a.saida).write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(len(out["senado"]), "senadores;", len(out["camara"]), "deputados não titulares;", len(out["mudancas"]), "eventos")


if __name__ == "__main__":
    main()
