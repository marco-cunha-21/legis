"""Sincroniza e confere votações nominais e pronunciamentos do Senado Federal.

A mesma régua da Câmara e das câmaras municipais: voto individual só vira fato
se a soma fecha com o placar oficial.

  - Votação aberta: a lista de votos (`/dadosabertos/votacao`) não traz o
    placar. O placar oficial vem do resultado do plenário do dia
    (`/dadosabertos/plenario/resultado/AAAAMMDD`), item a item, e do informe
    legislativo da própria votação. Os votos Sim e Não contados um a um têm de
    reproduzir um placar oficial da mesma matéria no mesmo dia.
  - Votação secreta (autoridades): o voto de cada senador não é guardado nem
    mostrado. Guarda-se só quantos votaram; a conferência é Sim + Não +
    Abstenção do total oficial = número de senadores que votaram.

robots.txt: em legis.senado.leg.br ele responde 403 a qualquer cliente (inclusive
navegador). A RFC 9309 (seção 2.3.1.3) trata robots.txt indisponível por erro
4xx como ausência de regra; o `urllib.robotparser`, por convenção antiga, trata
401/403 como "tudo proibido", e é essa a regra do resto do projeto. Aqui a
exceção é explícita e estreita: vale só para este host e só para o caminho
/dadosabertos/, que o Senado publica justamente para consumo automatizado,
com documentação. Ritmo: 1 pedido por segundo no máximo.

Este host recusa (403) pedidos que saem de faixas de IP de provedor de nuvem:
o conector precisa rodar de uma máquina com IP comum.
"""
from __future__ import annotations

import datetime as dt
import re
import urllib.robotparser
from collections import Counter
from dataclasses import dataclass
from typing import Any, Iterable

from legis.sapl import ClienteSapl, ErroSapl, ProibidoPorRobots
from legis.sapl_ingestao import Acervo

BASE_SENADO = "https://legis.senado.leg.br"
ESPERA_S = 1.0
TENTATIVAS_S = (5.0, 30.0)
MAX_ERROS_AMOSTRA = 10
_PLACAR = re.compile(r"Sim:\s*(\d+)\s*;?\s*N[ãa]o:\s*(\d+)(?:\s*;?\s*Absten[çc][ãa]o:\s*(\d+))?", re.I)


@dataclass
class ClienteSenado(ClienteSapl):
    """ClienteSapl com a única diferença do robots.txt descrita no módulo."""

    def _carregar_robots(self) -> urllib.robotparser.RobotFileParser:
        if self._robots is not None:
            return self._robots
        url = f"{self.base}/robots.txt"
        status, corpo = self._baixar(url)
        rp = urllib.robotparser.RobotFileParser(url)
        if status == 200:
            rp.parse(corpo.decode("utf-8", errors="replace").splitlines())
        elif 400 <= status < 500:
            # RFC 9309 2.3.1.3: indisponível → sem regra. Só /dadosabertos/ (ver get).
            rp.allow_all = True
            self.robots_indisponivel = status
        else:
            raise ErroSapl(f"robots.txt respondeu {status}: não sei as regras")
        self._robots = rp
        return rp

    def get(self, caminho: str, **params: Any) -> dict[str, Any]:
        if not caminho.lstrip("/").startswith("dadosabertos/"):
            raise ProibidoPorRobots(f"fora de /dadosabertos/: {caminho}")
        return super().get(caminho, **params)


def cliente_senado(**kw) -> ClienteSenado:
    return ClienteSenado(BASE_SENADO, espera_minima_s=ESPERA_S, **kw)


def _get(cli: ClienteSapl, caminho: str, rel: Counter, **params) -> Any:
    for i in range(len(TENTATIVAS_S) + 1):
        try:
            return cli.get(caminho, **params)
        except ProibidoPorRobots:
            raise
        except ErroSapl as e:
            m = str(e)
            transit = m.startswith("sem resposta") or bool(re.match(r"HTTP (429|5\d\d)", m))
            if not transit or i == len(TENTATIVAS_S):
                raise
            rel["retentativas"] += 1
            cli.dormir(TENTATIVAS_S[i])
    raise AssertionError


def _lista(x: Any) -> list:
    if x is None:
        return []
    return x if isinstance(x, list) else [x]


def _textos(x: Any) -> Iterable[str]:
    if isinstance(x, str):
        yield x
    elif isinstance(x, dict):
        for v in x.values():
            yield from _textos(v)
    elif isinstance(x, list):
        for v in x:
            yield from _textos(v)


def placares(texto: str) -> list[list[int | None]]:
    return [[int(a), int(b), int(c) if c else None] for a, b, c in _PLACAR.findall(texto or "")]


def _envelope(registro: dict, fonte: str) -> dict:
    return {"registro": registro, "fonte": fonte, "sha256_pagina": "",
            "coletado_em": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")}


def _erro(rel: dict, onde: str, e: Exception) -> None:
    rel["com_erro"] = rel.get("com_erro", 0) + 1
    a = rel.setdefault("erros_amostra", [])
    if len(a) < MAX_ERROS_AMOSTRA:
        a.append({"onde": onde, "erro": str(e)[:240]})


def janelas_anuais(inicio: dt.date, fim: dt.date):
    b = fim
    while b >= inicio:
        a = max(inicio, b - dt.timedelta(days=364))
        yield a, b
        b = a - dt.timedelta(days=1)


def registro_votacao(v: dict) -> dict:
    secreta = (v.get("votacaoSecreta") or "").upper() == "S"
    votos = v.get("votos") or []
    reg = {"id": v.get("codigoSessaoVotacao"), "data": v.get("dataSessao"),
           "sessao": v.get("codigoSessao"), "materia": str(v.get("codigoMateria") or ""),
           "identificacao": v.get("identificacao"), "descricao": v.get("descricaoVotacao"),
           "ementa": v.get("ementa"), "resultado": v.get("resultadoVotacao"),
           "secreta": secreta,
           "totais": {"sim": v.get("totalVotosSim"), "nao": v.get("totalVotosNao"),
                      "abstencao": v.get("totalVotosAbstencao")},
           "informe": placares((v.get("informeLegislativo") or {}).get("texto") or "")}
    if secreta:
        # voto secreto: nada individual sai daqui, nem o "Votou" por nome
        reg["n_votou"] = sum(1 for x in votos if x.get("siglaVotoParlamentar") == "Votou")
        reg["votos"] = None
    else:
        reg["votos"] = [{"parlamentar": x.get("codigoParlamentar"), "nome": x.get("nomeParlamentar"),
                         "partido": x.get("siglaPartidoParlamentar"), "uf": x.get("siglaUFParlamentar"),
                         "voto": x.get("siglaVotoParlamentar")} for x in votos]
    return reg


def ano_legislatura(n: int) -> int:
    """Ano de início da legislatura n (a 48ª começou em 1987; cada uma dura 4 anos)."""
    return 1987 + 4 * (n - 48)


def senadores_das_legislaturas(cli: ClienteSapl, legislaturas, rel: Counter) -> list[dict]:
    """Todo senador que exerceu mandato nessas legislaturas, com o período a ler.

    `periodo` é (1º de fevereiro do início da primeira legislatura em que aparece,
    31 de janeiro do fim da última): os discursos são pedidos só dentro dele.
    """
    por_cod: dict[str, dict] = {}
    for n in legislaturas:
        d = _get(cli, f"dadosabertos/senador/lista/legislatura/{n}.json", rel)
        for p in _lista(((d.get("ListaParlamentarLegislatura") or {}).get("Parlamentares") or {}).get("Parlamentar")):
            ident = p.get("IdentificacaoParlamentar") or {}
            cod = ident.get("CodigoParlamentar")
            if not cod:
                continue
            e = por_cod.setdefault(str(cod), {**ident, "_legs": set()})
            e["_legs"].add(n)
    out = []
    for e in por_cod.values():
        legs = e.pop("_legs")
        e["periodo"] = (dt.date(ano_legislatura(min(legs)), 2, 1),
                        dt.date(ano_legislatura(max(legs)) + 4, 1, 31))
        out.append(e)
    return sorted(out, key=lambda e: e["periodo"], reverse=True)


def sincronizar(cli: ClienteSapl, acervo: Acervo, inicio: dt.date, fim: dt.date,
                com_discursos: bool = True, inicio_discursos: dt.date | None = None,
                prazo: float | None = None, relogio=None,
                legislaturas=None) -> dict[str, Any]:
    """`legislaturas`: em vez dos senadores em exercício, todos os que tiveram
    mandato nessas legislaturas, cada um lido só dentro do próprio período."""
    import time as _t
    agora = relogio or _t.monotonic
    rel: dict[str, Any] = Counter()

    def estourou() -> bool:
        if prazo is not None and agora() >= prazo:
            rel["parou_por_prazo"] = 1
            return True
        return False

    ja = acervo.registros("sf_votacoes")
    for a, b in janelas_anuais(inicio, fim):
        if estourou():
            break
        try:
            lista = _get(cli, "dadosabertos/votacao", rel,
                         dataInicio=a.isoformat(), dataFim=b.isoformat())
        except ErroSapl as e:
            _erro(rel, f"votacao {a}..{b}", e)
            continue
        novas = []
        for v in _lista(lista):
            rel["votacoes"] += 1
            reg = registro_votacao(v)
            if reg["id"] is None:
                continue
            chave = int(reg["id"]) if str(reg["id"]).isdigit() else reg["id"]
            if chave not in ja:
                env = _envelope(reg, f"{BASE_SENADO}/dadosabertos/votacao?dataInicio={reg['data']}&dataFim={reg['data']}")
                novas.append(env)
                ja[chave] = env
        acervo.anexar("sf_votacoes", novas)

    feitos = set(acervo.registros("sf_resultado"))
    dias = sorted({e["registro"]["data"] for e in ja.values() if e["registro"].get("data")}
                  - set(map(str, feitos)), reverse=True)
    for dia in dias:
        if estourou():
            break
        try:
            d = _get(cli, f"dadosabertos/plenario/resultado/{dia.replace('-', '')}.json", rel)
        except ErroSapl as e:
            _erro(rel, f"resultado {dia}", e)
            continue
        itens = []
        for s in _lista(((d.get("ResultadoPlenario") or {}).get("Sessoes") or {}).get("Sessao")):
            for it in _lista((s.get("Itens") or {}).get("Item")):
                pl = placares("\n".join(_textos(it)))
                if pl:
                    itens.append({"materia": str(it.get("codigoMateria") or ""),
                                  "identificacao": (it.get("identificacao") or "").strip(),
                                  "placares": pl})
        acervo.anexar("sf_resultado", [_envelope({"id": dia, "itens": itens},
                      f"{BASE_SENADO}/dadosabertos/plenario/resultado/{dia.replace('-', '')}")])
        rel["dias_de_resultado"] += 1

    if com_discursos and not estourou():
        di = inicio_discursos or inicio
        disc_ja = acervo.registros("sf_discursos")
        try:
            if legislaturas:
                sens = senadores_das_legislaturas(cli, legislaturas, rel)
            else:
                d = _get(cli, "dadosabertos/senador/lista/atual.json", rel)
                sens = [p.get("IdentificacaoParlamentar") or {} for p in _lista(
                    ((d.get("ListaParlamentarEmExercicio") or {}).get("Parlamentares") or {}).get("Parlamentar"))]
        except ErroSapl as e:
            _erro(rel, "senadores", e)
            sens = []
        est = acervo.estado()
        cob = est.setdefault("discursos", {})   # senador -> {"desde": data, "ate": data}
        for s in sens:
            if estourou():
                break
            cod = s.get("CodigoParlamentar")
            c = cob.get(str(cod))
            de = di
            if c and c["desde"] <= di.isoformat():
                # passado já coberto: só a ponta, com uma semana de folga
                de = max(di, dt.date.fromisoformat(c["ate"]) - dt.timedelta(days=7))
            ate = fim
            if s.get("periodo"):
                de, ate = max(de, s["periodo"][0]), min(fim, s["periodo"][1])
            novos = []
            completo = False
            try:
                for a, b in (janelas_anuais(de, ate) if de <= ate else []):
                    d = _get(cli, f"dadosabertos/senador/{cod}/discursos.json", rel,
                             dataInicio=a.strftime("%Y%m%d"), dataFim=b.strftime("%Y%m%d"))
                    parl = (d.get("DiscursosParlamentar") or {}).get("Parlamentar") or {}
                    for p in _lista((parl.get("Pronunciamentos") or {}).get("Pronunciamento")):
                        pid = p.get("CodigoPronunciamento")
                        chave = int(pid) if str(pid).isdigit() else pid
                        if pid is None or chave in disc_ja:
                            continue
                        disc_ja[chave] = True
                        novos.append(_envelope({
                            "id": pid, "parlamentar": cod, "nome": s.get("NomeParlamentar"),
                            "partido": p.get("SiglaPartidoParlamentarNaData") or s.get("SiglaPartidoParlamentar"),
                            "uf": p.get("UfParlamentarNaData") or s.get("UfParlamentar"),
                            "data": p.get("DataPronunciamento"),
                            "tipo": (p.get("TipoUsoPalavra") or {}).get("Descricao"),
                            "resumo": p.get("TextoResumo"), "url_texto": p.get("UrlTexto"),
                            "sessao": (p.get("SessaoPlenaria") or {}).get("CodigoSessao")},
                            f"{BASE_SENADO}/dadosabertos/senador/{cod}/discursos"))
                completo = True
            except ErroSapl as e:
                _erro(rel, f"discursos {cod}", e)
            acervo.anexar("sf_discursos", novos)
            if completo:
                desde = min(di.isoformat(), c["desde"]) if c and de != di else di.isoformat()
                if c and c["desde"] <= di.isoformat():
                    desde = c["desde"]
                cob[str(cod)] = {"desde": desde, "ate": ate.isoformat()}
                acervo.gravar_estado(est)
            rel["discursos"] += len(novos)
            rel["senadores_lidos"] += 1
    return dict(rel)


VOTO = {"sim": "sim", "não": "nao", "nao": "nao", "abstenção": "abstencao", "abstencao": "abstencao"}


def conferir(acervo: Acervo) -> dict[str, Any]:
    res: dict[tuple[str, str], list[list]] = {}
    for d in acervo.registros("sf_resultado").values():
        r = d["registro"]
        for it in r.get("itens") or []:
            res.setdefault((str(r["id"]), it["materia"]), []).extend(it["placares"])
    vots = [d["registro"] for d in acervo.registros("sf_votacoes").values()]
    abertas_por: Counter = Counter((v.get("data"), v.get("materia")) for v in vots if not v.get("secreta"))
    fatos = []
    for v in vots:
        vid = v["id"]
        if v.get("secreta"):
            t = v.get("totais") or {}
            if t.get("sim") is None or t.get("nao") is None:
                fatos.append({"votacao": vid, "estado": "nao_conferivel",
                              "motivos": ["sem base para conferir: votação secreta sem total oficial"]})
                continue
            soma = (t.get("sim") or 0) + (t.get("nao") or 0) + (t.get("abstencao") or 0)
            ok = soma == v.get("n_votou")
            fatos.append({"votacao": vid, "estado": "conferido" if ok else "inconsistente",
                          "motivos": [] if ok else [f"total oficial {soma}, senadores que votaram {v.get('n_votou')}"],
                          "placar": {"sim": t.get("sim"), "nao": t.get("nao"), "abstencao": t.get("abstencao")}})
            continue
        c = Counter(VOTO.get((x.get("voto") or "").strip().lower(), "outro") for x in v.get("votos") or [])
        oficiais = res.get((str(v.get("data")), v.get("materia")), []) + (v.get("informe") or [])
        if not oficiais:
            fatos.append({"votacao": vid, "estado": "nao_conferivel",
                          "motivos": ["sem base para conferir: nenhum placar oficial publicado para a matéria no dia"]})
            continue
        bate = [p for p in oficiais if p[0] == c["sim"] and p[1] == c["nao"]
                and (p[2] is None or p[2] == c["abstencao"])]
        if bate:
            p = bate[0]
            fatos.append({"votacao": vid, "estado": "conferido", "motivos": [],
                          "placar": {"sim": p[0], "nao": p[1], "abstencao": p[2]}})
        elif abertas_por[(v.get("data"), v.get("materia"))] == 1 and len({tuple(p) for p in oficiais}) == 1:
            p = oficiais[0]
            fatos.append({"votacao": vid, "estado": "inconsistente", "motivos": [
                f"placar oficial Sim {p[0]} / Não {p[1]}; votos individuais Sim {c['sim']} / Não {c['nao']}"]})
        else:
            fatos.append({"votacao": vid, "estado": "nao_conferivel", "motivos": [
                "sem base para conferir: nenhum placar oficial do dia bate e há mais de uma votação da matéria"]})
    return {"fatos": fatos, "resumo": dict(Counter(f["estado"] for f in fatos))}
