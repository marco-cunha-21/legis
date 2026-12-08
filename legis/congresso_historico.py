"""Baixa os arquivos anuais de votações da Câmara dos Deputados desde 1935.

A API v2 entrega votação por votação; para décadas isso são dezenas de milhares
de pedidos. A própria Câmara publica o mesmo conteúdo em arquivos anuais, em
https://dadosabertos.camara.leg.br/arquivos/<tipo>/json/<tipo>-<ano>.json.
Um pedido por ano e por tipo. É o caminho educado e o completo.

Cobertura, conferida em 04/11/2026 pedindo cada ano de 1934 a 2026:

| tipo | anos com arquivo |
|---|---|
| votacoes (todas as votações, de todos os órgãos) | 1935 a 2026, esparso antes de 1988 |
| votacoesVotos (voto de cada deputado) | 2001 a 2026 |
| votacoesOrientacoes (orientação de cada bancada) | 2003 a 2026 |
| votacoesObjetos / votacoesProposicoes (o que se votou, com ementa) | 2001 em diante |

Ano sem arquivo (404) fica registrado como `ausente` no manifesto e não é
pedido de novo, exceto o ano corrente e o anterior, que a Câmara ainda
atualiza. Cada arquivo baixado leva sha256, tamanho, número de registros e a
hora: é a procedência.

Os arquivos ficam em dados/congresso/camara/historico/ (fora do git; qualquer
ambiente os baixa de novo em minutos). O manifesto e o resumo por ano são
versionados.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import time
import urllib.error
import http.client
import urllib.request
from pathlib import Path
from typing import Any, Callable

from legis import rede
from legis.sapl import AGENTE

BASE = "https://dadosabertos.camara.leg.br/arquivos"
TIPOS: dict[str, int] = {"votacoes": 1934, "votacoesVotos": 2001, "votacoesOrientacoes": 2003,
                         "votacoesObjetos": 2001, "votacoesProposicoes": 2001}
PAUSA_S = 2.0


def url(tipo: str, ano: int) -> str:
    return f"{BASE}/{tipo}/json/{tipo}-{ano}.json"


def _abrir_padrao(u: str) -> tuple[int, bytes]:
    """(status, corpo). robots.txt conferido antes; 401, 403 e 429 param o host e levantam rede.Bloqueio."""
    rede.conferir(u)
    req = urllib.request.Request(u, headers={"User-Agent": AGENTE, "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=300) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        if e.code in (401, 403, 429):
            raise rede.parar(u, e.code, e.headers) from None
        return e.code, b""
    except (urllib.error.URLError, OSError, http.client.HTTPException) as e:
        # conexão derrubada no meio é rotina nesse servidor: vira erro da
        # volta, o arquivo fica para a próxima. IncompleteRead (arquivo de
        # 70 MB cortado aos 65, 06/11) é HTTPException, não OSError.
        return 0, str(e)[:80].encode()


def _agora() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def precisa(entrada: dict | None, ano: int, hoje: dt.date) -> bool:
    """Ano fechado já baixado (ou sabidamente ausente) não se pede de novo."""
    if entrada is None:
        return True
    if ano >= hoje.year - 1:
        # a Câmara ainda mexe nestes: renova uma vez por dia
        return entrada.get("verificado_em", "")[:10] < hoje.isoformat()
    return False


def baixar(raiz: Path, anos: dict[str, range] | None = None, hoje: dt.date | None = None,
           abrir: Callable[[str], tuple[int, bytes]] = _abrir_padrao,
           dormir: Callable[[float], None] = time.sleep,
           prazo: float | None = None, relogio: Callable[[], float] = time.monotonic) -> dict[str, Any]:
    """Baixa o que falta e devolve o relatório da volta. Retomável."""
    hoje = hoje or dt.date.today()
    raiz.mkdir(parents=True, exist_ok=True)
    man_arq = raiz / "manifesto.json"
    man = json.loads(man_arq.read_text(encoding="utf-8")) if man_arq.exists() else {}
    anos = anos or {t: range(a, hoje.year + 1) for t, a in TIPOS.items()}
    rel: dict[str, Any] = {"baixados": 0, "ausentes": 0, "ja_tinha": 0, "erros": []}
    # mais novo primeiro: se o prazo acabar, o que falta é o passado distante
    pedidos = sorted(((t, a) for t, r in anos.items() for a in r), key=lambda x: (-x[1], x[0]))
    for tipo, ano in pedidos:
        chave = f"{tipo}-{ano}"
        if not precisa(man.get(chave), ano, hoje):
            rel["ja_tinha"] += 1
            continue
        if prazo is not None and relogio() >= prazo:
            rel["parou_por_prazo"] = True
            break
        u = url(tipo, ano)
        status, corpo = abrir(u)
        dormir(PAUSA_S)
        if status == 404:
            man[chave] = {"url": u, "ausente": True, "verificado_em": _agora()}
            rel["ausentes"] += 1
        elif status != 200 or not corpo.lstrip().startswith(b"{"):
            # resposta que não é o JSON esperado não vira dado
            rel["erros"].append({"arquivo": chave, "status": status, "inicio": corpo[:80].decode("utf-8", "replace")})
            continue
        else:
            try:
                n = len(json.loads(corpo)["dados"])
            except (ValueError, KeyError) as e:
                rel["erros"].append({"arquivo": chave, "status": status, "erro": str(e)[:120]})
                continue
            destino = raiz / f"{chave}.json"
            tmp = destino.with_suffix(".json.parcial")
            tmp.write_bytes(corpo)
            tmp.replace(destino)
            man[chave] = {"url": u, "arquivo": destino.name, "bytes": len(corpo),
                          "sha256": hashlib.sha256(corpo).hexdigest(), "registros": n,
                          "baixado_em": _agora(), "verificado_em": _agora()}
            rel["baixados"] += 1
        tmp = man_arq.with_suffix(".json.parcial")
        tmp.write_text(json.dumps(dict(sorted(man.items())), ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(man_arq)
    return rel


def resumo_por_ano(raiz: Path) -> dict[str, Any]:
    """Contagem por ano a partir dos arquivos baixados: o que o site vai mostrar."""
    man = json.loads((raiz / "manifesto.json").read_text(encoding="utf-8"))
    anos: dict[int, dict[str, Any]] = {}
    for chave, e in man.items():
        if e.get("ausente"):
            continue
        tipo, ano = chave.rsplit("-", 1)
        a = anos.setdefault(int(ano), {})
        if tipo == "votacoes":
            dados = json.loads((raiz / e["arquivo"]).read_text(encoding="utf-8"))["dados"]
            plen = [v for v in dados if v.get("siglaOrgao") == "PLEN"]
            a["votacoes"] = len(dados)
            a["votacoes_plenario"] = len(plen)
            a["plenario_com_placar"] = sum(1 for v in plen if (v.get("votosSim") or 0) + (v.get("votosNao") or 0) > 0)
        elif tipo == "votacoesVotos":
            a["votos_individuais"] = e["registros"]
        elif tipo == "votacoesOrientacoes":
            a["orientacoes"] = e["registros"]
    return {"fonte": BASE, "anos": {str(k): v for k, v in sorted(anos.items())},
            "total": {k: sum(v.get(k, 0) for v in anos.values())
                      for k in ("votacoes", "votacoes_plenario", "plenario_com_placar",
                                "votos_individuais", "orientacoes")}}


# ---------------------------------------------------------------------------
# Arquivos anuais -> acervo no mesmo formato da API (legis/congresso.py)
# ---------------------------------------------------------------------------

def _carregar(raiz: Path, tipo: str, anos) -> list[dict]:
    out = []
    for a in anos:
        p = raiz / f"{tipo}-{a}.json"
        if p.exists():
            out += json.loads(p.read_text(encoding="utf-8"))["dados"]
    return out


def _prop(x: dict) -> dict:
    p = x.get("proposicao_") or {}
    return {"id": p.get("id"), "siglaTipo": p.get("siglaTipo"), "numero": p.get("numero"),
            "ano": p.get("ano"), "ementa": p.get("ementa")}


def para_acervo(raiz: Path, acervo, ate: str = "2023-02-01", desde: int = 2001) -> dict[str, int]:
    """Votações do plenário anteriores a `ate`, com votos, orientações e o que
    se votou, gravadas como `cd_votacoes`/`cd_votos`/`cd_votacao_detalhe`.

    `ate` é o início do acervo da legislatura atual (lido pela API): o que vem
    depois já está lá e não se duplica. Antes de 2001 não há voto individual
    publicado; as votações ainda entram, e a conferência as marca como sem
    base para conferir.

    Placar: a conferência lê o placar da descrição oficial. Em parte das
    votações antigas a descrição é só "Aprovado."; nelas usa-se o placar
    estruturado do próprio arquivo (votosSim/votosNao), marcado como tal.
    """
    import datetime as _dt
    anos = range(min(desde, 1934), _dt.date.today().year + 1)
    vots = {v["id"]: v for v in _carregar(raiz, "votacoes", anos)
            if v.get("siglaOrgao") == "PLEN" and (v.get("data") or "") < ate}
    fonte = lambda tipo, a: f"{BASE}/{tipo}/json/{tipo}-{a}.json"  # noqa: E731
    ja = acervo.registros("cd_votacoes")
    novas = []
    for vid, v in vots.items():
        if vid in ja:
            continue
        reg = {k: v.get(k) for k in ("id", "data", "dataHoraRegistro", "siglaOrgao", "idOrgao",
                                     "descricao", "aprovacao")}
        sim, nao = v.get("votosSim") or 0, v.get("votosNao") or 0
        if sim + nao > 0:
            reg["placar_estruturado"] = {"sim": sim, "nao": nao,
                                         "total": sim + nao + (v.get("votosOutros") or 0)}
        novas.append({"registro": reg, "fonte": fonte("votacoes", (v.get("data") or "0000")[:4]),
                      "coletado_em": _agora()})
    acervo.anexar("cd_votacoes", novas)

    votos: dict[str, list] = {}
    for x in _carregar(raiz, "votacoesVotos", anos):
        if x.get("idVotacao") in vots:
            votos.setdefault(x["idVotacao"], []).append(x)
    orient: dict[str, list] = {}
    for x in _carregar(raiz, "votacoesOrientacoes", anos):
        if x.get("idVotacao") in vots:
            orient.setdefault(x["idVotacao"], []).append(
                {"bancada": x.get("siglaBancada"), "tipo": None, "orientacao": x.get("orientacao")})
    objetos: dict[str, list] = {}
    for x in _carregar(raiz, "votacoesObjetos", anos):
        if x.get("idVotacao") in vots:
            objetos.setdefault(x["idVotacao"], []).append(_prop(x))
    afetadas: dict[str, list] = {}
    for x in _carregar(raiz, "votacoesProposicoes", anos):
        if x.get("idVotacao") in vots:
            afetadas.setdefault(x["idVotacao"], []).append(_prop(x))

    det_ja = acervo.registros("cd_votacao_detalhe")
    votos_ja = {str(k).split(":")[0] for k in acervo.registros("cd_votos")}
    n_votos = n_det = 0
    for vid in vots:
        ano = (vots[vid].get("data") or "0000")[:4]
        if vid not in votos_ja and votos.get(vid):
            linhas = [{"registro": {"id": f"{vid}:{(x.get('deputado_') or {}).get('id')}", "votacao": vid,
                                    "deputado": (x.get("deputado_") or {}).get("id"),
                                    "nome": (x.get("deputado_") or {}).get("nome"),
                                    "partido": (x.get("deputado_") or {}).get("siglaPartido"),
                                    "uf": (x.get("deputado_") or {}).get("siglaUf"),
                                    "voto": x.get("voto"), "registrado_em": x.get("dataHoraVoto")},
                       "fonte": fonte("votacoesVotos", ano), "coletado_em": _agora()} for x in votos[vid]]
            n_votos += acervo.anexar("cd_votos", linhas)
        if vid not in det_ja:
            det = {"id": vid, "n_votos": len(votos.get(vid) or []), "objetos": objetos.get(vid) or [],
                   "afetadas": afetadas.get(vid) or [], "abertura": None, "proposicao_citada": None,
                   "evento": vots[vid].get("idEvento"), "orientacoes": orient.get(vid) or [],
                   "sem_detalhe": False, "de_arquivo_anual": True}
            acervo.anexar("cd_votacao_detalhe", [{"registro": det, "fonte": fonte("votacoes", ano),
                                                  "coletado_em": _agora()}])
            n_det += 1
    return {"votacoes_plenario": len(vots), "votacoes_novas": len(novas),
            "votos_novos": n_votos, "detalhes_novos": n_det}
