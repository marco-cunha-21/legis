#!/usr/bin/env python3
"""Situação atual de quem tem ficha de deputado federal e não está na lista de deputados em exercício.

Uso: situacao_camara.py --federal <dados/federal.json> --perfil <dados/perfil/camara.json> --cache <pasta>
                        --saida <dados/situacao-camara.json> [--minutos N]

Quem entra: os deputados de federal.json sem `p_em` (fora da lista oficial de deputados em exercício) que são da
legislatura atual, isto é, estão em perfil/camara.json ou votaram em plenário de 2023 em diante. Para cada um, um
pedido a https://dadosabertos.camara.leg.br/api/v2/deputados/{id} (um por vez, 0,5 s entre pedidos, cache em disco)
e só estes campos de `ultimoStatus` são guardados: situacao, condicaoEleitoral, data, descricaoStatus, siglaPartido,
idLegislatura. Nada de e-mail, CPF ou nascimento. O motivo da saída vem da última "saída" da carreira em
perfil/camara.json (mesma API, /deputados/{id}/historico), quando ela é a última movimentação.
Quem é de legislatura anterior não é consultado: o portal diz "ex-deputado", com o último ano com voto.
"""
import argparse, json, pathlib, sys, time, urllib.error
from datetime import datetime, timezone

API = "https://dadosabertos.camara.leg.br/api/v2/deputados/{}"
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2]))
from legis.rede import Bloqueio, abrir  # noqa: E402
CAMPOS = ("situacao", "condicaoEleitoral", "data", "descricaoStatus", "siglaPartido", "idLegislatura")


def status_da_resposta(j):
    u = (j.get("dados") or {}).get("ultimoStatus") or {}
    return {k: u.get(k) for k in CAMPOS}


def baixar(cod, cache):
    arq = cache / f"{cod}.json"
    if arq.exists():
        return json.loads(arq.read_text(encoding="utf-8"))
    st = status_da_resposta(json.loads(abrir(API.format(cod)).decode("utf-8")))
    arq.write_text(json.dumps(st, ensure_ascii=False), encoding="utf-8")
    time.sleep(0.5)
    return st


def ultima_mov(carreira):
    """('saida'|'entrada', data, texto) da movimentação mais recente da carreira, ou None."""
    ev = [("saida", d, t) for d, t in (carreira or {}).get("saidas") or []] + [("entrada", d, t) for d, t in (carreira or {}).get("entradas") or []]
    ev = [e for e in ev if e[1]]
    return max(ev, key=lambda e: (e[1], e[0] == "saida")) if ev else None


def item(st, pessoa):
    mov = ultima_mov((pessoa or {}).get("carreira"))
    out = {"s": st.get("situacao"), "c": st.get("condicaoEleitoral"), "d": (st.get("data") or "")[:10] or None,
           "p": st.get("siglaPartido"), "l": st.get("idLegislatura")}
    ds = (st.get("descricaoStatus") or "").strip()
    if ds:
        out["ds"] = " ".join(ds.split())[:200]
    if mov and mov[0] == "saida":
        out["mot"] = mov[2].replace("Afastamento definitivo - ", "").replace("Afastamento sem prazo determinado - ", "").strip()
        out["mot_d"] = mov[1][:10]
        out["definitivo"] = mov[2].startswith("Afastamento definitivo")
    partidos = ((pessoa or {}).get("carreira") or {}).get("partidos") or []
    if partidos:
        out["p_desde"] = partidos[-1][0][:10]
    return out


def main(argv=None):
    a = argparse.ArgumentParser()
    a.add_argument("--federal", required=True); a.add_argument("--perfil", required=True)
    a.add_argument("--cache", required=True); a.add_argument("--saida", required=True)
    a.add_argument("--minutos", type=float, default=20)
    o = a.parse_args(argv)
    F = json.load(open(o.federal, encoding="utf-8"))
    P = json.load(open(o.perfil, encoding="utf-8"))["pessoas"]
    cache = pathlib.Path(o.cache); cache.mkdir(parents=True, exist_ok=True)
    alvo = [d for d in F["deputados"] if not d.get("p_em") and (str(d["id"]) in P or any(int(y) >= 2023 for y in d["anos"]))]
    fim = time.time() + o.minutos * 60
    out, falhas, faltou = {}, [], 0
    for d in alvo:
        cod = str(d["id"])
        if time.time() > fim and not (cache / f"{cod}.json").exists():
            faltou += 1; continue
        try:
            st = baixar(cod, cache)
        except Bloqueio as e:              # 401, 403, 429 ou robots: para a coleta, sem repetir
            falhas.append([cod, str(e)[:120]]); break
        except (urllib.error.URLError, TimeoutError, ValueError) as e:
            falhas.append([cod, str(e)[:120]]); continue
        out[cod] = item(st, P.get(cod))
    res = {"gerado_em": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
           "fonte": "https://dadosabertos.camara.leg.br/api/v2/deputados/{id} (ultimoStatus) e /deputados/{id}/historico (via perfil/camara.json)",
           "em_exercicio_lista_de": next((d["p_em"] for d in F["deputados"] if d.get("p_em")), None),
           "regra": "Só quem tem ficha e não está na lista oficial de deputados em exercício, da legislatura atual. s = situação, "
                    "c = condição eleitoral, d = data do último status, ds = descrição do status, p = partido no último status, "
                    "mot/mot_d = última saída registrada na carreira, quando é a movimentação mais recente.",
           "deputados": out, "consultados": len(alvo), "falhas": falhas, "faltam": faltou}
    with open(o.saida, "w", encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False, separators=(",", ":"))
    print(f"{len(out)} de {len(alvo)} com situação; {len(falhas)} falhas; {faltou} ficaram para a próxima execução")
    return 1 if falhas else 0


if __name__ == "__main__":
    sys.exit(main())
