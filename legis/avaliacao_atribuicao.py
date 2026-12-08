"""Mede a atribuição de falante contra uma referência rotulada por janela.

A régua foi escrita antes do diarizador, e roda contra a atribuição só pelo
rito: o número que ela produz para essa linha de base é o que a atribuição por
voz tem de superar. A referência de teste é a R2 de Itaperuna (627 a 2093 s),
cujos rótulos de falante foram lidos da placa no vídeo, não inferidos do rito.

Medidas:

  cobertura     fração das palavras da referência que receberam um falante
  precisão      entre as atribuídas, fração correta
  tipo 1        atribuídas a outro vereador; alvo zero
  tipo 3        `desconhecido` que deveria ser conhecido; tolerado
  presidência   as mesmas medidas, só para quem preside
  tipo 2        atribuídas a quem não estava na sessão; alvo zero. Exige lista
                de presença explícita; sem ela a função devolve `None`, e não
                zero.

O tipo 2 não é medido contra "quem aparece na referência": vereador presente e
calado não aparece nela, e atribuir fala a ele seria tipo 1. Um zero tirado da
referência não seria sustentado pelo dado. Na R1 o que se lê é a ata da sessão
anterior, e presença de outro dia não é presença desta; para a R2 não há lista,
e o tipo 2 é `None`.

O módulo só pontua: não calibra limiar nem vê parâmetro. É isso que mantém a
R2 como teste; o limiar do agrupamento de voz é calibrado em outro material, e
calibrar e reportar na mesma referência seria medir o ajuste contra ele mesmo.

As duas configurações passam pelas mesmas janelas da mesma referência, então a
comparação é pareada e o teste é McNemar (`comparar()`), como em
`legis/suite.py`.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Sequence

from legis.avaliacao import carregar_referencia, normalizar_wer
from legis.cadastro import Cadastro
from legis.procedencia import Atribuicao
from legis.suite import mcnemar_exato, wilson


class ErroAvaliacao(Exception):
    """Falha de medição. Nunca vira número; vira exceção."""


@dataclass(frozen=True)
class Janela:
    """Um turno da referência humana, com o id esperado já resolvido."""

    inicio_s: float
    fim_s: float
    esperado: str | None      # id do cadastro, ou None se não resolveu
    rotulo: str | None        # o que a referência escreveu
    palavras: int


@dataclass
class Resultado:
    """Placar de uma configuração contra uma referência."""

    palavras_referencia: int = 0
    certas: int = 0
    tipo_1: int = 0
    tipo_2: int | None = None
    desconhecido: int = 0
    por_janela: list[tuple[Janela, str | None, str]] = field(default_factory=list)

    @property
    def atribuidas(self) -> int:
        return self.certas + self.tipo_1

    @property
    def cobertura(self) -> float | None:
        t = self.palavras_referencia
        return round(self.atribuidas / t, 4) if t else None

    @property
    def precisao(self) -> float | None:
        a = self.atribuidas
        return round(self.certas / a, 4) if a else None

    @property
    def janelas_certas(self) -> int:
        return sum(1 for _, _, e in self.por_janela if e == "ok")

    @property
    def janelas_atribuidas(self) -> int:
        return sum(1 for _, _, e in self.por_janela if e != "desconhecido")

    @property
    def ic_precisao(self) -> tuple[float, float] | None:
        """Wilson sobre a precisão, contado em janelas: nunca em palavras.

        Erro que esta propriedade já cometeu, e a razão de o comentário existir:
        a primeira versão calculava Wilson sobre a contagem de palavras e
        devolvia [0,734, 0,766] para a linha de base. Aquele intervalo é falso.

        As 3.602 palavras da R2 não são 3.602 observações independentes: são
        13 turnos. Um turno inteiro acerta ou erra junto, porque o falante
        vigente é o mesmo do começo ao fim dele. Tratar palavra como unidade
        infla o n em duas ordens de grandeza e produz um intervalo apertado que
        não descreve incerteza nenhuma.

        A unidade honesta é o turno. Com 13 deles o intervalo fica largo, e
        largo é a verdade: esta referência não sustenta distinção fina.
        """
        n = self.janelas_atribuidas
        if not n:
            return None
        lo, hi = wilson(self.janelas_certas, n)
        return (round(lo, 4), round(hi, 4))

    def para_json(self) -> dict[str, Any]:
        return {
            "palavras_referencia": self.palavras_referencia,
            "cobertura": self.cobertura,
            "precisao_palavras": self.precisao,
            "janelas_certas": self.janelas_certas,
            "janelas_atribuidas": self.janelas_atribuidas,
            "ic95_precisao_por_janela": self.ic_precisao,
            "tipo_1_palavras": self.tipo_1,
            # `None` é deliberado e não vira 0 na serialização: sem lista de
            # presença o tipo 2 é sem evidência, não zero.
            "tipo_2_palavras": self.tipo_2,
            "desconhecido_palavras": self.desconhecido,
        }


def janelas_da_referencia(cad: Cadastro, caminho: Path,
                          data: dt.date | dt.datetime | str) -> list[Janela]:
    """Turnos da referência humana, com o falante resolvido para id.

    Falha alto se um rótulo da referência não resolve: isso é erro de cadastro
    ou de referência, e precisa aparecer, não ser engolido como `desconhecido`.
    """
    linhas = carregar_referencia(caminho)
    saida: list[Janela] = []
    nao_resolvem: list[str] = []
    for i, l in enumerate(linhas):
        fim = linhas[i + 1].inicio_s if i + 1 < len(linhas) else float("inf")
        alvo = None
        if l.falante:
            r = cad.resolver_falante(l.falante, data)
            if r:
                alvo = r[0]
            else:
                nao_resolvem.append(l.falante)
        saida.append(Janela(l.inicio_s, fim, alvo, l.falante,
                            len(normalizar_wer(l.texto).split())))
    if nao_resolvem:
        raise ErroAvaliacao(
            "rótulos da referência que não resolvem para id do cadastro: "
            f"{sorted(set(nao_resolvem))}. Conserte o cadastro ou a referência "
            "antes de medir — medir contra alvo indefinido produz número sem "
            "significado."
        )
    return saida


def _vigente_na_janela(atribs: Sequence[Atribuicao], j: Janela) -> Atribuicao | None:
    """A atribuição que vale no meio desta janela.

    Primeiro segmento que começa dentro dela, como faz a régua de
    `pesquisa/scripts/atribuicao.py`: mantido igual de propósito, para que os números
    das duas sejam comparáveis.
    """
    for at in atribs:
        if j.inicio_s <= at.inicio < j.fim_s:
            return at
    return None


def pontuar(atribs: Sequence[Atribuicao], janelas: Sequence[Janela],
            presentes: Iterable[str] | None = None,
            so_publicavel: bool = False) -> Resultado:
    """Pontua uma sequência de atribuições contra as janelas da referência.

    `presentes`: ids com presença confirmada na sessão. Sem ela o tipo 2
    fica `None`, nunca zero (ver o cabeçalho do módulo).

    `so_publicavel`: conta como atribuição apenas o que o site publicaria
    (procedência `ritual`/`voz`). O padrão `False` conta também o palpite
    propagado, que é a métrica da máquina, e é ela que compara com a linha de
    base de 0,750 de `pesquisa/experimentos/vies-no-decodificador/README.md`.

    Cuidado com `so_publicavel=True`: ela não é "quanto do site tem nome".
    A pontuação é por janela da referência, e a R2 tem 13 janelas para 3.602
    palavras. Um único segmento `ritual` no começo de um turno de 1.076
    palavras credita o turno inteiro: a cobertura sai 0,3715 enquanto o site
    de fato exibe nome em 68 palavras (2,0%). O número desta função responde
    "o que o site publica está certo?" (sim: precisão 1,000 em 2 turnos), e
    não "quanto o site publica". Para o segundo, ver `resumo()` de
    `legis/procedencia.py`, que conta por segmento.
    """
    lista_presenca = set(presentes) if presentes is not None else None
    r = Resultado(tipo_2=0 if lista_presenca is not None else None)

    for j in janelas:
        at = _vigente_na_janela(atribs, j)
        if at is None:
            quem = None
        elif so_publicavel:
            quem = at.falante
        else:
            quem = at.falante or at.suposicao

        r.palavras_referencia += j.palavras
        if quem is None:
            r.desconhecido += j.palavras
            estado = "desconhecido"
        elif quem == j.esperado:
            r.certas += j.palavras
            estado = "ok"
        elif lista_presenca is not None and quem not in lista_presenca:
            # Tipo 2 é mais grave que tipo 1 e não se soma a ele: pôr fala na
            # boca de quem nem estava na sessão é outro defeito.
            r.tipo_2 = (r.tipo_2 or 0) + j.palavras
            r.tipo_1 += j.palavras
            estado = "TIPO 2"
        else:
            r.tipo_1 += j.palavras
            estado = "TIPO 1"
        r.por_janela.append((j, quem, estado))
    return r


def pontuar_por_segmento(atribs: Sequence[Atribuicao],
                         janelas: Sequence[Janela]) -> dict[str, int]:
    """Régua fina: cada segmento do ASR, com as palavras dele, contra o falante
    da janela que contém o ponto médio do segmento.

    Existe porque `pontuar` julga cada janela pelo primeiro segmento que começa
    nela e credita a janela inteira por ele. Na R2 isso fez a diarização aberta
    parecer idêntica ao teto (2116/0/1486 nos dois) quando os agrupamentos eram
    diferentes: um deles fundia quem preside com um orador. A auditoria
    independente de 2026-10-07 achou isso com esta régua; ela passa a ser
    reportada sempre, ao lado da registrada, nunca no lugar dela.

    Segmento cujo ponto médio não cai em janela com falante resolvido fica de
    fora, não há contra o que julgar.
    """
    certas = tipo_1 = desconhecido = fora = 0
    for at in atribs:
        meio = (float(at.inicio) + float(at.fim)) / 2
        esperado = next((j.esperado for j in janelas
                         if j.inicio_s <= meio < j.fim_s), None)
        n = len(normalizar_wer(at.texto or "").split())
        if esperado is None:
            fora += n
        elif at.falante is None:
            desconhecido += n
        elif at.falante == esperado:
            certas += n
        else:
            tipo_1 += n
    return {"certas": certas, "tipo_1": tipo_1, "desconhecido": desconhecido,
            "fora_de_janela": fora}


def recorte(resultado: Resultado, ids: Iterable[str]) -> Resultado:
    """Reponta o resultado olhando só as janelas de certos falantes.

    Existe por causa da presidência: ela não acerta nenhuma palavra, e a
    média esconde isso. A seção 11 exige esse número à parte.
    """
    alvo = set(ids)
    r = Resultado(tipo_2=0 if resultado.tipo_2 is not None else None)
    for j, quem, estado in resultado.por_janela:
        if j.esperado not in alvo:
            continue
        r.palavras_referencia += j.palavras
        if estado == "ok":
            r.certas += j.palavras
        elif estado == "desconhecido":
            r.desconhecido += j.palavras
        elif estado == "TIPO 2":
            r.tipo_2 = (r.tipo_2 or 0) + j.palavras
            r.tipo_1 += j.palavras
        else:
            r.tipo_1 += j.palavras
        r.por_janela.append((j, quem, estado))
    return r


def comparar(a: Resultado, b: Resultado, rotulo_a: str = "A",
             rotulo_b: str = "B") -> dict[str, Any]:
    """McNemar exato entre duas configurações, pareado por janela.

    As duas passaram pelas mesmas janelas, então o que importa é onde elas
    discordam. Diferença de porcentagem com n pequeno não distingue nada: foi
    por isso que `legis/suite.py` existe.
    """
    if len(a.por_janela) != len(b.por_janela):
        raise ErroAvaliacao(
            "comparação não pareada: as duas configurações precisam ter "
            f"passado pelas mesmas janelas ({len(a.por_janela)} != "
            f"{len(b.por_janela)})"
        )
    so_a = so_b = ambos = nenhum = 0
    for (ja, _, ea), (jb, _, eb) in zip(a.por_janela, b.por_janela):
        if ja.inicio_s != jb.inicio_s:
            raise ErroAvaliacao("comparação não pareada: janelas diferentes")
        ca, cb = ea == "ok", eb == "ok"
        if ca and cb:
            ambos += 1
        elif ca:
            so_a += 1
        elif cb:
            so_b += 1
        else:
            nenhum += 1
    return {
        "rotulos": [rotulo_a, rotulo_b],
        "janelas": len(a.por_janela),
        "acertam_ambos": ambos,
        f"so_{rotulo_a}": so_a,
        f"so_{rotulo_b}": so_b,
        "erram_ambos": nenhum,
        "discordancias": so_a + so_b,
        "p_mcnemar": round(mcnemar_exato(so_a, so_b), 6),
        # Com poucas discordâncias o p não distingue nada, e dizer isso no
        # próprio resultado evita que alguém o cite como se distinguisse.
        "conclusivo": (so_a + so_b) >= 6,
    }
