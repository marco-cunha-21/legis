"""Confere os registros do SAPL entre si antes de publicar.

Um fato do SAPL só sai como `conferido` quando registros independentes da
própria câmara se confirmam. Não há inferência aqui: tudo é cruzamento entre
tabelas que a câmara mantém separadamente, e que por isso podem se contradizer.

## As checagens, por votação

| checagem | registros cruzados | se falha |
|---|---|---|
| votação secreta | `OrdemDia.tipo_votacao == 3` | voto individual nunca sai; só o total |
| soma | `VotoParlamentar` contados × `numero_votos_*` do `RegistroVotacao` | `inconsistente` |
| presença | quem votou × `SessaoPlenariaPresenca` / `PresencaOrdemDia` | `inconsistente` |
| mandato | quem votou × `Mandato` vigente na data da sessão | `inconsistente` |
| duplicidade | o mesmo vereador duas vezes na mesma votação | `inconsistente` |
| voto ilegível | valor de `voto` fora do vocabulário conhecido | `nao_conferivel` |
| sem presença | a sessão não tem lista nenhuma | `nao_conferivel` |

E por orador: quem falou tem de constar como presente na sessão.

## Três estados, e só um publica

    conferido        todas as checagens aplicáveis passaram
    inconsistente    registros da câmara se contradizem, não publica como
                     fato; é pauta ("o registro da câmara diverge"), nunca
                     acusação a vereador
    nao_conferivel   falta registro para conferir, não publica

"Não consegui conferir" nunca vira "conferido": falta de registro sai como `nao_conferivel`.
"""
from __future__ import annotations

import datetime as dt
import unicodedata
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from typing import Any

from legis.sapl_ingestao import Acervo

TIPO_SIMBOLICA, TIPO_NOMINAL, TIPO_SECRETA, TIPO_LEITURA = 1, 2, 3, 4

# Vocabulário de `voto` (CharField livre no SAPL). O que não estiver aqui é
# `nao_conferivel`: palpite sobre voto ilegível seria nome errado de outro jeito.
_VOTOS = {
    "sim": "sim",
    "nao": "nao",
    "abstencao": "abstencao", "abster": "abstencao", "abstencoes": "abstencao",
    "nao votou": "nao_votou", "ausente": "nao_votou",
    # Campinas (24/10/2026). "-1" também apareceu (Campinas, Divinópolis) e
    # fica ilegível de propósito: sem documentação do código, adivinhar seria
    # pôr palavra na boca do vereador.
    "ausente na votacao": "nao_votou",
}


def _norm(s: Any) -> str:
    s = unicodedata.normalize("NFKD", str(s or "")).encode("ascii", "ignore").decode()
    return " ".join(s.lower().split())


def normalizar_voto(v: Any) -> str | None:
    return _VOTOS.get(_norm(v))


def _data(x: Any) -> dt.date | None:
    return dt.date.fromisoformat(str(x)[:10]) if x else None


@dataclass
class Fato:
    tipo: str                       # "votacao" | "orador"
    estado: str                     # conferido | inconsistente | nao_conferivel
    motivos: list[str]
    sessao: int | None
    data: str | None
    detalhe: dict[str, Any] = field(default_factory=dict)
    fontes: list[str] = field(default_factory=list)


def _fk(v: Any) -> int | None:
    """FK do SAPL vem como int, ou às vezes como objeto/str. Só int conta."""
    if isinstance(v, bool):
        return None
    if isinstance(v, int):
        return v
    if isinstance(v, str) and v.isdigit():
        return int(v)
    if isinstance(v, dict) and isinstance(v.get("id"), int):
        return v["id"]
    return None


def conferir(acervo: Acervo) -> dict[str, Any]:
    reg = {n: {i: d["registro"] for i, d in acervo.registros(n).items()}
           for n in ("parlamentares", "mandatos", "sessoes", "presenca",
                     "presenca_ordem", "ordem_dia", "registros_votacao",
                     "votos", "oradores", "oradores_expediente", "oradores_ordem")}
    fonte = {n: {i: d["fonte"] for i, d in acervo.registros(n).items()}
             for n in ("registros_votacao", "ordem_dia", "sessoes")}

    # Acervo parcial não é câmara divergente. Na 1ª rodada nacional (22/10/
    # 2026) São José/SC saiu com 64 votações "inconsistentes" porque a passada
    # ainda não tinha baixado os votos individuais: defeito nosso lido como
    # erro da câmara. Endpoint marcado incompleto no estado do acervo rebaixa
    # a ausência para `nao_conferivel`. Sem estado gravado (acervos montados à
    # mão, testes antigos), vale como completo.
    est = acervo.estado()

    def incompleto(n: str) -> bool:
        # Acervo sincronizado por nós (estado não vazio): só é completo o
        # endpoint que o estado diz completo. Endpoint que nem foi lido ainda
        # é o caso mais incompleto, e foi o que a 1ª versão desta guarda
        # deixou passar (314 "inconsistentes" com `votos` nunca lido).
        if not est:
            return False
        e = est.get(n)
        return not (isinstance(e, dict) and (e.get("completo") is True
                                              or e.get("endpoint_ausente") is True))

    sessoes = reg["sessoes"]
    presentes: dict[int, set[int]] = defaultdict(set)
    for p in reg["presenca"].values():
        s, par = _fk(p.get("sessao_plenaria")), _fk(p.get("parlamentar"))
        if s and par:
            presentes[s].add(par)
    presentes_ordem: dict[int, set[int]] = defaultdict(set)
    for p in reg["presenca_ordem"].values():
        s, par = _fk(p.get("sessao_plenaria")), _fk(p.get("parlamentar"))
        if s and par:
            presentes_ordem[s].add(par)

    mandatos: dict[int, list[tuple[dt.date, dt.date]]] = defaultdict(list)
    for m in reg["mandatos"].values():
        par = _fk(m.get("parlamentar"))
        if par:
            mandatos[par].append((_data(m.get("data_inicio_mandato")) or dt.date.min,
                                  _data(m.get("data_fim_mandato")) or dt.date.max))

    def com_mandato(par: int, d: dt.date | None) -> bool:
        return d is not None and any(a <= d <= b for a, b in mandatos.get(par, []))

    def epoca_cadastrada(d: dt.date | None) -> bool:
        """A câmara cadastrou algum mandato vigente nessa data?

        1ª noite com votos reais (24/10/2026): Divinópolis tinha votações de
        2011 e nenhum mandato cadastrado para 2011: 13 "votou sem mandato"
        que diziam do cadastro histórico, não do voto. Sem mandato de ninguém
        na data, não há base para conferir mandato: nao_conferivel.
        """
        return d is not None and any(a <= d <= b for ms in mandatos.values() for a, b in ms)

    votos_por_registro: dict[int, list[dict]] = defaultdict(list)
    votos_por_ordem: dict[int, list[dict]] = defaultdict(list)
    for v in reg["votos"].values():
        r, o = _fk(v.get("votacao")), _fk(v.get("ordem"))
        if r:
            votos_por_registro[r].append(v)
        elif o:
            votos_por_ordem[o].append(v)

    fatos: list[Fato] = []

    # --- votações -------------------------------------------------------
    for rid, r in reg["registros_votacao"].items():
        motivos: list[str] = []
        oid = _fk(r.get("ordem"))
        ordem = reg["ordem_dia"].get(oid) if oid else None
        if ordem is None:
            # votação do expediente, ou ordem não sincronizada ainda
            fatos.append(Fato("votacao", "nao_conferivel",
                              ["ordem do dia ausente no acervo (expediente ou "
                               "sincronização incompleta)"], None, None,
                              {"registro_votacao": rid},
                              [fonte["registros_votacao"].get(rid, "")]))
            continue
        sid = _fk(ordem.get("sessao_plenaria"))
        sessao = sessoes.get(sid) if sid else None
        data = _data((sessao or {}).get("data_inicio") or ordem.get("data_ordem"))
        tipo = ordem.get("tipo_votacao")
        votos = votos_por_registro.get(rid, []) + votos_por_ordem.get(oid, [])
        det: dict[str, Any] = {
            "registro_votacao": rid, "ordem_dia": oid, "materia": _fk(ordem.get("materia")),
            "resultado_texto": (ordem.get("resultado") or "")[:200],
            "tipo_votacao": tipo,
            "totais": {"sim": r.get("numero_votos_sim"), "nao": r.get("numero_votos_nao"),
                       "abstencao": r.get("numero_abstencoes")},
        }
        fontes = [fonte["registros_votacao"].get(rid, ""), fonte["ordem_dia"].get(oid, "")]
        if sessao is None:
            motivos.append("sessão ausente no acervo")

        if tipo == TIPO_SECRETA:
            # Voto secreto: a regra é de publicação, não de conferência. Se o
            # banco tem voto individual, ele não sai, nem como dado conferido.
            if votos:
                det["aviso"] = ("votação secreta com registro individual no SAPL "
                                "— votos individuais SUPRIMIDOS")
            estado = "nao_conferivel" if motivos else "conferido"
            fatos.append(Fato("votacao", estado, motivos, sid, str(data) if data else None,
                              {**det, "nivel": "apenas_total"}, fontes))
            continue

        if tipo != TIPO_NOMINAL:
            estado = "nao_conferivel" if motivos else "conferido"
            fatos.append(Fato("votacao", estado, motivos, sid, str(data) if data else None,
                              {**det, "nivel": "apenas_resultado"}, fontes))
            continue

        # --- nominal: voto individual, com todas as checagens ---------------
        lista_pres = presentes_ordem.get(sid) or presentes.get(sid)
        contagem: Counter = Counter()
        vistos: Counter = Counter()
        individuais = []
        for v in votos:
            par = _fk(v.get("parlamentar"))
            nv = normalizar_voto(v.get("voto"))
            vistos[par] += 1
            if nv is None:
                motivos.append(f"voto ilegível: {str(v.get('voto'))[:20]!r}")
                continue
            contagem[nv] += 1
            if par is not None and not com_mandato(par, data):
                if incompleto("mandatos"):
                    motivos.append("acervo incompleto: mandatos ainda não baixados inteiros")
                elif not epoca_cadastrada(data):
                    motivos.append(f"sem base para conferir: a câmara não cadastrou mandatos "
                                   f"vigentes em {data}")
                else:
                    motivos.append(f"parlamentar {par} votou sem mandato vigente em {data}")
            if lista_pres is not None and par not in lista_pres and nv != "nao_votou":
                if incompleto("presenca_ordem") or incompleto("presenca"):
                    motivos.append("acervo incompleto: presença ainda não baixada inteira")
                else:
                    motivos.append(f"parlamentar {par} votou sem constar presente")
            individuais.append({"parlamentar": par, "voto": nv})
        for par, n in vistos.items():
            if n > 1:
                motivos.append(f"parlamentar {par} com {n} votos na mesma votação")
        # Com votos baixados pela metade, a soma que bate continua sendo prova
        # (o total é da câmara); a que não bate pode ser só falta nossa.
        votos_parciais = incompleto("votos")
        for campo, chave in (("numero_votos_sim", "sim"), ("numero_votos_nao", "nao"),
                             ("numero_abstencoes", "abstencao")):
            esperado = r.get(campo)
            if esperado is not None and int(esperado) != contagem[chave]:
                prefixo = "acervo incompleto: " if votos_parciais else ""
                motivos.append(f"{prefixo}soma diverge em {chave}: registro diz {esperado}, "
                               f"votos individuais somam {contagem[chave]}")
        if not votos:
            motivos.append("acervo incompleto: nenhum voto individual baixado ainda"
                           if votos_parciais else
                           "votação nominal sem nenhum voto individual registrado")

        ilegivel = any(m.startswith("voto ilegível") for m in motivos)
        parcial = any(m.startswith(("acervo incompleto", "sem base para conferir"))
                      for m in motivos)
        if lista_pres is None and not motivos:
            # Distinguir para a medida: falta nossa (presença não baixada
            # inteira) x falta da câmara (sessão sem presença registrada).
            estado, motivos = "nao_conferivel", [
                "acervo incompleto: presença ainda não baixada inteira"
                if incompleto("presenca") and incompleto("presenca_ordem")
                else "sessão sem lista de presença"]
        elif ilegivel or parcial or "sessão ausente no acervo" in motivos:
            estado = "nao_conferivel"
        elif motivos:
            estado = "inconsistente"
        else:
            estado = "conferido"
        fatos.append(Fato("votacao", estado, motivos, sid, str(data) if data else None,
                          {**det, "nivel": "voto_individual", "votos": individuais}, fontes))

    # --- oradores --------------------------------------------------------
    for tabela in ("oradores", "oradores_expediente", "oradores_ordem"):
        for o in reg[tabela].values():
            sid, par = _fk(o.get("sessao_plenaria")), _fk(o.get("parlamentar"))
            lista = presentes.get(sid) if sid else None
            if lista is None:
                estado, motivos = "nao_conferivel", [
                    "acervo incompleto: presença ainda não baixada inteira"
                    if incompleto("presenca") else "sessão sem lista de presença"]
            elif par in lista:
                estado, motivos = "conferido", []
            elif incompleto("presenca"):
                estado, motivos = "nao_conferivel", [
                    "acervo incompleto: presença ainda não baixada inteira"]
            else:
                estado, motivos = "inconsistente", [f"orador {par} não consta presente"]
            sess = sessoes.get(sid) or {}
            fatos.append(Fato("orador", estado, motivos, sid,
                              str(sess.get("data_inicio") or "") or None,
                              {"tabela": tabela, "parlamentar": par,
                               "numero_ordem": o.get("numero_ordem"),
                               "url_discurso": o.get("url_discurso") or None}))

    resumo: dict[str, Any] = {}
    for f in fatos:
        c = resumo.setdefault(f.tipo, Counter())
        c[f.estado] += 1
    motivos_cont = Counter(m.split(":")[0] for f in fatos if f.estado != "conferido"
                           for m in f.motivos)
    return {"fatos": fatos,
            "resumo": {k: dict(v) for k, v in resumo.items()},
            "motivos": dict(motivos_cont.most_common(15))}
