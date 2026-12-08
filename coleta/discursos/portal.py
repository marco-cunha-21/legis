#!/usr/bin/env python3
"""Discursos para o portal: um arquivo por parlamentar, mais recente primeiro.

Uso: portal.py <discursos-camara.jsonl> <discursos-senado pasta> <federal.json> <saida dados/discursos> [--desde 2025-02-01]
              [--perfil dados/perfil/camara.json]   (marca a fala de quem estava fora do exercício na data: fora_exercicio)

dados/discursos/camara-<b>.json e senado-<b>.json (b = id % BALDES), com {desde, por_id: {id: [{d, tipo, fase,
p, uf, sum, kw, tx, u}]}}. Todo parlamentar cuja coleta deu certo ganha arquivo, mesmo sem discurso (lista vazia); quem não foi coletado
fica sem arquivo, e a página diz "ainda não coletado" em vez de "nenhum discurso".
Também dados/discursos/resumo.json: contagens por casa, por tipo e por mês (para a página de cobertura).

Orador trocado (achado de 12/11/2026): a Câmara pode pôr na lista de um deputado o texto que a própria
taquigrafia diz ser de outro. Cada texto da Câmara passa por
camara.conferir_orador(); o que dá "conflito" não entra na ficha do deputado da lista nem é dado ao nomeado: vai para
dados/discursos/conflitos.json, que diz o que a Câmara atribui, o que o texto diz e em que outras listas da Câmara o
mesmo texto aparece, com o link de cada lista. Sem hífen no nome do arquivo de propósito: fatiar.py só pega
discursos/*-*.json.
"""
import argparse, collections, hashlib, json, re, sys

# O artifact aceita no máximo 511 arquivos por versão: os discursos vão em baldes por id (id % BALDES), não um
# arquivo por parlamentar. A página calcula o balde do mesmo jeito.
BALDES = {"camara": 48, "senado": 4}
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from camara import API as API_CAMARA, conferir_orador, indice_nomes  # noqa: E402

REGRA_CONFLITO = ("motivo 'orador_do_texto': a Câmara põe este texto na lista do deputado indicado, mas o cabeçalho escrito "
                  "pela taquigrafia nomeia outro orador (outro deputado do cadastro ou outra UF). Motivo "
                  "'mesmo_texto_em_varias_listas': o texto não tem cabeçalho com o orador e a Câmara põe o mesmo texto, no "
                  "mesmo horário, na lista de mais de um deputado. Nos dois casos o Legis não decide de quem é: o texto sai "
                  "da ficha e não é dado a ninguém. Fonte: /api/v2/deputados/{id}/discursos (link de cada lista no item).")


def _chave_texto(x):
    t = (x.get("transcricao") or "").strip()
    return (x.get("dataHoraInicio"), hashlib.sha1(t.encode("utf-8")).hexdigest()) if t else None


def _lista_url(i, d):
    return API_CAMARA.format(id=i, d0=d[:10], d1=d[:10], p=1)


def fora_do_exercicio(carreira, dia):
    """A data cai depois de uma saída do exercício sem entrada até ela (carreira de perfil/camara.json)? None = não se
    sabe. No dia da própria saída não se marca: a fala pode ter sido antes."""
    ev = [(d[:10], 0, "s") for d, _ in (carreira or {}).get("saidas") or [] if d] + \
         [(d[:10], 1, "e") for d, _ in (carreira or {}).get("entradas") or [] if d]
    ev = sorted(e for e in ev if e[0] <= dia)
    if not ev:
        return None
    d, _, t = ev[-1]
    return t == "s" and d < dia


def kws(s):
    return [k.strip() for k in re.split(r"[,\r\n]+", s or "") if k.strip()]


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("camara"); ap.add_argument("senado"); ap.add_argument("federal"); ap.add_argument("saida")
    ap.add_argument("--desde", default="2025-02-01")
    ap.add_argument("--perfil", help="perfil/camara.json: marca a fala dada fora do exercício do mandato (carreira)")
    a = ap.parse_args(argv)
    PERFIL = json.load(open(a.perfil, encoding="utf-8"))["pessoas"] if a.perfil else {}
    F = json.load(open(a.federal, encoding="utf-8"))
    O = Path(a.saida); O.mkdir(parents=True, exist_ok=True)
    cam = collections.defaultdict(list)
    deps = {str(d["id"]): d for d in F["deputados"]}
    nomes = indice_nomes(F["deputados"])
    linhas = [json.loads(l) for l in open(a.camara, encoding="utf-8")]
    listas = collections.defaultdict(set)             # o mesmo texto (início + transcrição) em que listas da Câmara
    for x in linhas:
        k = _chave_texto(x)
        if k:
            listas[k].add(str(x["dep"]))
    conflitos, situacoes, grafias = [], collections.Counter(), collections.Counter()
    n_fora, n_cargo = 0, 0

    def pessoa(i):
        return {"id": i, "n": deps[i]["n"], "uf": deps[i].get("uf")} if i in deps else {"id": i}
    for x in linhas:
        d = (x.get("dataHoraInicio") or "")
        if d[:10] < a.desde:
            continue
        di = str(x["dep"])
        dep = deps.get(di) or {"id": di, "n": x.get("n") or "", "uf": x.get("uf")}
        c = conferir_orador(x.get("transcricao"), dep, nomes)
        outras = sorted(listas.get(_chave_texto(x), set()) - {di})
        if c["situacao"] == "sem_cabecalho" and outras:   # sem orador escrito e em mais de uma lista: um deles está errado
            c = {**c, "situacao": "ambiguo"}
        situacoes[c["situacao"]] += 1
        if c["situacao"] == "grafia":
            grafias[(di, dep["n"], c["orador_texto"])] += 1
        if c["situacao"] in ("conflito", "ambiguo"):
            amb = c["situacao"] == "ambiguo"
            conflitos.append({"d": d.replace("T", " "), "tipo": x.get("tipoDiscurso"), "fase": (x.get("faseEvento") or {}).get("titulo"),
                              "sum": x.get("sumario"), "u": x.get("urlTexto"),
                              "motivo": "mesmo_texto_em_varias_listas" if amb else "orador_do_texto",
                              "camara_atribui_a": pessoa(di), "prova_lista": _lista_url(di, d),
                              "texto_diz": None if amb else {"nome": c["orador_texto"], "partido": c["partido_texto"], "uf": c["uf_texto"]},
                              "cabecalho": None if amb else c["cabecalho"],
                              "inicio_do_texto": (x.get("transcricao") or "").strip()[:160] if amb else None,
                              "nome_igual_ao_de": [] if amb else [pessoa(i) for i in c["nome_igual_a"]],
                              "tambem_na_lista_de": [{**pessoa(i), "prova_lista": _lista_url(i, d)} for i in outras]})
            continue
        item = {"d": d.replace("T", " "), "tipo": x.get("tipoDiscurso"), "fase": (x.get("faseEvento") or {}).get("titulo"),
                "sum": x.get("sumario"), "kw": kws(x.get("keywords")), "tx": (x.get("transcricao") or "").strip(), "u": x.get("urlTexto")}
        # Papel e exercício na data: a autoria confere, mas a fala é de quem estava
        # como ministro (cabeçalho "O SR. MINISTRO ...") ou fora do exercício do mandato na data (carreira)
        if c.get("cargo"):
            item["papel"] = c["cargo"].capitalize(); n_cargo += 1
        if fora_do_exercicio((PERFIL.get(di) or {}).get("carreira"), d[:10]):
            item["fora_exercicio"] = True; n_fora += 1
        cam[di].append(item)
    sen = collections.defaultdict(list)
    sp = Path(a.senado) / "discursos-senado.jsonl"
    pasta_texto = Path(a.senado) / "texto"

    def _texto_senado(pid):
        """Texto integral baixado à parte (arquivoTextoPronunciamento do Senado), em texto/<id>.txt."""
        f = pasta_texto / f"{pid}.txt"
        return f.read_text(encoding="utf-8").strip() if pid and f.exists() else None
    for linha in open(sp, encoding="utf-8"):
        x = json.loads(linha)
        if (x.get("d") or "") < a.desde or x.get("casa") not in ("SF", None):
            continue
        sen[str(x["sen"])].append({"d": x["d"], "tipo": x.get("tipo"), "p": x.get("p"), "uf": x.get("uf"), "sum": x.get("resumo"),
                                   "kw": [k.strip().capitalize() for k in (x.get("indexacao") or "").split(",") if k.strip()][:12],
                                   "tx": x.get("texto") or _texto_senado(x.get("id")), "u": x.get("u")})
    cont = {"camara": 0, "senado": 0}
    tipos = {"camara": collections.Counter(), "senado": collections.Counter()}
    meses = collections.Counter()
    # Só ganha arquivo (inclusive vazio) quem foi de fato coletado; os outros ficam sem arquivo e a página diz "não coletado"
    col = Path(a.camara).parent / "coletados.json"
    ids_cam = (set(json.load(open(col))) if col.exists() else set()) | set(cam)
    baldes = {"camara": collections.defaultdict(dict), "senado": collections.defaultdict(dict)}
    for i in ids_cam:
        it = sorted(cam.get(i, []), key=lambda x: x["d"], reverse=True)
        baldes["camara"][int(i) % BALDES["camara"]][i] = it
        cont["camara"] += len(it); tipos["camara"].update(x["tipo"] for x in it); meses.update(("camara", x["d"][:7]) for x in it)
    ids_sen = set(json.load(open(Path(a.senado) / "coletados.json"))) if (Path(a.senado) / "coletados.json").exists() else set(sen)
    for i in ids_sen:
        it = sorted(sen.get(i, []), key=lambda x: x["d"], reverse=True)
        baldes["senado"][int(i) % BALDES["senado"]][i] = it
        cont["senado"] += len(it); tipos["senado"].update(x["tipo"] for x in it); meses.update(("senado", x["d"][:7]) for x in it)
    for casa, bs in baldes.items():
        for b in range(BALDES[casa]):
            (O / f"{casa}-{b}.json").write_text(json.dumps({"desde": a.desde, "por_id": bs.get(b, {})}, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    com_texto = sum(1 for v in sen.values() for x in v if x.get("tx"))
    res = {"gerado_em": __import__("datetime").datetime.now(__import__("datetime").timezone.utc).isoformat(timespec="seconds"), "desde": a.desde, "baldes": BALDES, "pronunciamentos": cont, "senado_com_texto_integral": com_texto,
           "parlamentares": {"camara": len(ids_cam), "senado": len(ids_sen)},
           "tipos": {k: dict(v.most_common()) for k, v in tipos.items()},
           "por_mes": [[c, m, n] for (c, m), n in sorted(meses.items())]}
    conflitos.sort(key=lambda z: (z["camara_atribui_a"]["id"], z["d"]), reverse=False)
    por_dep = collections.Counter(z["camara_atribui_a"]["id"] for z in conflitos)
    (O / "conflitos.json").write_text(json.dumps({
        "gerado_em": res["gerado_em"], "desde": a.desde, "regra": REGRA_CONFLITO, "total": len(conflitos),
        "por_deputado_da_lista": dict(por_dep.most_common()),
        "por_motivo": dict(collections.Counter(z["motivo"] for z in conflitos)), "itens": conflitos}, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    res["conferencia_orador_camara"] = {
        "textos": sum(situacoes.values()), "situacoes": dict(situacoes), "conflitos_fora_da_ficha": len(conflitos),
        "arquivo_conflitos": "discursos/conflitos.json",
        "fora_do_exercicio": n_fora if a.perfil else None, "com_cargo_no_cabecalho": n_cargo,
        "grafia_diferente_mantida": [{"id": i, "n": n, "nome_no_texto": t, "textos": k} for (i, n, t), k in sorted(grafias.items())]}
    (O / "resumo.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({k: res[k] for k in ("pronunciamentos", "senado_com_texto_integral", "parlamentares")}, ensure_ascii=False))
    print(json.dumps({"orador": dict(situacoes), "conflitos_por_deputado_da_lista": dict(por_dep.most_common())}, ensure_ascii=False))


if __name__ == "__main__":
    main()
