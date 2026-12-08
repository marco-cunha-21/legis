"""Atribui falante a cada segmento e registra como o nome foi obtido.

Este módulo existe porque o site precisa de uma coisa que `pesquisa/scripts/atribuicao.py`
não produz: não o palpite de falante, mas a qualidade da evidência por trás
dele, num vocabulário fechado que viaja com o dado (docs/invariantes.md, invariante 5).

A medição já disse o que este módulo tem de respeitar: na atribuição por ritual,
o erro dominante é estrutural, não de ajuste:

    O presidente anuncia os outros e não é anunciado por ninguém.

Como o falante vigente continua sendo o último anunciado, cada intervenção da
presidência sai com o nome de outra pessoa. Nenhuma regra textual conserta isso; conserta-se com diarização, que é a
atribuição por voz (`legis/diarizacao.py`), ainda não validada.

Daí o desenho deste módulo, que é uma escolha de produto e não de engenharia:

    O id do falante só existe no tipo quando ele é publicável.

`Atribuicao.falante` é preenchido apenas para procedência `ritual` ou `voz`.
Para `propagado` o palpite vai em `suposicao`, que é campo separado e que o
gerador do site não sabe renderizar como nome. Não é redundância com a trava do
build: é a mesma regra escrita duas vezes, uma na estrutura e outra na
verificação, porque a trava pega o erro e o tipo o previne.

Trocar cobertura por silêncio é o negócio que o projeto já declarou bom:
cobertura perdida se recupera reprocessando o áudio guardado; atribuição errada
já foi publicada e já foi lida.

Fechamento de turno, e por que ele está aqui sem alegar melhora. O YAML de cada
cidade declara `ritual.fim` ("devolvo a palavra", "obrigado, senhor presidente")
e `pesquisa/scripts/atribuicao.py` nunca os consultou: o falante vigente só mudava no
anúncio seguinte. Fechar o turno no marcador de fim é conservador por
construção: transforma tipo 1 em tipo 3, nunca o contrário. Na sessão de
Itaperuna ele mudou zero atribuições, porque o único marcador que dispara está
num ponto onde já não havia falante vigente. O controle positivo existe e está
no teste (`test_marcador_de_fim_dispara`); o ganho, não. Fica implementado e
medido em zero, que é diferente de fica implementado e não verificado.

`pesquisa/scripts/atribuicao.py` não foi alterado. Ele é a régua com que os números
publicados foram obtidos, e mexer nele durante a construção do site tornaria a
medição irreprodutível. A duplicação de `CARGOS_FALADOS` entre os dois arquivos
é deliberada e está registrada em `docs/portal.md`.
"""

from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass
from typing import Any, Iterable, Sequence

from legis.cadastro import Cadastro, normalizar

# Vocabulário fechado da invariante 5. `voz` é a atribuição por voz: entra
# aqui como valor legítimo porque o vocabulário é contrato, mas nada neste
# módulo o emite.
PROCEDENCIAS = ("ritual", "voz", "propagado", "desconhecido")

# Procedências cujo nome pode ser exibido. A lista é curta de propósito: é o
# único lugar do sistema que decide se um nome vai ao leitor.
PUBLICAVEIS = frozenset({"ritual", "voz"})

# Cargos ditos por extenso no plenário -> como estão escritos no cadastro.
# Cópia deliberada de `pesquisa/scripts/atribuicao.py`: ver o cabeçalho deste módulo.
CARGOS_FALADOS = [
    (r"(?:segundo|2º|2°|2a)\s+secret[áa]ri[oa]", "2º Secretário da Mesa Diretora"),
    (r"(?:primeiro|1º|1°|1a)\s+secret[áa]ri[oa]", "1º Secretário da Mesa Diretora"),
    (r"vice[- ]presidente", "Vice-Presidente da Mesa Diretora"),
    (r"(?<!vice[- ])presidente", "Presidente da Mesa Diretora"),
]

_VERBO_DE_ENTREGA = re.compile(r"solicit|conced|passo a palavra|convido")

# O cargo anunciado é objeto do verbo de entrega: vem depois dele, na mesma
# oração, precedido de "ao"/"à" (com "senhor(a)" opcional no meio).
#
# A versão anterior aceitava verbo e cargo em qualquer ordem e em qualquer
# oração do segmento. Isso transformava em anúncio do presidente frases como
# estas (inventadas, no formato das que apareceram):
#
#   "Eu queria pedir a vossa excelência, presidente."  -> vocativo, pedido
#                                                         ao presidente
#   "o nosso presidente chamou a vereadora Fulana"     -> presidente é o
#                                                         sujeito que chama
#
# Com a regra `ultima_fala`, um vocativo no fim de uma fala ("obrigado,
# presidente") vira exatamente o tipo de frase que nomeia a próxima voz, e
# quem responde pode ser o vice presidindo (a R2 inteira foi presidida pelo
# vice). A posição do nome na frase é informação, e jogá-la fora produz nome
# errado.
_CARGO_APOS_VERBO = (
    r"(?:solicit\w*|conced\w*|passo a palavra|convid\w*)"
    # "o" também: o ASR engole o "a" de "ao" ("solicitou o primeiro
    # secretário"). Aceitá-lo não reabre os dois casos acima: o vocativo é
    # barrado pela vírgula, o sujeito pela ordem.
    r"[^,.;?!]{0,40}?\b(?:ao|a|o)\s+(?:senhora?\s+)?"
)


class ErroProcedencia(Exception):
    """Violação de invariante. Nunca é para ser capturada e seguida em frente."""


@dataclass(frozen=True)
class Atribuicao:
    """Um segmento do ASR com a evidência que o acompanha.

    `falante` e `suposicao` são mutuamente exclusivos e nunca ambos preenchidos.
    A separação é o que impede o gerador de exibir palpite como nome: ele lê
    `falante`, e `falante` só existe onde a evidência sustenta.
    """

    inicio: float
    fim: float
    texto: str
    procedencia: str
    falante: str | None = None      # id publicável, só em `ritual`/`voz`
    suposicao: str | None = None    # palpite propagado: nunca vai ao leitor
    ancora_s: float | None = None   # segundo do anúncio que originou o turno
    conflito: bool = False
    suspeito: bool = False

    def __post_init__(self) -> None:
        if self.procedencia not in PROCEDENCIAS:
            raise ErroProcedencia(
                f"procedência fora do vocabulário: {self.procedencia!r} "
                f"(esperado um de {PROCEDENCIAS})"
            )
        publicavel = self.procedencia in PUBLICAVEIS
        if publicavel and not self.falante:
            raise ErroProcedencia(
                f"procedência {self.procedencia!r} exige `falante`, e veio vazio"
            )
        if not publicavel and self.falante:
            raise ErroProcedencia(
                f"procedência {self.procedencia!r} não pode carregar `falante` "
                f"({self.falante!r}) — use `suposicao`. "
                "É o defeito que o projeto trata como o pior possível."
            )
        if self.falante and self.suposicao:
            raise ErroProcedencia("`falante` e `suposicao` são exclusivos")
        if self.procedencia == "desconhecido" and self.suposicao:
            raise ErroProcedencia("`desconhecido` não tem suposição a carregar")

    @property
    def publicavel(self) -> bool:
        """O nome deste segmento pode ir ao leitor?"""
        return self.procedencia in PUBLICAVEIS

    def para_json(self) -> dict[str, Any]:
        """Procedência viaja com o dado, não só com a interface (invariante 5)."""
        return {
            "inicio": round(self.inicio, 2),
            "fim": round(self.fim, 2),
            "texto": self.texto,
            "procedencia": self.procedencia,
            "falante": self.falante,
            "suposicao": self.suposicao,
            "ancora_s": self.ancora_s,
            "conflito": self.conflito,
            "suspeito": self.suspeito,
        }


def anuncio_em(cad: Cadastro, texto: str,
               data: dt.date | dt.datetime | str) -> str | None:
    """Id anunciado neste segmento, ou None.

    Dois caminhos, ambos vindos do YAML da cidade: por nome ("Vereador
    <nome>") e por cargo ("solicito ao segundo secretário"). O
    segundo existe porque em Itaperuna a presidência entrega a palavra pelo
    cargo, sem dizer nome.
    """
    for padrao in cad.padroes_anuncio:
        m = padrao.search(texto)
        if not m:
            continue
        # ler para a frente, a partir do rito. Em todas as formulações de
        # anúncio das três cidades o nome anunciado vem depois da formulação;
        # nenhuma põe o nome antes. Então a posição do casamento é informação,
        # e jogá-la fora produzia erro tipo 1.
        #
        # `limpar_ritual`, para padrão sem grupo de captura, devolve
        # `texto[:m.start()] + " " + texto[m.end():]`, cola o que vinha antes
        # do rito com o que vem depois. Depois disso "antes" e "depois" são
        # indistinguíveis, e um nome citado passa a disputar o posto de
        # falante anunciado com o nome de verdade:
        #
        #   1. Um nome citado logo depois do rito, sem ser o anunciado: o limpo
        #      ficava só com o nome citado, que resolvia acima do limiar.
        #   2. Quem anuncia é nomeado na mesma frase do rito: o pedaço com o
        #      nome de quem anuncia resolvia, o do anunciado não, e a função
        #      devolvia o anunciante.
        if padrao.groups:
            candidato = (m.group(1) or "").strip()
        else:
            # Só espaço em branco sai. Vírgula logo depois do rito significa
            # que aquela oração não entregou nome, e aí o certo é `None`
            # (tipo 3), não pescar nome na oração seguinte.
            cauda = texto[m.end():].lstrip()
            candidato = re.split(r"[,.;?!]", cauda)[0].strip()
        if len(candidato) < 3:
            return None
        r = cad.resolver_falante(candidato, data)
        return r[0] if r else None
    norm = normalizar(texto)
    if _VERBO_DE_ENTREGA.search(norm):
        for rx, cargo in CARGOS_FALADOS:
            if re.search(_CARGO_APOS_VERBO + rx, norm):
                return cad.quem_ocupa(cargo, data)
    return None


MAX_PALAVRAS_CONTINUACAO = 15


def continua_presidencia(cad: Cadastro, texto: str) -> bool:
    """Segmento curto que é só a presidência terminando o anúncio."""
    padroes = getattr(cad, "padroes_continuacao", [])
    if not padroes or len(texto.split()) > MAX_PALAVRAS_CONTINUACAO:
        return False
    return any(p.search(texto) for p in padroes)


def fim_de_turno(cad: Cadastro, texto: str) -> bool:
    """O orador devolveu a palavra neste segmento?"""
    return any(p.search(texto) for p in cad.padroes_fim)


def atribuir(cad: Cadastro, segmentos: Sequence[dict[str, Any]],
             data: dt.date | dt.datetime | str) -> list[Atribuicao]:
    """Segmentos do ASR -> atribuições com procedência.

    O anúncio pertence a quem anuncia. "Vereador <nome>" é dito
    pela presidência; o anunciado só começa no segmento seguinte. Sem esse
    atraso, toda concessão de palavra gera um erro tipo 1 de um segmento:
    pequeno em palavras, grave em natureza, porque é a fala do presidente
    saindo com o nome do outro.
    """
    saida: list[Atribuicao] = []
    atual: str | None = None
    ancora: float | None = None
    proximo: str | None = None
    ancora_proxima: float | None = None
    recem_anunciado = False

    for seg in segmentos:
        texto = (seg.get("texto") or "").strip()
        inicio = float(seg["inicio"])
        fim = float(seg.get("fim", inicio))

        if proximo is not None and continua_presidencia(cad, texto):
            # "V. Exa. dispõe de dez minutos": ainda é quem anunciou. O
            # anunciado começa no próximo segmento.
            recem_anunciado = False
        elif proximo is not None:
            atual, ancora = proximo, ancora_proxima
            proximo, ancora_proxima = None, None
            recem_anunciado = True
        elif recem_anunciado:
            recem_anunciado = False

        if atual is None:
            at = Atribuicao(inicio, fim, texto, "desconhecido",
                            suspeito=bool(seg.get("suspeito")))
        elif recem_anunciado:
            # Adjacente à evidência: o anúncio está no segmento anterior, e o
            # leitor alcança os dois com um clique.
            at = Atribuicao(inicio, fim, texto, "ritual", falante=atual,
                            ancora_s=ancora, suspeito=bool(seg.get("suspeito")))
        else:
            at = Atribuicao(inicio, fim, texto, "propagado", suposicao=atual,
                            ancora_s=ancora, suspeito=bool(seg.get("suspeito")))
        saida.append(at)

        anunciado = anuncio_em(cad, texto, data)
        if anunciado:
            proximo, ancora_proxima = anunciado, inicio
        elif fim_de_turno(cad, texto) and atual is not None:
            # Turno devolvido: o que vier depois não é mais dele. Conservador
            # por construção: vira `desconhecido`, que é tipo 3.
            atual, ancora, recem_anunciado = None, None, False

    return saida


def turnos(atribuicoes: Iterable[Atribuicao]) -> list[list[Atribuicao]]:
    """Agrupa em blocos contíguos de mesma procedência e mesmo falante.

    Serve ao layout: a página mostra um selo por bloco, não por linha, senão o
    aviso vira ruído e o leitor para de lê-lo.
    """
    blocos: list[list[Atribuicao]] = []
    for at in atribuicoes:
        chave = (at.procedencia, at.falante, at.suposicao)
        if blocos:
            ult = blocos[-1][0]
            if (ult.procedencia, ult.falante, ult.suposicao) == chave:
                blocos[-1].append(at)
                continue
        blocos.append([at])
    return blocos


def resumo(atribuicoes: Sequence[Atribuicao]) -> dict[str, Any]:
    """Contagem por procedência, em segmentos e em palavras.

    Palavras e segmentos separados porque eles discordam, e é a contagem de
    palavras que diz quanto do registro está sem nome.
    """
    seg = {p: 0 for p in PROCEDENCIAS}
    pal = {p: 0 for p in PROCEDENCIAS}
    for at in atribuicoes:
        seg[at.procedencia] += 1
        pal[at.procedencia] += len(at.texto.split())
    total_pal = sum(pal.values()) or 1
    return {
        "segmentos": seg,
        "palavras": pal,
        "total_segmentos": len(atribuicoes),
        "total_palavras": sum(pal.values()),
        "fracao_com_nome": round(
            sum(pal[p] for p in PUBLICAVEIS) / total_pal, 4),
    }
