#!/usr/bin/env python3
"""Acrescenta ao proposicoes-2025-2026.json do portal as proposições que a API da Câmara lista e os arquivos anuais não têm.

Uso: complementar_proposicoes.py <proposicoes-2025-2026.json> [--cache <pasta>] [--por-segundo 2] [--conferir]

Por que existe: os arquivos anuais da Câmara (dadosabertos.camara.leg.br/arquivos/) não
trazem as proposições cadastradas com atraso. Em 11/11/2026 a API listava 249 PLP de 2026 e o arquivo, 238: os PLP
290 a 301, com id recente e data de apresentação antiga. A ficha de quem assina um deles mostrava uma a menos.

Como faz:
  1. Lista, na API v2 (/proposicoes?siglaTipo=X&ano=Y), cada combinação de tipo e ano que o arquivo já tem.
  2. Para cada id que a API lista e o arquivo não tem, lê /proposicoes/{id}, /autores e /temas e monta a linha no
     formato do arquivo (id, sigla, número, ano, data, ementa, temas, autores, situação, url).
  3. Só acrescenta: nenhuma linha que já existe é alterada ou apagada. O que o arquivo tem e a API não lista é
     contado em meta.complemento_api.so_no_arquivo (não é apagado: a ausência na lista pode ser da API).
Autor deputado vira o código da Câmara (o mesmo que o arquivo usa); autor que não é deputado fica como o nome que a
API publica (órgão, Poder Executivo, Senado). Cada linha acrescentada fica registrada em meta.complemento_api.ids.

Com --conferir não grava: só diz quantas faltam e sai com erro se faltar alguma.
"""
from __future__ import annotations

import argparse, collections, json, re, sys, time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from legis.rede import Bloqueio, abrir  # noqa: E402

API = "https://dadosabertos.camara.leg.br/api/v2"
FICHA = "https://www.camara.leg.br/proposicoesWeb/fichadetramitacao?idProposicao={}"


class Cliente:
    def __init__(self, por_segundo: float, cache: Path | None):
        self.pausa = 1.0 / por_segundo; self.ultimo = 0.0; self.cache = cache; self.pedidos = 0
        if cache:
            cache.mkdir(parents=True, exist_ok=True)

    def json(self, caminho: str, guardar: bool = False):
        arq = self.cache / (re.sub(r"[^A-Za-z0-9]+", "_", caminho).strip("_") + ".json") if (self.cache and guardar) else None
        if arq and arq.exists():
            return json.loads(arq.read_text(encoding="utf-8"))
        espera = self.ultimo + self.pausa - time.monotonic()
        if espera > 0:
            time.sleep(espera)
        for tentativa in range(3):
            try:
                d = json.loads(abrir(API + caminho))
                break
            except Bloqueio:          # 401, 403, 429 ou robots: não repete
                raise
            except Exception:
                if tentativa == 2:
                    raise
                time.sleep(5 * (tentativa + 1))
        self.ultimo = time.monotonic(); self.pedidos += 1
        if arq:
            arq.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
        return d


def listar(cli: Cliente, sigla: str, ano: int) -> set[int]:
    ids, pagina = set(), 1
    while True:
        d = cli.json(f"/proposicoes?siglaTipo={sigla}&ano={ano}&itens=100&pagina={pagina}&ordem=ASC&ordenarPor=id")
        ids.update(int(x["id"]) for x in d.get("dados", []) if int(x.get("ano") or ano) == ano and x.get("siglaTipo") == sigla)
        if not any(l.get("rel") == "next" for l in d.get("links", [])):
            return ids
        pagina += 1


def dep_id(uri: str | None):
    m = re.search(r"/deputados/(\d+)$", uri or "")
    return int(m.group(1)) if m else None


def linha(cli: Cliente, pid: int, J: dict) -> list:
    p = cli.json(f"/proposicoes/{pid}", guardar=True)["dados"]
    autores = cli.json(f"/proposicoes/{pid}/autores", guardar=True)["dados"]
    temas = cli.json(f"/proposicoes/{pid}/temas", guardar=True)["dados"]
    aut = []
    for a in sorted(autores, key=lambda a: (a.get("ordemAssinatura") or 10**6)):
        d = dep_id(a.get("uri"))
        if d is not None and (a.get("tipo") or "").lower().startswith("deputad"):
            aut.append(d)
            J["deputados"].setdefault(str(d), a.get("nome") or "")
        elif a.get("nome"):
            aut.append(a["nome"])
    idx_t = []
    for t in temas:
        nome = t.get("tema")
        if not nome:
            continue
        if nome not in J["temas_nomes"]:
            J["temas_nomes"].append(nome)
        idx_t.append(J["temas_nomes"].index(nome))
    sit = ((p.get("statusProposicao") or {}).get("descricaoSituacao"))
    if sit and sit not in J["situacoes"]:
        J["situacoes"].append(sit)
    return [pid, p["siglaTipo"], int(p["numero"]), int(p["ano"]), (p.get("dataApresentacao") or "")[:10],
            p.get("ementa") or "", idx_t, aut, J["situacoes"].index(sit) if sit else None, FICHA.format(pid)]


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("arquivo"); ap.add_argument("--cache"); ap.add_argument("--por-segundo", type=float, default=2.0)
    ap.add_argument("--conferir", action="store_true")
    a = ap.parse_args(argv)
    caminho = Path(a.arquivo)
    J = json.loads(caminho.read_text(encoding="utf-8"))
    cli = Cliente(a.por_segundo, Path(a.cache) if a.cache else None)
    tem = {r[0] for r in J["proposicoes"]}
    combos = sorted({(r[1], r[3]) for r in J["proposicoes"]})
    na_api, por_combo = set(), {}
    for sigla, ano in combos:
        ids = listar(cli, sigla, ano)
        na_api |= ids
        por_combo[f"{sigla} {ano}"] = {"api": len(ids), "arquivo": sum(1 for r in J["proposicoes"] if (r[1], r[3]) == (sigla, ano)),
                                       "faltavam": len(ids - tem)}
    faltam = sorted(na_api - tem)
    resumo = {"faltavam": len(faltam), "so_no_arquivo": len(tem - na_api), "por_tipo_ano": por_combo}
    if a.conferir:
        print(json.dumps(resumo, ensure_ascii=False))
        sys.exit(1 if faltam else 0)
    novas = [linha(cli, pid, J) for pid in faltam]
    J["proposicoes"].extend(novas)
    meta = J.setdefault("meta", {})
    ant = (meta.get("complemento_api") or {}).get("ids") or []
    meta["complemento_api"] = {
        "o_que": "proposições que a API v2 da Câmara lista e os arquivos anuais não têm (cadastradas com atraso)",
        "fonte": API + "/proposicoes", "em": time.strftime("%Y-%m-%dT%H:%MZ", time.gmtime()),
        "ids": sorted(set(ant) | set(faltam)), "so_no_arquivo": len(tem - na_api), "por_tipo_ano": por_combo}
    compacto = "\n " not in caminho.read_text(encoding="utf-8")[:300]
    caminho.write_text(json.dumps(J, ensure_ascii=False, separators=(",", ":")) if compacto else json.dumps(J, ensure_ascii=False, indent=1),
                       encoding="utf-8")
    resumo.update(acrescentadas=len(novas), pedidos=cli.pedidos)
    print(json.dumps(resumo, ensure_ascii=False))


if __name__ == "__main__":
    main()
