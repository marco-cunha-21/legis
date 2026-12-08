"""Copia, de forma incremental e auditável, o registro
legislativo que uma câmara publica no SAPL.

## Por que este é o caminho nacional

O censo (300 municípios sorteados) mediu que ~20% das câmaras usam o SAPL do
Interlegis, e os 59 hosts achados seguem todos o padrão
`sapl.<slug>.<uf>.leg.br`. Onde há SAPL, a câmara publica: assinado por ela,
como dado estruturado e de leitura pública (sapl/rules/map_rules.py): quem
estava presente, como cada vereador votou, quem falou e em que ordem, a mesa,
e o link do vídeo. Isso responde "quem é cada um e o que fez" sem inferência:
o voto liga ao vereador por chave estrangeira, não por reconhecimento de nome
ou de voz. Não há tipo 1 possível na ligação.

## O que este módulo garante

Ordem conferida, não suposta. O filtro `o` do SAPL engole erro em
silêncio (`except: return queryset`): se a ordenação não for aplicada, a
página volta em ordem qualquer. Cada página é conferida: ids estritamente
crescentes dentro da página e entre páginas, e a violação levanta.

Recente primeiro, e retomável. Pagina em ordem crescente de id: registro
novo entra no fim, então a página N de hoje é a página N de amanhã, mas lê
da última página para a primeira. A sessão desta semana chega antes da de
2011, e cada volta continua de onde a anterior parou.

Contagem conferida. Ao chegar ao fim, o número de ids distintos guardados
tem de bater com o `total_entries` do servidor. Se não bate (registro apagado
ou renumerado do lado da câmara), o endpoint é marcado `contagem_diverge` e
volta a sincronizar do zero na próxima volta: nunca segue como se estivesse
completo.

Dado pessoal do operador não entra. `VotoParlamentar` e `RegistroVotacao`
trazem `ip` e `user` de quem operou o painel. São removidos antes de qualquer
gravação. Há teste.

Procedência por página. Cada registro guardado leva a URL da página, o
sha256 do corpo e o instante da coleta.

Endpoint ausente não é zero. Versão antiga de SAPL pode não ter um
endpoint; 404 vira `endpoint_ausente` no estado, separado de "zero registros".
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import urllib.parse
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

from legis.sapl import ClienteSapl, ErroSapl, POR_PAGINA

# nome -> (caminho, parâmetros fixos). A ordem é a de prioridade: o que a
# conferência precisa primeiro vem antes, para que um orçamento curto ainda
# produza fato conferível.
ENDPOINTS: dict[str, tuple[str, dict[str, Any]]] = {
    "parlamentares": ("api/parlamentares/parlamentar/", {}),
    "mandatos": ("api/parlamentares/mandato/", {}),
    "sessoes": ("api/sessao/sessaoplenaria/", {}),
    "presenca": ("api/sessao/sessaoplenariapresenca/", {}),
    "presenca_ordem": ("api/sessao/presencaordemdia/", {}),
    "ordem_dia": ("api/sessao/ordemdia/", {}),
    "expediente_materia": ("api/sessao/expedientemateria/", {}),
    "registros_votacao": ("api/sessao/registrovotacao/", {}),
    "votos": ("api/sessao/votoparlamentar/", {}),
    # Ementa: do que trata cada projeto votado. Sem ela a página diz "PL 38/2026
    # aprovado" e não diz o quê (26/10/2026). A cabeça traz as matérias mais
    # recentes, que são as que estão sendo votadas agora.
    "materias": ("api/materia/materialegislativa/", {}),
    "tipos_resultado": ("api/sessao/tiporesultadovotacao/", {}),
    "oradores": ("api/sessao/orador/", {}),
    "oradores_expediente": ("api/sessao/oradorexpediente/", {}),
    "oradores_ordem": ("api/sessao/oradorordemdia/", {}),
    "mesa": ("api/sessao/integrantemesa/", {}),
}

# Dado pessoal de quem operou o painel. Nunca é gravado.
CAMPOS_PESSOAIS = frozenset({"ip", "user"})


class ErroIngestao(ErroSapl):
    pass


def sanitizar(registro: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in registro.items() if k not in CAMPOS_PESSOAIS}


def _agora() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


# --------------------------------------------------------------------------
# acervo em disco
# --------------------------------------------------------------------------

@dataclass
class Acervo:
    """Um diretório por câmara: um .jsonl por endpoint e um estado.json."""

    raiz: Path

    def __post_init__(self):
        self.raiz = Path(self.raiz)
        self.raiz.mkdir(parents=True, exist_ok=True)

    @property
    def _estado_arq(self) -> Path:
        return self.raiz / "estado.json"

    def estado(self) -> dict[str, Any]:
        if self._estado_arq.exists():
            return json.loads(self._estado_arq.read_text(encoding="utf-8"))
        return {}

    def gravar_estado(self, est: dict[str, Any]) -> None:
        tmp = self._estado_arq.with_suffix(".json.parcial")
        tmp.write_text(json.dumps(est, ensure_ascii=False, indent=1),
                       encoding="utf-8")
        tmp.replace(self._estado_arq)

    def anexar(self, nome: str, linhas: Iterable[dict[str, Any]]) -> int:
        n = 0
        with (self.raiz / f"{nome}.jsonl").open("a", encoding="utf-8") as f:
            for l in linhas:
                f.write(json.dumps(l, ensure_ascii=False) + "\n")
                n += 1
        return n

    def registros(self, nome: str) -> dict[int, dict[str, Any]]:
        """id -> versão mais recente do registro (a última linha vence)."""
        arq = self.raiz / f"{nome}.jsonl"
        out: dict[int, dict[str, Any]] = {}
        if not arq.exists():
            return out
        with arq.open(encoding="utf-8") as f:
            for linha in f:
                if not linha.strip():
                    continue
                d = json.loads(linha)
                rid = d["registro"]["id"]
                try:
                    rid = int(rid)
                except (TypeError, ValueError):
                    rid = str(rid)    # Congresso: ids como "2635476-23"
                out[rid] = d
        return out

    def reiniciar(self, nome: str) -> None:
        arq = self.raiz / f"{nome}.jsonl"
        if arq.exists():
            arq.replace(arq.with_suffix(f".jsonl.descartado-{int(dt.datetime.now().timestamp())}"))


# --------------------------------------------------------------------------
# sincronização
# --------------------------------------------------------------------------

def _pagina(cliente: ClienteSapl, caminho: str, params: dict[str, Any],
            pagina: int) -> tuple[dict[str, Any], str, str]:
    p = {**params, "o": "id", "page": pagina, "page_size": POR_PAGINA}
    url = f"{cliente.base}/{caminho}?{urllib.parse.urlencode(p)}"
    d = cliente.get(caminho, **p)
    if isinstance(d, list) and all(isinstance(r, dict) and "id" in r for r in d):
        # SAPL customizado (Campinas, 24/10/2026): o endpoint devolve a tabela
        # inteira numa lista, sem paginação, ignorando `o` e `page`. Uma
        # requisição traz tudo: ordenamos nós e marcamos como lista inteira,
        # para não pedir as "páginas" seguintes (viriam iguais).
        d = {"results": sorted(d, key=lambda r: int(r["id"])),
             "pagination": {"total_entries": len(d), "next_page": None, "page": 1},
             "_lista_inteira": True}
    if isinstance(d, dict) and "results" in d and "pagination" not in d and "count" in d:
        # SAPL antigo: paginação padrão do Django REST (count/next/previous)
        # em vez da StandardPagination do Interlegis. Mesmo dado, outro
        # envelope: normalizado aqui para não perder a câmara inteira.
        d = {"results": d["results"],
             "pagination": {"total_entries": d["count"],
                            "next_page": pagina + 1 if d.get("next") else None,
                            "page": pagina}}
    if not isinstance(d, dict) or "results" not in d or "pagination" not in d:
        raise ErroIngestao(f"formato inesperado em {caminho}: "
                           f"{sorted(d)[:6] if isinstance(d, dict) else type(d).__name__}")
    corpo = json.dumps(d, ensure_ascii=False, sort_keys=True).encode()
    return d, url, hashlib.sha256(corpo).hexdigest()


def sincronizar_endpoint(cliente: ClienteSapl, acervo: Acervo, nome: str,
                         orcamento: int, so_cabeca: bool = False,
                         so_historico: bool = False) -> dict[str, Any]:
    """Recente primeiro, retomável: última página, depois descendo até a 1.

    Em ordem crescente de id a página k é estável: registro novo só entra no
    fim. Então a ordem de leitura pode ser a inversa da de numeração: a
    cabeça (última página, que ainda cresce) primeiro, e o histórico descendo
    página a página nas voltas seguintes. Isso põe a sessão desta semana
    antes da de 2011 sem abrir mão da retomada.

    Primeira volta sem total conhecido: lê a página 1 para aprender o total
    (custo de uma requisição) e salta para a cabeça.

    Fronteira entre páginas vizinhas já lidas é conferida: o último id de k
    tem de ser menor que o primeiro de k+1. Se não for, a câmara apagou ou
    renumerou registros e as páginas deslizaram: o endpoint é marcado e
    recomeça do zero na volta seguinte, em vez de seguir com buraco.
    """
    import math

    caminho, params = ENDPOINTS[nome]
    est_total = acervo.estado()
    est = est_total.get(nome, {})
    if est.get("contagem_diverge"):
        acervo.reiniciar(nome)
        est = {"reiniciado_em": _agora(), "motivo_reinicio": "contagem_diverge"}
    paginas: dict[str, list[int]] = est.get("paginas", {})
    deslizes: list[int] = []
    total = est.get("total_entries")
    gastos = novos = 0

    def ler(k: int) -> dict[str, Any] | None:
        nonlocal gastos, novos, total
        d, url, sha = _pagina(cliente, caminho, params, k)
        gastos += 1
        ids = [int(r["id"]) for r in d["results"]]
        if ids != sorted(set(ids)):
            raise ErroIngestao(
                f"{nome}: ordenação por id NÃO respeitada na página {k} "
                f"(o SAPL ignora `o` inválido sem avisar). Parado sem gravar.")
        coleta = _agora()
        novos += acervo.anexar(nome, (
            {"registro": sanitizar(r), "fonte": url, "sha256_pagina": sha,
             "coletado_em": coleta} for r in d["results"]))
        if ids:
            antes = paginas.get(str(k))
            if antes is not None and antes[0] != ids[0]:
                # Releitura de página já lida: registro novo só muda o último
                # id da última página. Se o primeiro mudou, as páginas
                # deslizaram: a câmara apagou ou renumerou algo antes daqui.
                # A contagem não pega isso sozinha: uma exclusão deixa um
                # registro velho guardado e um registro escorregado faltando,
                # e os dois se compensam no total. O teste pegou exatamente esse
                # caso.
                deslizes.append(k)
            paginas[str(k)] = [ids[0], ids[-1]]
        total = d["pagination"].get("total_entries", total)
        return d

    try:
        # 1. cabeça: da última página conhecida (relendo a anterior, que pode
        #    ter sido editada) até o fim
        lista_inteira = False
        if total is None or est.get("lista_inteira"):
            d = ler(1)
            lista_inteira = bool(d.get("_lista_inteira"))
            ultima = max(1, math.ceil((total or 0) / POR_PAGINA))
            k = ultima if ultima > 1 and not lista_inteira else None
            if lista_inteira:
                # todas as "páginas" vieram nesta requisição
                ids = sorted(int(r["id"]) for r in d["results"])
                paginas.clear()
                for i in range(0, max(1, len(ids)), POR_PAGINA):
                    fatia = ids[i:i + POR_PAGINA]
                    if fatia:
                        paginas[str(i // POR_PAGINA + 1)] = [fatia[0], fatia[-1]]
                est["lista_inteira"] = True
        elif so_historico:
            # a cabeça acabou de ser lida nesta mesma volta: não pagar de novo
            k = None
        else:
            ultima = max(1, math.ceil(total / POR_PAGINA))
            k = max(1, ultima - 1)
        while k is not None and gastos < orcamento:
            d = ler(k)
            prox = d["pagination"].get("next_page")
            k = int(prox) if prox else None
        ultima = max(1, math.ceil((total or 0) / POR_PAGINA))
        # 2. histórico: descendo, só o que falta (não na passada da cabeça)
        for k in range(ultima - 1, 0, -1):
            if so_cabeca or lista_inteira or gastos >= orcamento:
                break
            if str(k) not in paginas:
                ler(k)
    except ErroSapl as e:
        if "HTTP 404" in str(e) and gastos <= 1:
            est.update({"endpoint_ausente": True, "verificado_em": _agora()})
            est_total[nome] = est
            acervo.gravar_estado(est_total)
            return {"endpoint": nome, "endpoint_ausente": True, "requisicoes": gastos + 1}
        raise

    # 3. fronteiras entre páginas vizinhas já lidas
    deslizou = bool(deslizes) or any(
        str(k + 1) in paginas and paginas[str(k)][1] >= paginas[str(k + 1)][0]
        for k in (int(x) for x in paginas))
    ultima = max(1, math.ceil((total or 0) / POR_PAGINA))
    todas = all(str(k) in paginas for k in range(1, ultima + 1)) or (total == 0)
    guardados = len(acervo.registros(nome))
    est.update({"paginas": paginas, "total_entries": total, "atualizado_em": _agora()})
    est.pop("endpoint_ausente", None)
    if deslizou or (todas and guardados != total):
        est.update({"completo": False, "contagem_diverge": True, "guardados": guardados,
                    "motivo": "páginas deslizaram" if deslizou else "contagem não bate"})
    else:
        est.update({"completo": todas, "contagem_diverge": False, "guardados": guardados})
    est_total[nome] = est
    acervo.gravar_estado(est_total)
    return {"endpoint": nome, "requisicoes": gastos, "linhas_gravadas": novos,
            "total_servidor": total, "chegou_ao_fim": todas,
            "contagem_diverge": est["contagem_diverge"]}


CABECA_POR_ENDPOINT = 3


def sincronizar_camara(cliente: ClienteSapl, acervo: Acervo,
                       orcamento: int) -> dict[str, Any]:
    """Duas passadas: a cabeça de todos os endpoints, depois o histórico.

    Até 22/10/2026 era uma passada só, endpoint por endpoint, cada um com
    tudo o que sobrava do orçamento. Na 1ª rodada nacional isso gastou as 40
    requisições de cada câmara descendo o histórico de presença de 2011:
    nenhuma câmara chegou a `registros_votacao`, que é o que a página mostra.
    Com 1 requisição por minuto por câmara (Crawl-delay 60), a ordem das
    requisições é o produto.

    Passada 1: até CABECA_POR_ENDPOINT requisições por endpoint, só a cabeça
    (o mais recente). Passada 2: o que sobrar vai para o histórico, na ordem
    de prioridade. Endpoint já completo gasta 2 requisições (relê a última
    página e a anterior). Um erro num endpoint não derruba os outros.
    """
    rel: dict[str, Any] = {"endpoints": [], "erros": {}, "requisicoes": 0}
    restante = orcamento
    completos: set[str] = set()
    com_erro: set[str] = set()

    def passo(nome: str, teto: int, so_cabeca: bool) -> None:
        nonlocal restante
        try:
            r = sincronizar_endpoint(cliente, acervo, nome, teto, so_cabeca=so_cabeca,
                                     so_historico=not so_cabeca)
            r["passada"] = "cabeca" if so_cabeca else "historico"
            rel["endpoints"].append(r)
            restante -= r["requisicoes"]
            rel["requisicoes"] += r["requisicoes"]
            if r.get("chegou_ao_fim") or r.get("endpoint_ausente"):
                completos.add(nome)
        except ErroSapl as e:
            rel["erros"][nome] = str(e)[:300]
            com_erro.add(nome)
            restante -= 1
            rel["requisicoes"] += 1

    for nome in ENDPOINTS:
        if restante <= 0:
            rel["orcamento_esgotado_em"] = nome
            return rel
        passo(nome, min(restante, CABECA_POR_ENDPOINT), so_cabeca=True)
    for nome in ENDPOINTS:
        if nome in completos or nome in com_erro:
            continue
        if restante <= 0:
            rel["orcamento_esgotado_em"] = nome
            break
        passo(nome, restante, so_cabeca=False)
    return rel
