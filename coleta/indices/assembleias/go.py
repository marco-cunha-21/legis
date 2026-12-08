#!/usr/bin/env python3
"""Sondagem da ALEGO (GO): procura fonte de presença, votos e autoria. Não coleta índice.

Só biblioteca padrão.

    python3 coleta/indices/assembleias/go.py --minutos 5

Em 12/11/2026 nada foi lido: a rede de coleta não alcançou os hosts e o robots.txt de portal.al.go.leg.br barrou
a leitura automática. A busca só trouxe PDFs de processos (alegodigital.al.go.leg.br, 2017-2024) e reportagem com
"ranking da ausência" (Jornal Opção), sinal de que a frequência é publicada ou foi obtida. Não há fonte verificada
e não há coletor.

A sondagem, por host: lê o robots.txt para o nosso agente (e para se ele proibir), abre a página inicial e as
páginas candidatas que o robots permitir, e registra só links cujo texto ou endereço fale de dados abertos,
transparência, API, votação, presença/frequência, proposições ou sessões. Resultado em
dados/indices/assembleias/al-go-sondagem.json, para escolher a fonte e escrever o coletor.
"""
from __future__ import annotations

import html as _html
import json
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import urllib.robotparser
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from coleta.indices.assembleias.paginas import *  # noqa: E402,F403  (cliente, texto, cadastro e saída comuns)

CASA, UF = "al-go", "GO"
ALVOS = {
    "portal.al.go.leg.br": ["/", "/transparencia", "/deputados/em-exercicio"],
    "al.go.leg.br": ["/"],
    "transparencia.al.go.leg.br": ["/"],
    "alegodigital.al.go.leg.br": ["/"],
}
INDICES = ("sondagem",)
_RE_INTERESSE = re.compile(r"(?i)dados.?abertos|transpar|\bapi\b|webservice|vota[cç]|presen[cç]a|frequ[eê]ncia|"
                           r"proposi|sess[õo]es|plen[áa]rio|deputad")


def links_de_interesse(html_, base):
    out = []
    for href, txt in re.findall(r'(?is)<a\b[^>]*href="([^"#]+)"[^>]*>(.*?)</a>', html_):
        t = texto(txt)[:120]
        if _RE_INTERESSE.search(href) or _RE_INTERESSE.search(t):
            out.append({"texto": t, "url": urllib.parse.urljoin(base, _html.unescape(href))})
    return list({x["url"]: x for x in out}.values())[:200]


def sondar(alvos, prazo, cache, abrir=abrir_padrao, dormir=time.sleep):
    res = {}
    for host, caminhos in alvos.items():
        c = Cliente(host, Path(cache) / host, prazo, abrir=abrir, dormir=dormir)
        r = {"host": host}
        try:
            c.iniciar()
            r["robots"] = c.robots_estado
            r["crawl_delay_s"] = c.intervalo_s
            for cam in caminhos:
                u = f"https://{host}{cam}"
                p = {"robots_permite": c.pode(u)}
                if p["robots_permite"]:
                    try:
                        corpo = c.get(u, "text/html", fresco=True)
                        p["bytes"] = len(corpo)
                        p["links"] = links_de_interesse(decodificar(corpo), u)
                    except ErroFonte as e:
                        p["erro"] = str(e)[:300]
                r[cam] = p
        except PrazoEsgotado as e:
            r["incompleto"] = str(e)
            res[host] = r
            break
        except (Bloqueio, ErroFonte) as e:
            r["erro"] = f"{agora()}: {e}"[:300]
        res[host] = r
    return res


def main(argv=None):
    args = argumentos(__doc__.splitlines()[0], INDICES).parse_args(argv)
    cache = Path(args.cache) if args.cache else RAIZ / "dados" / "indices" / "assembleias" / "cache" / UF.lower()
    out = {"casa": CASA, "gerado_em": agora(), "agente": AGENTE, "hosts": sondar(ALVOS, Prazo(args.minutos), cache)}
    gravar_json(RAIZ / "dados" / "indices" / "assembleias" / f"{CASA}-sondagem.json", out)
    print(json.dumps({h: {k: v for k, v in r.items() if k in ("robots", "erro", "incompleto")} for h, r in out["hosts"].items()},
                     ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
