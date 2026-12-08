"""Monta o vocabulário de uma sessão a partir do que a Casa publicou antes dela.

Por que existe. No benchmark do Senado, a lista com os 81 senadores
(`hotwords`) pulou janelas inteiras de fala e não melhorou nomes; e os erros de
nome mais frequentes nem eram de senador: "ESCS" saiu "escis" 12 vezes e
"FEPECS" saiu "fepex" 9, numa sessão especial que existia justamente para
homenagear essas duas instituições. O nome estava escrito na convocação.

A ideia: em vez da lista inteira da Casa, a lista da sessão, tirada do que a
própria Casa publicou antes de ela começar:

  - quem se inscreveu para falar (só inscrição anterior ao horário da sessão:
    inscrição feita durante a sessão pode ter sido lançada a partir da própria
    taquigrafia, que é a referência do benchmark, e isso seria vazamento);
  - a finalidade da sessão e a pauta (identificação e ementa de cada matéria),
    de onde saem siglas e nomes próprios.

No Senado isso é `/dadosabertos/plenario/encontro/{codigo}`. Nas câmaras
municipais o equivalente é a pauta e a lista de oradores do SAPL.

Este módulo só monta a lista. Se ela reduz erro é pergunta do benchmark
(configuração `hotwords-pauta`), não daqui.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Iterable

# Palavras em maiúsculas que aparecem na pauta e não são sigla de ninguém.
_NAO_SIGLA = {
    "PROJETO", "LEI", "PROPOSTA", "EMENDA", "CONSTITUICAO", "CONSTITUIÇÃO", "COMPLEMENTAR",
    "REQUERIMENTO", "DECRETO", "LEGISLATIVO", "RESOLUCAO", "RESOLUÇÃO", "MEDIDA", "PROVISORIA",
    "PROVISÓRIA", "DE", "DO", "DA", "DOS", "DAS", "NO", "NA", "AO", "OFICIO", "OFÍCIO", "MENSAGEM",
    "PARECER", "VETO", "REQ", "PL", "PLP", "PEC", "PDL", "PRS", "MPV", "MSF", "OFS", "CDIR", "SF",
    "CD", "CN", "II", "III", "IV", "VI", "VII", "VIII", "IX", "XI", "XII", "SUBSTITUTIVO", "TURNO",
}
_SIGLA = re.compile(r"\b[A-ZÁÉÍÓÚÂÊÔÃÕÇ]{3,8}\b")


def ler(caminho: Path) -> dict[str, Any]:
    d = json.loads(caminho.read_text(encoding="utf-8"))
    return ((d.get("ServicoPlenario") or {}).get("encontros") or {}).get("encontro", [{}])[0]


def _lista(x: Any) -> list:
    if x is None:
        return []
    return x if isinstance(x, list) else [x]


def inscritos(encontro: dict[str, Any]) -> list[dict[str, str]]:
    """Parlamentares inscritos para falar antes do horário previsto da sessão."""
    inicio = (encontro.get("dataPrevista") or "")[:19]
    out, vistos = [], set()
    for o in _lista((encontro.get("oradores") or {}).get("orador")):
        p = o.get("parlamentarInscricao") or {}
        cod = o.get("codParlamentarInscricao") or p.get("codigo")
        quando = (o.get("dthInclusao") or "")[:19]
        if not cod or (o.get("cancelado") == "S") or not quando or (inicio and quando >= inicio):
            continue
        if cod in vistos:
            continue
        vistos.add(cod)
        out.append({"codigo": str(cod), "nome": p.get("nome") or ""})
    return out


def termos(encontro: dict[str, Any], maximo: int = 12) -> list[str]:
    """Siglas da finalidade e da pauta, na ordem em que aparecem (as da finalidade primeiro)."""
    textos = [encontro.get("finalidade") or "", encontro.get("informacao") or ""]
    for it in _lista((encontro.get("itensPauta") or {}).get("itemPauta")):
        textos += [it.get("ementa") or "", it.get("identificacao") or ""]
    vistos, out = set(), []
    for t in textos:
        for s in _SIGLA.findall(t):
            if s in _NAO_SIGLA or s in vistos:
                continue
            vistos.add(s)
            out.append(s)
    return out[:maximo]


def ids_do_cadastro(cad: Any, pessoas: Iterable[dict[str, str]], data: str) -> list[str]:
    """Código oficial do parlamentar -> id do cadastro (pela procedência), senão pelo nome."""
    por_codigo = {}
    for v in cad:
        for f in ((getattr(v, "fontes", None) or {}).get("nome_parlamentar") or []):
            det = f.get("detalhe") if isinstance(f, dict) else getattr(f, "detalhe", None)
            m = re.search(r"CodigoParlamentar (\d+)", det or "")
            if m:
                por_codigo[m.group(1)] = v.id
    out = []
    for p in pessoas:
        vid = por_codigo.get(p["codigo"])
        if vid is None and p.get("nome"):
            r = cad.resolver_falante(p["nome"], data)
            vid = r[0] if r else None
        if vid and vid not in out:
            out.append(vid)
    return out
