#!/usr/bin/env python3
"""Id do deputado estadual no portal e ligação a partir do id que a assembleia publica.

O portal não guarda id no estadual.json: a ficha usa `<uf>-<slug(nome)>`, com `norm` e `slug` iguais aos daqui.
Os coletores ligam a pessoa pelo id oficial da casa (último trecho do link `u` do perfil, ou o id da API) e só no fim
traduzem para o id do portal com `mapa()`. Assim um coletor nunca casa por nome: quem não tem link oficial no
cadastro fica sem ligação, e a integração conta isso.

Uso: cadastro_estadual.py <estadual.json> [UF]  -> imprime o mapa id oficial -> id do portal
"""
from __future__ import annotations

import argparse
import json, re, sys, unicodedata, urllib.parse
from pathlib import Path


def norm(s: str) -> str:
    """O mesmo `norm` do portal: NFD, sem acento (U+0300 a U+036F), minúsculas, o resto vira espaço."""
    s = unicodedata.normalize("NFD", str(s or ""))
    s = "".join(ch for ch in s if not ("̀" <= ch <= "ͯ"))
    return re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()


def id_portal(uf: str, nome: str) -> str:
    return f"{uf.lower()}-{norm(nome).replace(' ', '-')}"


def id_oficial(u: str | None) -> str | None:
    """Id da casa no link do perfil: o último trecho numérico do caminho (RJ .../PerfilDeputado/990599?Legislatura=20 -> 990599,
    MT .../deputados/990597/perfil -> 990597, MG .../deputados/990587?formato=json -> 990587); sem número, o último trecho
    (SC .../fulano-exemplo). Da consulta (?...) só entra um parâmetro de id (SE ?id=990582); em RJ a consulta é a
    legislatura, igual para todos, e não entra."""
    if not u:
        return None
    sp = urllib.parse.urlsplit(u)
    q = urllib.parse.parse_qs(sp.query)
    for chave in ("id", "idParlamentar", "codigo", "cod"):                # SE: .../parlamentar.aspx?id=990582
        if q.get(chave) and q[chave][0].isdigit():
            return q[chave][0]
    partes = [p for p in sp.path.split("/") if p]
    if not partes:
        return None
    nums = [p for p in partes if p.isdigit()]
    return nums[-1] if nums else partes[-1]


def mapa(estadual: dict, uf: str | None = None) -> dict:
    """{uf: {"oficial": {id oficial: id do portal}, "repetidos": [...], "sem_link": [...], "portal": [ids]}}.
    Id oficial que aparece em dois deputados da mesma casa não liga ninguém (vai para "repetidos")."""
    out: dict = {}
    for x in estadual.get("deputados", []):
        if uf and x.get("uf") != uf:
            continue
        m = out.setdefault(x["uf"], {"oficial": {}, "repetidos": [], "sem_link": [], "portal": []})
        pid = id_portal(x["uf"], x.get("n", ""))
        m["portal"].append(pid)
        o = id_oficial(x.get("u"))
        if not o:
            m["sem_link"].append(pid); continue
        if o in m["oficial"] or o in m["repetidos"]:
            if o in m["oficial"]:
                m["oficial"].pop(o)
            if o not in m["repetidos"]:
                m["repetidos"].append(o)
            continue
        m["oficial"][o] = pid
    return out


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("estadual", help="estadual.json do portal")
    ap.add_argument("uf", nargs="?", help="só esta UF")
    a = ap.parse_args()
    j = json.loads(Path(a.estadual).read_text(encoding="utf-8"))
    print(json.dumps(mapa(j, a.uf), ensure_ascii=False, indent=1))
