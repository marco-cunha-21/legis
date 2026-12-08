#!/usr/bin/env python3
"""Índices de pessoa (presença, autoria, relatoria, votos) das casas que usam SAPL. As regras estão em
legis/sapl_indices.py; este script coleta, monta e grava.

Uso:
  sapl.py coletar --ufs AC,AM,PB,PI,RO,AL,TO --minutos 110   # um fio por casa, 1 pedido por Crawl-delay
  sapl.py gerar   --ufs AC,AM,PB,PI,RO,AL,TO                 # só do cache, sem rede; grava al-<uf>.json
  sapl.py estado  --ufs ...                                  # quanto já foi lido e quanto falta (estimado)
  sapl.py coletar --base https://sapl.<cidade>.<uf>.leg.br --casa <slug>   # qualquer câmara com SAPL

A coleta é retomável: cada resposta fica em <cache>/<host>/ e não é pedida de novo. AL e TO: se outro coletor
(coleta/assembleias.py sincronizar com AL/TO) estiver rodando, o fio daquela casa espera ele terminar.

Lista de deputados: a do estadual.json; para a PB, a do cadastro lido por mandato oficial vigente
(dados/cadastros/al-pb.json, coleta/cadastros/atualizar.py), ligada ao SAPL pelo id do link `u`. Pasta do cadastro:
LEGIS_CADASTROS (padrão dados/cadastros). Cadastro que não passa na conferência do portal não é usado.

Bases: a URL do SAPL que o portal usa em dados/estadual.json (campo `sapl` da casa), porque é dela que vêm os ids
do campo `u` dos deputados (PB: sapl3.al.pb.leg.br). Sem o campo, legis/assembleias.py.
"""
from __future__ import annotations

import argparse
import datetime as dt
import importlib.util
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(RAIZ))

from legis.assembleias import ASSEMBLEIAS, SO_COLETA  # noqa: E402
from legis.sapl_indices import (ORDEM_ETAPAS, ErroSapl, Fonte, cadastro_portal, executar_etapas,  # noqa: E402
                              gerar_indice, host_de, resumo_etapas)

S = Path(os.environ.get("LEGIS_TRABALHO", "tmp/trabalho"))
CACHE = S / "indices" / "cache-sapl"
SAIDA = S / "indices" / "sapl"
ESTADUAL = S / "legis-juntos" / "dados" / "estadual.json"
# Cadastro diário das casas (coleta/cadastros/atualizar.py). Para a casa lida por mandato oficial (PB), a lista de
# deputados do índice vem dele, pelo mesmo caminho do portal (coleta/estadual/portal_api.py), e não do `ativo` do SAPL
# que o estadual.json da prévia ainda carrega. LEGIS_CADASTROS troca a pasta (conferência fora do repositório).
CADASTROS = Path(os.environ.get("LEGIS_CADASTROS") or RAIZ / "dados" / "cadastros")
VOTOS = S / "votos-estaduais" / "resultados"
DESDE = "2025-02-01"
OUTRO_COLETOR = "assembleias.py sincronizar"
# Documentos oficiais da casa lidos fora do SAPL (ata da sessão), por casa: indício na sequência longa que cobre a data
# (legis.sapl_indices.gerar_indice, `indicios`). Não mudam conta nenhuma. Só entra documento lido pelo Legis, com o
# link e a frase curta que ele diz sobre a pessoa; nada de dado pessoal.
class _DadosJson:
    """Lido de dados/ só no primeiro uso (importar o módulo não toca o disco)."""
    def __init__(self, rel, conv=None):
        self._rel, self._conv, self._v = rel, conv, None

    def _carregar(self):
        if self._v is None:
            import json as _j
            from pathlib import Path as _P
            v = _j.loads((_P(__file__).resolve().parents[2] / self._rel).read_text(encoding="utf-8"))
            self._v = self._conv(v) if self._conv else v
        return self._v

    def __getattr__(self, k):
        return getattr(self._carregar(), k)

    def __iter__(self):
        return iter(self._carregar())

    def __contains__(self, k):
        return k in self._carregar()

    def __getitem__(self, k):
        return self._carregar()[k]

    def __len__(self):
        return len(self._carregar())


DOCUMENTOS = _DadosJson("dados/cidades/documentos-das-casas.json")


def estadual_com_cadastro(estadual: dict, uf: str, pasta: Path = CADASTROS) -> tuple[dict, str]:
    """(estadual, aviso). Troca os deputados da UF pelos do cadastro lido por mandato oficial, se a casa é dessas
    (portal_api.CASAS[uf]["por_mandato"]) e o cadastro passa na conferência do portal. Senão devolve o estadual como
    veio, com o motivo no aviso: o índice nunca liga por nome para compensar uma lista que falhou."""
    spec = importlib.util.spec_from_file_location("portal_api_estadual", RAIZ / "coleta" / "estadual" / "portal_api.py")
    pa = importlib.util.module_from_spec(spec)
    sys.modules.setdefault("portal_api_estadual", pa)
    spec.loader.exec_module(pa)
    if not pa.CASAS.get(uf, {}).get("por_mandato"):
        return estadual, ""
    arq = pasta / pa.CASAS[uf]["arquivo"]
    if not arq.exists():
        return estadual, f"{uf}: sem {arq}; lista do estadual.json"
    try:
        return pa.aplicar_estadual(estadual, {uf: json.loads(arq.read_text(encoding="utf-8"))}), ""
    except pa.Recusado as e:
        return estadual, f"{uf}: cadastro não serve ({e}); lista do estadual.json"


def casas(estadual: dict, ufs: list[str]) -> list[dict]:
    meta = {c["uf"]: c for c in estadual["casas"]}
    out = []
    for uf in ufs:
        c = meta.get(uf, {})
        base = (c.get("sapl") or (ASSEMBLEIAS.get(uf) or SO_COLETA.get(uf) or ("",))[0]).rstrip("/")
        if not base:
            raise SystemExit(f"{uf}: sem SAPL conhecido")
        out.append({"uf": uf, "casa": f"al-{uf.lower()}", "base": base,
                    "nome": c.get("nome") or (ASSEMBLEIAS.get(uf) or SO_COLETA.get(uf))[1]})
    return out


def outro_coletor_ativo(uf: str) -> bool:
    try:
        r = subprocess.run(["pgrep", "-af", OUTRO_COLETOR], capture_output=True, text=True, timeout=10)
    except Exception:
        return False
    for linha in r.stdout.splitlines():
        if "pgrep" in linha:
            continue
        if "--ufs" in linha and uf in linha.split("--ufs", 1)[1].split()[0].split(","):
            return True
        if "--ufs" not in linha and uf in ASSEMBLEIAS:
            return True
    return False


def coletar_uma(c: dict, prazo: float, desde: str, ate: str, log) -> dict:
    uf = c["uf"]
    while uf and outro_coletor_ativo(uf):
        if time.monotonic() > prazo:
            return {"erro": "outro coletor ainda rodando contra o host; nada pedido"}
        log(f"{uf}: outro coletor ativo contra {c['base']}; esperando")
        time.sleep(60)
    f = Fonte(c["base"], CACHE, prazo=prazo)
    f.travar()
    t0 = time.monotonic()
    et = executar_etapas(f, desde, ate)
    r = {"base": c["base"], "pedidos": f.pedidos, "segundos": round(time.monotonic() - t0),
         "etapas": resumo_etapas(et), "em": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")}
    (CACHE / host_de(c["base"]) / "progresso.json").write_text(json.dumps(r, ensure_ascii=False, indent=1))
    log(f"{uf}: {f.pedidos} pedidos; " + ", ".join(f"{k}={'ok' if isinstance(v, dict) and 'registros' in v else (v.get('erro') if isinstance(v, dict) else v)}"
                                                  for k, v in r["etapas"].items()))
    return r


def gerar_uma(c: dict, estadual: dict, desde: str, ate: str) -> dict:
    f = Fonte(c["base"], CACHE, offline=True)
    et = executar_etapas(f, desde, ate)
    host = host_de(c["base"])
    if c["uf"] is None:   # câmara municipal: o id da pessoa é o do SAPL
        parl = et.get("parlamentares")
        mapa = {r["id"]: str(r["id"]) for r in getattr(parl, "registros", [])}
        sem = []
    else:
        estadual, aviso = estadual_com_cadastro(estadual, c["uf"])
        if aviso:
            print(aviso, file=sys.stderr)
        mapa, sem = cadastro_portal(estadual, c["uf"], host)
    vp = Path(c["votos"]) if c.get("votos") else VOTOS / f"{host}.json"
    votos = json.loads(vp.read_text()) if vp.exists() else None
    ind = gerar_indice(c["casa"], c["nome"], c["base"], et, mapa, desde, ate, votos, sem,
                       indicios=DOCUMENTOS.get(c["casa"]))
    if votos is not None:
        ind["fontes"]["votos_coleta"] = f"coleta/votos_municipais/coletar.py, resultado de {votos.get('coletado_em')}"
    ind["coleta"] = resumo_etapas(et)
    SAIDA.mkdir(parents=True, exist_ok=True)
    (SAIDA / f"{c['casa']}.json").write_text(json.dumps(ind, ensure_ascii=False, indent=1), encoding="utf-8")
    return ind


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["coletar", "gerar", "estado"])
    ap.add_argument("--ufs", default="AC,AM,PB,PI,RO,AL,TO")
    ap.add_argument("--minutos", type=float, default=110)
    ap.add_argument("--desde", default=DESDE)
    ap.add_argument("--ate", default=dt.date.today().isoformat())
    ap.add_argument("--base", help="câmara municipal: URL do SAPL (id da pessoa = id do SAPL)")
    ap.add_argument("--casa", help="slug da casa para --base")
    ap.add_argument("--votos", help="resultado de coleta/votos_municipais/coletar.py para --base")
    a = ap.parse_args(argv)
    estadual = json.loads(ESTADUAL.read_text())
    if a.base:
        if not a.casa:
            ap.error("--base pede --casa")
        cs = [{"uf": None, "casa": a.casa, "base": a.base.rstrip("/"), "nome": a.casa, "votos": a.votos}]
    else:
        cs = casas(estadual, [u.strip().upper() for u in a.ufs.split(",") if u.strip()])
    lock = threading.Lock()

    def log(msg):
        with lock:
            print(time.strftime("%H:%M:%S"), msg, flush=True)

    if a.cmd == "coletar":
        prazo = time.monotonic() + a.minutos * 60
        res = {}

        def fio(c):
            try:
                res[c["uf"]] = coletar_uma(c, prazo, a.desde, a.ate, log)
            except ErroSapl as e:
                res[c["uf"]] = {"erro": str(e)[:300]}
                log(f"{c['uf']}: ERRO {e}")
            try:
                gerar_uma(c, estadual, a.desde, a.ate)
            except Exception as e:  # geração nunca derruba a coleta das outras casas
                log(f"{c['uf']}: geração falhou: {e!r}")
        ts = [threading.Thread(target=fio, args=(c,)) for c in cs]
        for t in ts:
            t.start()
        for t in ts:
            t.join()
        print(json.dumps({k: {kk: vv for kk, vv in v.items() if kk != "etapas"} for k, v in res.items()},
                         ensure_ascii=False))
    elif a.cmd == "gerar":
        for c in cs:
            ind = gerar_uma(c, estadual, a.desde, a.ate)
            blocos = {b: sum(1 for p in ind["pessoas"].values() if b in p) for b in ("presenca", "autoria", "relatoria", "votos")}
            print(c["casa"], "pessoas", len(ind["pessoas"]), blocos, "nao_publicado", ind["nao_publicado"],
                  "nao_coletado", ind["nao_coletado"], "sem_cadastro", ind["sem_cadastro"]["contagem"])
    else:
        # do cache, sem rede: o que já foi lido por etapa e onde cada etapa parou
        for c in cs:
            f = Fonte(c["base"], CACHE, offline=True)
            et = executar_etapas(f, a.desde, a.ate)
            n = len(list((CACHE / host_de(c["base"])).glob("*.json")))
            linha = []
            for k, v in resumo_etapas(et).items():
                if "registros" in v:
                    linha.append(f"{k}={v['registros']}")
                else:
                    det = v.get("detalhe", "")
                    pg = det.split("page=")[1].split("&")[0] if "page=" in det else "?"
                    linha.append(f"{k}:FALTA(pág {pg})")
            tot = {}
            for nome in ("presenca", "autoria", "materias"):
                filt = {"data_apresentacao__gte": a.desde, "data_apresentacao__lte": a.ate} if nome == "materias" else {}
                d = f.em_cache(f.url(f"api/{'sessao/sessaoplenariapresenca' if nome == 'presenca' else 'materia/' + ('autoria' if nome == 'autoria' else 'materialegislativa')}/",
                                     {**filt, "o": "id", "page": 1, "page_size": 100}))
                if d and d.get("status") == 200:
                    tot[nome] = d["pagination"].get("total_entries")
            print(c["uf"], f"respostas_em_cache={n}", " ".join(linha), "totais_servidor", tot)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
