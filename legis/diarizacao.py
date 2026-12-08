"""Atribuição por voz: a voz segmenta os turnos e o rito só dá o nome.

Construído e medido, não publicado: nada daqui entra em `legis/sitio.py` antes
do número contra a R2.

Na atribuição só pelo rito, o anúncio decide onde o turno começa e quem fala, e
o falante vale até o próximo anúncio. Quatro medições fecharam esse caminho: a
forma da frase não distingue o rito narrado (a ata lida em voz alta) do
executado; quem anuncia nem sempre é quem preside; quem preside nunca é
anunciado (nenhum acerto nas palavras da presidência); e o orador não devolve a
palavra, ele se despede. Nos quatro casos falta a mesma informação, a fronteira
do turno, que está na voz e não no texto.

Aqui a voz diz onde o turno começa e termina e quais turnos são da mesma
pessoa, e o rito diz que nome essa pessoa tem. Três regras:

1. Rito citado sem troca de voz não nomeia ninguém. Quando a ata é lida, o
   leitor recita "concedeu a palavra ao vereador X" e continua falando; quando
   o presidente concede de verdade, outra voz entra. A mesma frase tem dois
   efeitos, decididos fora do texto.
2. Conflito entre voz e rito vira `conflito: true`, nunca decisão silenciosa:
   acontece quando um anúncio nomeia X um agrupamento que outro já nomeou Y.
3. Impressão vocal só é gravada quando rito e voz concordam; agrupamento em
   conflito não vira referência de voz.

O módulo não nomeia quem preside: ninguém o anuncia, e a regra "quem anuncia
é o presidente" é proibida porque foi medida falsa. O ganho na presidência é
outro: com a voz segmentando, a fala de quem preside deixa de herdar o nome do
último anunciado (tipo 1) e sai `desconhecido` (tipo 3).

`TOLERANCIA_S` é a única constante e não foi calibrada: há uma só sessão
rotulada por falante, e calibrar e reportar nela mediria o ajuste contra ele
mesmo. `varrer_tolerancia` reporta a métrica ao longo de uma faixa, para que a
conclusão não dependa de um valor escolhido.

A diarização entra por interface (`Sequence[TurnoDeVoz]`), não por importação
do pyannote: o núcleo é testável sem baixar pesos, e trocar de diarizador é
trocar uma função.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable, Sequence

from legis.cadastro import Cadastro
from legis.procedencia import Atribuicao, anuncio_em

# Quanto tempo depois de um anúncio uma troca de voz ainda conta como "foi este
# anúncio que a causou". Não calibrado: ver o cabeçalho do módulo.
#
# O valor vem de uma observação de rito, não de ajuste: entre o fim do anúncio
# e a primeira palavra do orador há o tempo de ele chegar ao microfone. Cinco
# segundos cobre isso com folga em fala de plenário. `varrer_tolerancia`
# existe para mostrar que a conclusão não depende deste número.
TOLERANCIA_S = 5.0


@dataclass(frozen=True)
class TurnoDeVoz:
    """Um trecho contíguo de uma mesma voz, como a diarização o entrega.

    `cluster` é rótulo opaco do diarizador (`SPEAKER_00`), nunca um id do
    cadastro. A lista fechada da invariante 1 se aplica ao que sai daqui, não
    ao que entra.
    """

    inicio: float
    fim: float
    cluster: str

    @property
    def duracao(self) -> float:
        return self.fim - self.inicio


@dataclass
class Nomeacao:
    """O que o ritual afirmou sobre um agrupamento de voz."""

    cluster: str
    vereador_id: str
    ancora_s: float
    conflito: bool = False
    disputado_por: list[str] = field(default_factory=list)
    apoios: int = 1
    """Quantos anúncios distintos sustentam esta nomeação.

    `conflito is False` significa duas coisas diferentes que o código
    colapsava: "dois anúncios concordaram" e "só houve um anúncio, e
    ninguém o contradisse". Não é o mesmo estado epistêmico, e a diferença
    importa porque `impressoes_gravaveis` grava identidade que vale para
    todas as sessões seguintes da cidade.

    Um anúncio errado (há dois casos reais, em texto humano, que devolviam a
    pessoa errada) amarra o agrupamento limpo, deixa `conflito` em `False`, e
    a impressão vocal sai sob o id errado. O detector de conflito não pega,
    porque mede discordância entre anúncios e não erro de um anúncio.
    """


def _voz_em(turnos: Sequence[TurnoDeVoz], t: float) -> TurnoDeVoz | None:
    for v in turnos:
        if v.inicio <= t < v.fim:
            return v
    return None


def _primeira_troca_apos(turnos: Sequence[TurnoDeVoz], inicio_anuncio: float,
                         fim_anuncio: float,
                         tolerancia: float) -> TurnoDeVoz | None:
    """O turno de voz que começa na janela [início do anúncio, fim+tolerância].

    É isto que distingue ritual executado de ritual citado: executado é seguido
    de outra voz; citado não é seguido de nada.

    A janela abre no início do anúncio, não no fim, e o limite é fechado dos
    dois lados. As duas escolhas consertam o mesmo defeito, que um teste pegou:
    a fronteira do segmento do ASR e a fronteira da diarização não
    coincidem: são produzidas por modelos diferentes, um cortando por pausa
    e outro por mudança de voz. Com a janela aberta em `(fim, fim+tol]`, uma
    troca que a diarização situa exatamente no fim do segmento, ou poucos
    décimos antes dele, ficava de fora, e o anúncio virava não-evento por
    desalinhamento de régua em vez de por ausência de troca.

    O custo é aceitar uma troca que começou durante o próprio anúncio. Isso é
    o certo: quem concede a palavra costuma terminar a frase enquanto o orador
    já se aproxima, e o segmento do ASR tem ~5 s: a janela não engole turno
    anterior nenhum.
    """
    # Excluir o turno em que o próprio anúncio é dito. Sem isso a janela,
    # aberta no início do anúncio, captura a voz de quem anuncia e o nomeia com
    # o nome de quem ele acabou de chamar: o mesmo erro tipo 1 que a atribuição
    # só pelo rito comete, por outro caminho.
    corrente = _voz_em(turnos, inicio_anuncio)
    candidatos = [v for v in turnos
                  if inicio_anuncio <= v.inicio <= fim_anuncio + tolerancia
                  and v is not corrente]
    return min(candidatos, key=lambda v: v.inicio) if candidatos else None


# Teto de silêncio entre o anúncio e a primeira fala de quem foi chamado, na
# regra `ultima_fala`. É uma trava de sanidade, sem calibração.
# Meio minuto em silêncio depois de "com a palavra o vereador X" passa do
# tempo de chegar ao microfone: outra coisa está acontecendo, e nomear o que vem
# depois disso seria chutar. O dado de desenvolvimento (R1) mostrou 10,0 s.
TETO_SILENCIO_S = 30.0

CRITERIOS = ("janela", "ultima_fala")

# Quantos anúncios executados uma voz precisa ter feito para ser tratada como a
# voz que preside, e por isso não receber nome por anúncio. Não calibrado: é a
# mesma lógica de `MINIMO_APOIOS` (um evento pode ser acaso; dois são padrão).
# Um vereador comum que anuncia uma vez (acontece na R2) continua nomeável,
# porque quem anuncia nem sempre é quem preside.
MINIMO_ANUNCIOS_PRESIDENCIA = 2


def _troca_por_ultima_fala(vozes: Sequence[TurnoDeVoz],
                           segmentos: Sequence[dict[str, Any]],
                           k: int, teto_silencio: float = TETO_SILENCIO_S,
                           ) -> TurnoDeVoz | None:
    """O anúncio executado é a última coisa que quem anuncia diz.

    Regra estrutural, sem relógio de tolerância. Medida que a motivou (R1,
    desenvolvimento): os dois anúncios executados da R1 foram seguidos de
    10,0 s e 5,1 s de silêncio: o orador andando até o microfone. A janela
    de 5 s perdia os dois, o segundo por 0,1 s. Aumentar a janela seria
    trocar um número chutado por outro.

    O que a regra olha é a ordem, não o tempo:

      executado   "Vereador <nome>."  [silêncio]  outra voz
      recitado    "...solicitou ao primeiro secretário..."  a mesma voz segue

    Devolve o turno de quem entrou, ou None (não-evento) se:
      - quem anunciou volta a falar antes de outra voz entrar (recitado);
      - o silêncio até a outra voz passa de `teto_silencio`;
      - não há fala depois.

    Turnos `CURTO_*` (sem vetor de voz, rótulo único) são transparentes: não
    contam como troca e não são nomeados. Um "obrigado" de meio segundo entre
    o anúncio e o discurso não pode capturar o nome: o rótulo dele é único e
    o nome morreria ali, sem chegar ao discurso.
    """
    seg = segmentos[k]
    corrente = _voz_em(vozes, float(seg["inicio"]))
    if corrente is None:
        return None
    fim_anuncio = float(seg.get("fim", seg["inicio"]))
    for prox in segmentos[k + 1:]:
        t = float(prox["inicio"])
        v = _voz_em(vozes, t)
        if v is None or v.cluster.startswith("CURTO_"):
            continue
        if v.cluster == corrente.cluster:
            return None            # quem anunciou seguiu falando: recitado
        if t - fim_anuncio > teto_silencio:
            return None            # silêncio longo demais para ser a mesma cena
        return v
    return None


def nomear_clusters(cad: Cadastro, vozes: Sequence[TurnoDeVoz],
                    segmentos: Sequence[dict[str, Any]],
                    data: dt.date | dt.datetime | str,
                    tolerancia: float = TOLERANCIA_S,
                    criterio: str = "janela",
                    minimo_presidencia: int = MINIMO_ANUNCIOS_PRESIDENCIA,
                    ) -> tuple[dict[str, Nomeacao], list[dict[str, Any]]]:
    """Casa anúncios do ritual com agrupamentos de voz.

    Devolve `(nomeacoes por cluster, nao_eventos)`. Um anúncio que não é
    seguido de troca de voz entra em `nao_eventos` e não nomeia ninguém:
    é a regra 1.
    """
    if criterio not in CRITERIOS:
        raise ValueError(f"criterio desconhecido: {criterio!r} (use {CRITERIOS})")
    nomeacoes: dict[str, Nomeacao] = {}
    nao_eventos: list[dict[str, Any]] = []
    eventos: list[tuple[dict[str, Any], str, TurnoDeVoz | None, TurnoDeVoz]] = []
    ordem = sorted(range(len(segmentos)),
                   key=lambda i: float(segmentos[i]["inicio"]))
    segmentos = [segmentos[i] for i in ordem]

    for k, seg in enumerate(segmentos):
        texto = (seg.get("texto") or "").strip()
        anunciado = anuncio_em(cad, texto, data)
        if not anunciado:
            continue
        t_ini = float(seg["inicio"])
        t_fim = float(seg.get("fim", t_ini))
        # Quem disse o anúncio precisa ter voz identificável. Se o próprio
        # segmento do anúncio é curto (sem vetor, rótulo único), a "voz
        # corrente" vira esse rótulo de um segmento só, e então qualquer voz
        # seguinte, inclusive o leitor que só continuou lendo, conta como
        # troca. A regra 1 deixa de ser aplicável, e o certo é não-evento.
        # Pego pela auditoria independente de 2026-10-07 (contraexemplo 1):
        # anúncio recitado em segmento de 0,9 s batizava o leitor.
        voz_do_anuncio = _voz_em(vozes, t_ini)
        if voz_do_anuncio is not None and voz_do_anuncio.cluster.startswith("CURTO_"):
            nao_eventos.append({
                "segundo": t_ini, "anunciou": anunciado, "texto": texto[:120],
                "voz_corrente": voz_do_anuncio.cluster,
                "motivo": "anúncio em segmento curto: voz de quem anuncia não "
                          "é identificável, regra 1 inaplicável"})
            continue
        if criterio == "ultima_fala":
            proximo = _troca_por_ultima_fala(vozes, segmentos, k)
        else:
            proximo = _primeira_troca_apos(vozes, t_ini, t_fim, tolerancia)

        if proximo is None:
            # Ritual citado: ninguém entrou depois. Não-evento.
            quem_falava = _voz_em(vozes, float(seg["inicio"]))
            nao_eventos.append({
                "segundo": float(seg["inicio"]),
                "anunciou": anunciado,
                "texto": texto[:120],
                "voz_corrente": quem_falava.cluster if quem_falava else None,
                "motivo": "nenhuma troca de voz na janela — ritual citado, "
                          "não executado",
            })
            continue

        eventos.append((seg, anunciado, voz_do_anuncio, proximo))

    # --- trava da presidência: quem preside nunca é anunciado ---------------
    #
    # Uma voz que executou >= MINIMO_ANUNCIOS_PRESIDENCIA anúncios está
    # exercendo a presidência. Se um anúncio aponta para ela como "a próxima
    # voz", o diarizador provavelmente fundiu quem preside com o orador, e o
    # nome valeria para toda a fala de quem preside.
    #
    # Foi o que a auditoria independente de 2026-10-07 achou na R2: VOZ_03
    # juntava o presidente (636 palavras) e um vereador, e só não
    # virou 636–726 palavras de tipo 1 porque o anúncio de um vereador não
    # resolveu. Uma falha de nomear escondia uma falha do diarizador.
    #
    # Isto difere da regra proibida "o anunciante é o presidente": aquela dá um
    # nome, esta só recusa dar. Recusar é sempre permitido, porque é a
    # troca de tipo 1 por tipo 3. E a contagem é feita na sessão inteira antes
    # de qualquer nomeação, porque os anúncios de quem preside podem vir depois
    # do evento que o nomearia.
    anuncios_por_voz: dict[str, int] = {}
    for _seg, _an, voz_a, prox in eventos:
        if voz_a is not None:
            anuncios_por_voz[voz_a.cluster] = anuncios_por_voz.get(voz_a.cluster, 0) + 1

    for seg, anunciado, voz_a, proximo in eventos:
        if anuncios_por_voz.get(proximo.cluster, 0) >= minimo_presidencia:
            nao_eventos.append({
                "segundo": float(seg["inicio"]), "anunciou": anunciado,
                "texto": (seg.get("texto") or "")[:120],
                "voz_corrente": voz_a.cluster if voz_a else None,
                "motivo": f"a voz seguinte executou "
                          f"{anuncios_por_voz[proximo.cluster]} anúncios — é quem "
                          "preside, e quem preside nunca é anunciado; "
                          "provável fusão de vozes pelo diarizador"})
            continue
        ja = nomeacoes.get(proximo.cluster)
        if ja is None:
            nomeacoes[proximo.cluster] = Nomeacao(
                proximo.cluster, anunciado, float(seg["inicio"]))
        elif ja.vereador_id != anunciado:
            # Invariante 6: conflito nunca se resolve em silêncio.
            ja.conflito = True
            if anunciado not in ja.disputado_por:
                ja.disputado_por.append(anunciado)
        else:
            # Segundo anúncio dizendo a mesma coisa. É corroboração, e é o
            # que distingue "ninguém contradisse" de "outro anúncio
            # confirmou". Acontece naturalmente quando o orador volta à
            # palavra: o agrupamento de voz é o mesmo e o rito o nomeia de
            # novo, que é justamente o ganho central da inversão.
            ja.apoios += 1

    return nomeacoes, nao_eventos


def atribuir_por_voz(cad: Cadastro, vozes: Sequence[TurnoDeVoz],
                     segmentos: Sequence[dict[str, Any]],
                     data: dt.date | dt.datetime | str,
                     tolerancia: float = TOLERANCIA_S,
                     criterio: str = "janela") -> list[Atribuicao]:
    """Atribuições com a voz segmentando e o ritual nomeando.

    O nome vale para todo o agrupamento, inclusive nos retornos posteriores da
    mesma voz. É o ganho sobre a atribuição só pelo rito, onde o nome valia até o
    próximo anúncio e a volta do mesmo orador saía errada.

    Agrupamento sem nomeação, ou com nomeação em conflito, sai `desconhecido`.
    Nunca `propagado`: não há palpite a propagar quando a voz já disse que é
    outra pessoa.
    """
    nomeacoes, _ = nomear_clusters(cad, vozes, segmentos, data, tolerancia,
                                   criterio=criterio)
    saida: list[Atribuicao] = []

    for seg in segmentos:
        inicio = float(seg["inicio"])
        fim = float(seg.get("fim", inicio))
        texto = (seg.get("texto") or "").strip()
        suspeito = bool(seg.get("suspeito"))
        voz = _voz_em(vozes, inicio)
        nom = nomeacoes.get(voz.cluster) if voz else None

        if nom is None or nom.conflito:
            saida.append(Atribuicao(
                inicio, fim, texto, "desconhecido",
                conflito=bool(nom and nom.conflito), suspeito=suspeito))
        else:
            saida.append(Atribuicao(
                inicio, fim, texto, "voz", falante=nom.vereador_id,
                ancora_s=nom.ancora_s, suspeito=suspeito))
    return saida


MINIMO_APOIOS = 2
"""Anúncios concordantes exigidos para gravar uma impressão vocal.

Dois, não um. A impressão vocal é a única coisa no sistema que atravessa
sessões: errá-la contamina tudo o que vier depois, e nada no material
posterior denuncia o erro: a voz sai com o nome errado, com
procedência `voz`, que é publicável.

Um anúncio sozinho é uma afirmação, sem corroboração: há dois anúncios reais,
em texto humano, que devolviam a pessoa errada com `conflito is False`. Exigir
dois é o veto de ambiguidade (invariante 3) aplicado à impressão vocal.

O custo é rendimento: sessão em que cada orador fala uma vez só não grava
impressão nenhuma. Esse é o resultado correto, e o rendimento
volta sozinho quando o orador retorna à palavra, porque aí o mesmo
agrupamento recebe um segundo anúncio.
"""


def impressoes_gravaveis(nomeacoes: dict[str, Nomeacao],
                         minimo_apoios: int = MINIMO_APOIOS,
                         ) -> dict[str, str]:
    """Cluster -> vereador, só onde o ritual corrobora e a voz concorda.

    Duas condições, e são independentes:

    1. sem conflito: nenhum outro anúncio disse coisa diferente;
    2. `apoios >= minimo_apoios`: alguém disse a mesma coisa duas vezes.

    A primeira sozinha não basta, e era o que o código fazia. Ausência de
    contradição não é confirmação: num agrupamento com um único anúncio não
    há contradição possível, e o erro passa limpo.

    `minimo_apoios=1` reproduz o comportamento anterior, e existe para que a
    comparação entre as duas políticas seja medida no mesmo commit, com as
    duas rodadas lado a lado. Não é para produção.
    """
    return {c: n.vereador_id for c, n in nomeacoes.items()
            if not n.conflito and n.apoios >= minimo_apoios}


def varrer_tolerancia(cad: Cadastro, vozes: Sequence[TurnoDeVoz],
                      segmentos: Sequence[dict[str, Any]],
                      data: dt.date | dt.datetime | str,
                      faixa: Iterable[float] = (1, 2, 3, 5, 8, 12, 20),
                      ) -> list[dict[str, Any]]:
    """A métrica ao longo da tolerância, para a conclusão não depender dela.

    Substitui a calibração que não pode ser feita hoje: com uma única sessão
    rotulada, ajustar `TOLERANCIA_S` nela e reportar nela é vazamento. Uma
    varredura que mostre o resultado estável numa faixa larga diz mais que um
    valor escolhido a dedo, e se ele não for estável, isso é o achado.
    """
    fora = []
    for tol in faixa:
        nom, nao_ev = nomear_clusters(cad, vozes, segmentos, data, tol)
        fora.append({
            "tolerancia_s": tol,
            "clusters_nomeados": len(nom),
            "em_conflito": sum(1 for n in nom.values() if n.conflito),
            "nao_eventos": len(nao_ev),
        })
    return fora


# ---------------------------------------------------------------------------
# A credencial, e por que ela é verificada antes e não durante
# ---------------------------------------------------------------------------
#
# Os modelos do pyannote são gated, e a falha de credencial tem três estados
# que se parecem quando vistos de longe:
#
#   sem credencial          -> HTTP 401
#   credencial sem aceite   -> HTTP 403  ("not in the authorized list")
#   credencial com aceite   -> download
#
# `model_info` responde para cliente anônimo, porque repositório `gated=auto`
# expõe metadado a qualquer um; alcançar o repositório não prova autorização.
#
# O risco é o job agendado: se a credencial expirar e a renovação exigir
# navegador, a falha aconteceria dentro do pyannote, que devolveria exceção de
# rede ou diarização vazia. Diarização vazia é indistinguível de "ninguém
# falou" e produziria uma sessão inteira `desconhecido` com cara de resultado.
# Ferramenta ausente é erro, não resultado negativo.

class ErroCredencial(Exception):
    """Credencial ausente, sem aceite, ou expirada. Nunca vira diarização vazia."""


MODELOS_EXIGIDOS = ("pyannote/speaker-diarization-3.1", "pyannote/segmentation-3.0")


def verificar_credencial(modelos: Sequence[str] = MODELOS_EXIGIDOS
                         ) -> dict[str, Any]:
    """Diagnostica os três estados antes de tentar diarizar.

    Devolve um dicionário com o estado de cada eixo. Não levanta: quem chama
    decide. `carregar_pipeline` levanta.
    """
    from huggingface_hub import HfApi, hf_hub_download

    estado: dict[str, Any] = {"autenticado": False, "usuario": None,
                              "modelos": {}, "pronto": False}
    try:
        estado["usuario"] = HfApi().whoami()["name"]
        estado["autenticado"] = True
    except Exception as e:
        estado["erro_autenticacao"] = f"{type(e).__name__}: {str(e)[:200]}"
        return estado

    for m in modelos:
        try:
            hf_hub_download(m, "config.yaml")
            estado["modelos"][m] = "ok"
        except Exception as e:
            codigo = "403" if "403" in str(e) else ("401" if "401" in str(e) else "?")
            estado["modelos"][m] = (
                "sem_aceite" if codigo == "403" else
                "sem_credencial" if codigo == "401" else
                f"{type(e).__name__}"
            )
    estado["pronto"] = all(v == "ok" for v in estado["modelos"].values())
    return estado


def carregar_pipeline(dispositivo: str = "mps"):
    """Instancia o pipeline do pyannote, local, ou levanta com diagnóstico.

    Três eixos, verificados em ordem, porque um não prova o outro:
    autenticar, ter aceite, e conseguir instanciar. Já erramos lendo o primeiro
    como prova do segundo.
    """
    est = verificar_credencial()
    if not est["autenticado"]:
        raise ErroCredencial(
            "sem credencial do HuggingFace. Em execução interativa: "
            "`.venv/bin/hf auth login`. Em execução AGENDADA, use token "
            "estático (hf.co/settings/tokens) em `HF_TOKEN` — token de sessão "
            "pode exigir navegador para renovar, e às 3h não há ninguém. "
            f"Detalhe: {est.get('erro_autenticacao')}"
        )
    faltam = [m for m, v in est["modelos"].items() if v != "ok"]
    if faltam:
        raise ErroCredencial(
            f"autenticado como {est['usuario']}, mas sem ACEITE em: {faltam}. "
            "Autenticar e ter aceite são eixos diferentes — o servidor responde "
            "401 no primeiro caso e 403 no segundo. Aceite as condições em "
            "huggingface.co/<modelo> e rode de novo."
        )

    import torch
    from pyannote.audio import Pipeline

    pipe = Pipeline.from_pretrained(MODELOS_EXIGIDOS[0])
    if pipe is None:
        raise ErroCredencial(
            "Pipeline.from_pretrained devolveu None. O pyannote engole o erro "
            "de acesso e devolve None em vez de levantar — e `None` usado "
            "adiante viraria diarização vazia, que é indistinguível de "
            "'ninguém falou'."
        )
    if dispositivo == "mps" and torch.backends.mps.is_available():
        pipe.to(torch.device("mps"))
    elif dispositivo != "cpu":
        pipe.to(torch.device("cpu"))
    return pipe


def diarizar(caminho_audio: "Path | str", pipeline=None,
             dispositivo: str = "mps") -> list[TurnoDeVoz]:
    """Áudio -> turnos de voz, rodando local.

    Não devolve lista vazia por falha: falha levanta. Uma sessão inteira sem
    turno de voz é resultado possível (áudio mudo) e é indistinguível de erro
    de credencial se o erro for engolido: por isso ele não é.
    """
    from pathlib import Path as _P

    caminho = _P(caminho_audio)
    if not caminho.exists():
        raise ErroCredencial(f"áudio não encontrado: {caminho}")
    pipe = pipeline if pipeline is not None else carregar_pipeline(dispositivo)
    saida = pipe(str(caminho))
    return [TurnoDeVoz(t.start, t.end, rotulo)
            for t, _, rotulo in saida.itertracks(yield_label=True)]
