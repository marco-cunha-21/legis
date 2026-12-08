"""Conta e resume o registro transcrito sem citar nenhuma pessoa.

Duração das sessões, quanto delas foi transcrito, termos mais frequentes e o
que o dado não sustenta. A atribuição de falante está em 0,750 de precisão
(`pesquisa/experimentos/diarizacao-aberta/README.md`, Fase 1) e o
erro dominante é estrutural, então nada que dependa de saber quem falou é
publicável; contar o que foi transcrito não depende disso.

A restrição que define o módulo: nenhuma pessoa é citada, nem vereador, nem
secretário, nem cidadão.

A armadilha é a lista de termos frequentes. Um nome próprio é uma palavra como
outra qualquer para um contador de frequência, e "os assuntos mais falados na
sessão" com um sobrenome no meio é atribuição por outro caminho: pior, porque
sem selo de procedência e sem link para o segundo do vídeo.

Duas camadas, que pegam populações diferentes
----------------------------------------------

1. Lista fechada (cadastro). Todo token de todo nome de vereador e de
entidade da cidade é bloqueado. É a invariante 1 aplicada de trás para frente:
se o falante só pode vir da lista fechada, o termo nunca pode vir dela.

Esta camada tem um custo, e ele é informado na página: apelido
parlamentar contém palavra comum. Um apelido com nome de lugar ou de profissão faz a
palavra comum, que é assunto, não pessoa, sair da lista de termos. Em Goiânia, sobre
as duas sessões que hoje entram na conta, são 21 tokens descartados pela
camada 1, e os que também aparecem em minúscula no meio de frase: isto é, os
que provavelmente eram assunto: são 3: `coronel`, `federal` e `saúde`.
(Este conjunto mudou em 2026-09-21: com a régua antiga, Goiânia contava só a
sessão de 13/08 e os descartes eram 3, nenhum deles em minúscula. A troca de
régua contou também a segunda sessão.) O projeto prefere perder o
assunto a arriscar o nome, e `Vocabulario.bloqueados_cadastro_minusculos` conta
quantos dos descartados aparecem no texto em minúscula no meio de frase: o
sinal de que ao menos parte das ocorrências era palavra comum.

2. Gate de maiúscula. O cadastro não alcança quem não está nele: cidadão,
autoridade estadual, servidor, homenageado de nome de rua. Para esses, o sinal
é ortográfico: o ASR capitaliza nome próprio. Um token é aceito apenas se
nunca aparece em maiúscula fora do início de frase, em nenhum lugar do corpus
da cidade. Uma única ocorrência capitalizada no meio de uma frase elimina o
termo, mesmo que ele apareça em minúscula cem vezes.

É deliberadamente assimétrico: ele derruba `cidade`, `estado`, `janeiro`,
`Itaperuna` e as siglas junto com os nomes. Trocar cobertura por silêncio é o
negócio que o projeto já declarou bom.

O que as camadas não pegam: quatro caminhos
-----------------------------------------------------

O primeiro estava escrito desde o começo; os outros três saíram de verificação
adversarial. Estão juntos de propósito: listar um só dava a entender que era o
único, e descrever cobertura parcial como total é a falha que este projeto
persegue nos números.

1. Nome em minúscula, fora do cadastro. A camada 2 lê ortografia e a 1 não
   conhece a pessoa. O filtro confia numa convenção de escrita do modelo, e
   o modelo é parte interessada.
2. Nome que só ocorre em começo de frase. `_varrer` pula o índice 0 de cada
   frase, então `cap` fica em 0 e o token passa por palavra comum. O ASR
   capitaliza o começo de cada segmento por padrão, o que torna o caminho largo.
3. A trava do build (`verificar_sem_pessoa`) não dobra acento. Ela casa a
   grafia do cadastro: `<nome com acento>` é bloqueado, `<nome sem acento>`, como o
   ASR costuma escrever: passa. Sobrenome isolado também passa.
4. Nome de outra cidade, em minúscula. Fechado: a camada 1 passou a usar o
   cadastro de todas as cidades do build (`outros`). Foi o único que valeu a
   pena fechar agora, porque o custo medido é zero termo publicado: ver o
   docstring de `vocabulario`.

O padrão é o mesmo nos quatro: cada camada é forte num eixo e cega nos outros, e
a soma parece cobertura. Os três que ficam têm a razão escrita em
`docs/portal.md`: fechar o 2 derrubaria quase todo termo, porque toda
palavra comum já começou uma frase; o 3 faria a trava reprovar o build legítimo
por causa de `saúde`, e trava que reprova build legítimo é desligada na semana
seguinte.

Os três que ficam não estão medidos, e medir exigiria referência humana, que é a
fila de sempre.

Contagem sobre o reconhecimento mede o que foi transcrito
----------------------------------------------------------

O modelo apaga trecho sem deixar sintoma: num teste com viés, 82 palavras
sumiram e as substituições até caíram. Uma contagem sobre
a saída do ASR não mede o que foi dito na sessão; mede o que sobrou depois de
duas perdas que não se veem (o trecho não transcrito e a palavra omitida). Esse
aviso vai onde o leitor vê o número, não só aqui.

Por isso toda contagem deste módulo vem acompanhada de:

- a fração da sessão que foi transcrita (o resto não entra em conta nenhuma);
- o modelo e o viés que produziram o texto contado;
- um caminho de volta aos trechos, e de cada trecho ao segundo do vídeo.
"""

from __future__ import annotations

import collections
import re
import unicodedata
from dataclasses import dataclass
from typing import Any, Mapping, Sequence

# Tamanho mínimo e presença mínima. "1 de 1 não é 100%" (`docs/operacao.md`): um
# termo que aparece num trecho só é palavra solta, não assunto da sessão.
MINIMO_LETRAS = 4
MINIMO_TRECHOS = 3
TOPO_PADRAO = 15

# Condições para afirmar que um tema cresceu. Declaradas antes de olhar o dado,
# para a decisão não ser tomada olhando o resultado.
MIN_SESSOES_POR_PERIODO = 4
MIN_COBERTURA_PARA_TENDENCIA = 0.80

_PALAVRA = re.compile(r"[A-Za-zÀ-ÿ][A-Za-zÀ-ÿ'’-]*")
_TOKEN_DOBRADO = re.compile(r"[a-zà-ÿ][a-zà-ÿ'’-]*")
_FIM_DE_FRASE = re.compile(r"(?<=[.!?…])\s+")

# Só o modelo de referência produz lista de termos. As transcrições do projeto
# incluem saídas do `tiny`, feitas para teste de pipeline, e uma contagem sobre
# elas devolve fragmento de palavra como se fosse assunto: numa sessão de Goiânia
# o segundo termo mais frequente era um nome próprio mal
# transcrito, que não é palavra. Publicar isso como "os temas da sessão" seria
# transformar defeito de ASR em notícia. A sessão continua publicada, com a
# transcrição que existe; o que não sai é a estatística de termo sobre ela.
MODELO_PUBLICAVEL = "large-v3"

# Palavras que não são assunto. Lista longa de propósito: com ~9 mil palavras de
# corpus, uma lista curta devolve "precisa", "pedir", "nessa" e "estar" como os
# temas da sessão, o que é ruído com aparência de medição. Inclui o protocolo do
# plenário ("nobre", "excelência", "vossa"), que é frequentíssimo e não é pauta.
PALAVRAS_VAZIAS = frozenset("""
a o e as os ao aos da do das dos de dele dela deles delas
um uma uns umas num numa nuns numas
que quem qual quais quando onde como porque porquê pois portanto porém
para pra pro por per com sem sob sobre entre até após desde contra
em no na nos nas num numa dentro fora perto longe
se sim nao não ja já la lá ali aqui ai aí acola além
isso isto aquilo esse essa esses essas este esta estes estas
nesse nessa nesses nessas neste nesta nestes nestas nisso nisto
desse dessa desses dessas deste desta destes destas disso disto
naquele naquela daquele daquela pelo pela pelos pelas
aquele aquela aqueles aquelas mesmo mesma mesmos mesmas
eu tu ele ela nos nós vos voce você voces vocês eles elas
meu minha meus minhas teu tua seu sua seus suas nosso nossa nossos nossas
lhe lhes me te si consigo comigo conosco
ser sou somos sao são era eram foi fomos foram sendo sido seja sejam fosse fossem
estar estou esta está estamos estao estão estava estavam esteve estiveram estando
ter tenho tem temos tinha tinham teve tiveram tendo tido tenha tenham
haver ha há havia houve houver hao hão
fazer faco faço faz fazemos fazia faziam fez fizeram fazendo feito feita
ir vou vai vamos vao vão ia iam foi indo
poder posso pode podem podia podiam pude puderam possa possam podendo
querer quero quer queremos queria queriam quis quiseram
dizer digo diz dizem dizia disse disseram dizendo dito dita
dar dou da dao dão dava davam deu deram dando dado dada
ver vejo ve vê veem veem via viam viu viram vendo visto
saber sei sabe sabem sabia sabiam soube souberam sabendo
vir venho vem vimos vinha vinham veio vieram vindo
ficar fico fica ficam ficava ficou ficaram ficando
passar passo passa passam passou passaram passando
falar falo fala falam falava falou falaram falando falado
chegar chego chega chegam chegou chegaram chegando
colocar coloco coloca colocar colocou colocaram
pedir peco peço pede pedem pedia pedindo pediu pediram pedido
precisar preciso precisa precisam precisava precisando precisou
achar acho acha acham achava achou
olhar olho olha olham olhando
deixar deixo deixa deixam deixou deixando
levar levo leva levam levou levando
trazer trago traz trazem trouxe trazendo
agradecer agradeco agradeço agradece agradecendo agradecido
parabenizar parabens parabéns
acontecer acontece acontecem aconteceu aconteceram acontecendo
receber recebo recebe recebem recebeu receberam recebendo recebido
apresentar apresento apresenta apresentam apresentou apresentando
entrar entra entram entrou entrando entrada
andar anda andam andou andando
morar mora moram morava morando
criar cria criam criou criando criado criada
indicar indica indicam indicou indicando
pagar paga pagam pagou pagando pago
estar esteja estejam
tornar torna tornou tornando
ficar fique fiquem
buscar busca buscam buscou buscando
usar usa usam usou usando
existir existe existem existia existindo
continuar continua continuam continuou continuando
entender entendo entende entendem entendeu entendendo
lembrar lembro lembra lembram lembrou lembrando
pensar penso pensa pensam pensando
sentir sinto sente sentem sentindo
viver vive vivem vivendo
gostar gosto gosta gostam gostaria gostando
ajudar ajuda ajudam ajudou ajudando
melhorar melhora melhoram melhorou melhorando
ouvir ouco ouço ouve ouvem ouvindo ouviu
alta alto altas altos baixo baixa
presente presentes presenca presença ausente
parte partes lado lados forma formas jeito maneira
caso casos ponto pontos coisa numero número
ninguem ninguém alguem alguém importante importantes
nobres colega colegas amigo amiga amigos amigas
gente pessoal povo cidadao cidadão cidadaos cidadãos
ate até
prezado prezada prezados prezadas caro cara caros caras
muito muita muitos muitas pouco pouca poucos poucas mais menos
todo toda todos todas cada algum alguma alguns algumas
nenhum nenhuma outro outra outros outras
tanto tanta tantos tantas tao tão tal tais
bem bom boa bons boas melhor pior grande grandes pequeno pequena
certo certa errado errada mesmo apenas so só ainda tambem também
agora hoje ontem amanha amanhã sempre nunca jamais logo cedo tarde
antes depois entao então assim aqui acima abaixo
dia dias semana semanas mes mês meses ano anos hora horas minuto minutos
tempo vez vezes momento hoje
coisa coisas gente pessoa pessoas
senhor senhora senhores senhoras excelencia excelência vossa nobre
vereador vereadora vereadores vereadoras presidente presidencia presidência
mesa diretora plenario plenário sessao sessão sessões sessoes camara câmara
palavra tribuna aparte ordem
obrigado obrigada desculpa desculpe favor
deus abencoe abençoe
sr sra dr dra prof profa
questao questão nada tudo algo
dois duas tres três quatro cinco seis sete oito nove dez cem mil
primeiro primeira segundo segunda terceiro terceira
""".split())


def dobrar(texto: str) -> str:
    """Minúscula sem acento. É a mesma regra da busca do site (`busca.js`).

    Tem de ser a mesma: a contagem publicada na página de números é definida
    como "quantos trechos a busca por este termo devolve", e um leitor que
    clica e conta tem de chegar ao mesmo número. Se as duas dobras
    divergirem, o número da página passa a ser uma afirmação que o próprio
    site desmente.
    """
    return "".join(
        c for c in unicodedata.normalize("NFD", texto)
        if not unicodedata.combining(c)
    ).lower()


def tokens_de_nomes(cad: Any) -> frozenset[str]:
    """Todo token de todo nome de pessoa do cadastro, nos dois escopos.

    Vereador do mandato vigente e entidade (ex-vereador, executivo, servidor)
    entram juntos: aqui a pergunta é quem pode ser nomeado sem querer, e não
    Quem pode falar. Topônimo fica de fora de propósito: é coisa, não
    pessoa, e o `tipo` do cadastro já garante isso.

    Não filtra partícula ("de", "da", "dos"): elas já são palavra vazia e o
    tamanho mínimo as corta de qualquer jeito.
    """
    fora: set[str] = set()
    for v in cad.vereadores:
        for n in v.nomes:
            fora |= set(dobrar(n).split())
    for ent in cad.config.entidades:
        for n in ent.nomes:
            fora |= set(dobrar(n).split())
    return frozenset(t for t in fora if t)


def _varrer(textos: Sequence[str]) -> tuple[
        collections.Counter, collections.Counter, dict[str, collections.Counter]]:
    """(capitalizados fora de início de frase, minúsculos, formas de superfície)."""
    cap: collections.Counter = collections.Counter()
    minusculo: collections.Counter = collections.Counter()
    superficie: dict[str, collections.Counter] = collections.defaultdict(
        collections.Counter)
    for texto in textos:
        for frase in _FIM_DE_FRASE.split(texto):
            palavras = _PALAVRA.findall(frase)
            for i, p in enumerate(palavras):
                chave = dobrar(p)
                superficie[chave][p.lower()] += 1
                if i == 0:
                    continue  # início de frase capitaliza tudo; não diz nada
                if p[0].isupper():
                    cap[chave] += 1
                else:
                    minusculo[chave] += 1
    return cap, minusculo, superficie


def tokens_do_trecho(texto: str) -> set[str]:
    """Palavras distintas do trecho, dobradas. Mesma quebra que a busca exata."""
    return set(_TOKEN_DOBRADO.findall(dobrar(texto)))


def contar_trechos(textos: Sequence[str], chave: str) -> int:
    """Em quantos trechos `chave` aparece como palavra inteira.

    Palavra inteira e não subcadeia, e a diferença não é detalhe: contando
    subcadeia, o corpus de Itaperuna devolve `pedi` em 19 trechos (porque está
    dentro de "pedido", "pedir", "pedindo") e `alta` em 8 (dentro de "falta").
    Os dois entrariam na lista de assuntos da sessão sem nunca terem sido ditos.

    A busca do site aceita `exato=1` para reproduzir esta mesma regra, de modo
    que o leitor que clica no número chegue ao mesmo número. Um número que o
    próprio site desmente quando o leitor confere é pior do que nenhum.
    """
    alvo = dobrar(chave)
    return sum(1 for t in textos if alvo in tokens_do_trecho(t))


@dataclass(frozen=True)
class Termo:
    """Um termo publicável e o caminho de volta aos trechos que o sustentam."""

    termo: str      # forma de exibição, com acento, minúscula
    chave: str      # forma dobrada: é ela que define a contagem
    trechos: int    # nº de trechos que a busca por `chave` devolve

    def para_json(self) -> dict[str, Any]:
        return {"termo": self.termo, "chave": self.chave, "trechos": self.trechos}


@dataclass(frozen=True)
class Vocabulario:
    """Os termos que sobraram, e a contabilidade do que foi descartado.

    Os descartes são parte do resultado, não sujeira de bastidor: uma lista de
    termos sem eles parece completa e não é. `bloqueados_cadastro_minusculos`
    é o número que mede o dano da camada 1: quantos descartados apareciam em
    minúscula no meio de frase, isto é, quantos eram provavelmente assunto.
    """

    termos: list[Termo]
    candidatos: int
    bloqueados_cadastro: int
    bloqueados_cadastro_minusculos: int
    bloqueados_maiuscula: int
    minimo_trechos: int
    total_trechos: int

    @property
    def bloqueados(self) -> int:
        return self.bloqueados_cadastro + self.bloqueados_maiuscula

    def para_json(self) -> dict[str, Any]:
        return {
            "termos": [t.para_json() for t in self.termos],
            "candidatos": self.candidatos,
            "bloqueados_cadastro": self.bloqueados_cadastro,
            "bloqueados_cadastro_minusculos": self.bloqueados_cadastro_minusculos,
            "bloqueados_maiuscula": self.bloqueados_maiuscula,
            "minimo_trechos": self.minimo_trechos,
            "total_trechos": self.total_trechos,
        }


@dataclass(frozen=True)
class Descartes:
    """Lista quem caiu em cada camada; usado pelos testes, nunca pelo site.

    Existe porque um filtro sem controle positivo é um filtro que ninguém sabe
    se dispara. O teste pede esta estrutura e
    exige ver nomes reais dentro dela; o gerador do site nunca a lê.
    """

    por_cadastro: tuple[str, ...] = ()
    por_maiuscula: tuple[str, ...] = ()
    por_cadastro_minusculos: tuple[str, ...] = ()


def vocabulario(cad: Any, textos: Sequence[str], *,
                outros: Sequence[Any] = (),
                minimo: int = MINIMO_TRECHOS,
                topo: int = TOPO_PADRAO) -> tuple[Vocabulario, Descartes]:
    """Termos mais frequentes, sem nenhuma pessoa dentro.

    `outros` são os cadastros das demais cidades do build. A camada 1 era só
    local, e um nome de parlamentar de outra Casa escrito em minúscula
    atravessava as três camadas. Não é hipótese distante: o mesmo sobrenome
    aparece em Casas diferentes, e o ASR de uma cidade transcreve o nome de
    quem foi citado de fora dela.

    O custo disso foi medido antes de ser aceito, porque uma lista maior derruba
    mais palavra comum: somando os 149 tokens de nome de Goiânia aos 58 de
    Itaperuna, os termos publicados que a lista alheia derrubaria são 0 de 15
    em Itaperuna e 0 de 15 em Goiânia. Com duas cidades o bloqueio cruzado é
    de graça.

    (O número de Goiânia era 0 de 11 antes de 2026-09-21, quando a régua de
    escolha de transcrição passou a preferir o modelo melhor e a cidade ganhou
    uma segunda sessão contável. O custo continua zero; o denominador mudou.)

    Com vinte cidades pode não ser, e o mecanismo é claro: a união de listas
    cresce e passa a conter palavra comum. `test_custo_do_bloqueio_cruzado`
    mede esse custo a cada execução, para que um aumento apareça.

    Devolve o vocabulário publicável e, à parte, quem caiu em cada camada. O
    segundo retorno não é usado pelo site: ele existe para o teste poder exigir
    que as camadas tenham disparado contra caso real.
    """
    cap, minusculo, superficie = _varrer(textos)

    bloqueio = set(tokens_de_nomes(cad))
    for outro in outros:
        bloqueio |= tokens_de_nomes(outro)
    vistos: collections.Counter = collections.Counter()
    for texto in textos:
        vistos.update(tokens_do_trecho(texto))

    candidatos = [c for c, n in vistos.items()
                  if n >= minimo and len(c) >= MINIMO_LETRAS
                  and c not in PALAVRAS_VAZIAS and any(x.isalpha() for x in c)]

    por_cadastro = sorted(c for c in candidatos if c in bloqueio)
    resto = [c for c in candidatos if c not in bloqueio]
    por_maiuscula = sorted(c for c in resto if cap[c] > 0)
    aceitos = [c for c in resto if cap[c] == 0]

    termos = sorted(
        (Termo(termo=(superficie[c].most_common(1)[0][0] if superficie[c] else c),
               chave=c, trechos=vistos[c])
         for c in aceitos),
        key=lambda t: (-t.trechos, t.termo),
    )[:topo]

    minusculos = tuple(c for c in por_cadastro if minusculo[c] > 0)
    voc = Vocabulario(
        termos=termos,
        candidatos=len(candidatos),
        bloqueados_cadastro=len(por_cadastro),
        bloqueados_cadastro_minusculos=len(minusculos),
        bloqueados_maiuscula=len(por_maiuscula),
        minimo_trechos=minimo,
        total_trechos=len(textos),
    )
    return voc, Descartes(tuple(por_cadastro), tuple(por_maiuscula), minusculos)


# ---------------------------------------------------------------------------
# Números de sessão: não vêm do reconhecimento de fala, por isso valem mais
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class NumerosSessao:
    """O que se sabe de uma sessão, separado por origem da evidência.

    `duracao_s` vem do metadado do vídeo e não passa pelo reconhecimento de
    fala: é a medida mais firme da página. `palavras` vem do reconhecimento e
    carrega as duas perdas que não se veem (trecho não transcrito e palavra
    omitida). O dataclass mantém as duas separadas para que não se misturem
    numa média.
    """

    cidade: str
    cidade_nome: str
    uf: str
    video_id: str
    titulo: str
    data: str
    url_video: str
    duracao_s: float          # metadado do vídeo
    trecho_inicio_s: float    # janela entregue ao ASR
    trecho_duracao_s: float   # idem: o que se pediu, não o que voltou
    transcrito_real_s: float  # do primeiro ao último segmento que voltou
    modelo: str
    vies: str
    segmentos: int            # do ASR
    palavras: int             # do ASR

    @property
    def cobertura(self) -> float:
        """Fração da sessão que está no registro: o que voltou, não o que se pediu.

        Media o que voltou, e a distinção não é acadêmica. Até 2026-09-21 esta
        propriedade dividia a janela entregue ao ASR pela duração do vídeo, e o
        número publicado superestimava:

            sDG9Po0Jjxw_tiny_0-3600   entregue 60,0 min   voltou 32,7 min
            sDG9Po0Jjxw_tiny_0-600    entregue 10,0 min   voltou 0: zero segmentos

        O arquivo do `tiny` declarava uma hora e o primeiro segmento dele
        começa aos 27 minutos. Contar aquilo como cobertura é afirmar que
        27 minutos de sessão estão no registro quando não há uma palavra deles.

        A omissão silenciosa não tem sintoma, e a cobertura calculada sobre a
        janela pedida também não mostrava.
        """
        if not self.duracao_s:
            return 0.0
        return min(1.0, self.transcrito_real_s / self.duracao_s)

    @property
    def rendimento(self) -> float | None:
        """Do que foi entregue ao ASR, quanto voltou como texto.

        É o sinal de omissão que a cobertura antiga engolia. Rendimento baixo
        significa áudio processado que não produziu transcrição: silêncio real
        na gravação, ou o modelo parando de transcrever. A métrica não
        distingue os dois; ela só recusa que a diferença passe despercebida.

        `None` quando não houve janela declarada, sem denominador não há
        fração, e devolver 0 seria inventar um alarme.
        """
        if not self.trecho_duracao_s:
            return None
        return min(1.0, self.transcrito_real_s / self.trecho_duracao_s)

    @property
    def palavras_por_minuto(self) -> float:
        """Palavras transcritas por minuto de janela transcrita.

        Mede o ritmo de fala menos o que o modelo omitiu. Serve de sinal
        grosseiro de omissão entre sessões comparáveis, e só disso.
        """
        if not self.trecho_duracao_s:
            return 0.0
        return self.palavras / (self.trecho_duracao_s / 60.0)

    def para_json(self) -> dict[str, Any]:
        return {
            "cidade": self.cidade, "video_id": self.video_id,
            "data": self.data, "titulo": self.titulo,
            "duracao_s": self.duracao_s,
            "trecho_inicio_s": self.trecho_inicio_s,
            "trecho_duracao_s": self.trecho_duracao_s,
            "transcrito_real_s": round(self.transcrito_real_s, 1),
            "cobertura": round(self.cobertura, 4),
            "rendimento": (round(self.rendimento, 4)
                           if self.rendimento is not None else None),
            "modelo": self.modelo, "vies": self.vies,
            "segmentos": self.segmentos, "palavras": self.palavras,
            "palavras_por_minuto": round(self.palavras_por_minuto, 1),
        }


@dataclass(frozen=True)
class Periodo:
    """Agregado de várias sessões. Soma só o que é somável."""

    sessoes: int
    cidades: int
    duracao_total_s: float
    transcrito_total_s: float
    palavras: int
    segmentos: int
    modelos: tuple[str, ...]
    vieses: tuple[str, ...]

    @property
    def cobertura(self) -> float:
        if not self.duracao_total_s:
            return 0.0
        return self.transcrito_total_s / self.duracao_total_s

    def para_json(self) -> dict[str, Any]:
        return {
            "sessoes": self.sessoes, "cidades": self.cidades,
            "duracao_total_s": self.duracao_total_s,
            "transcrito_total_s": self.transcrito_total_s,
            "cobertura": round(self.cobertura, 4),
            "palavras": self.palavras, "segmentos": self.segmentos,
            "modelos": list(self.modelos), "vieses": list(self.vieses),
        }


def periodo(numeros: Sequence[NumerosSessao]) -> Periodo:
    return Periodo(
        sessoes=len(numeros),
        cidades=len({n.cidade for n in numeros}),
        duracao_total_s=sum(n.duracao_s for n in numeros),
        transcrito_total_s=sum(n.transcrito_real_s for n in numeros),
        palavras=sum(n.palavras for n in numeros),
        segmentos=sum(n.segmentos for n in numeros),
        modelos=tuple(sorted({n.modelo for n in numeros})),
        vieses=tuple(sorted({n.vies for n in numeros})),
    )


# ---------------------------------------------------------------------------
# Tendência: a estatística que hoje não dá para calcular, e o detector que mostra isso
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Tendencia:
    """"Temas que cresceram", ou a lista do que falta para poder dizer isso.

    `possivel=False` quer dizer "não dá para perguntar", e não "nenhum tema
    cresceu": a segunda frase seria um zero, e zero sem controle positivo não
    é resultado. O controle positivo
    desta função está em `tests/test_estatistica.py`: com material que atende
    às condições, ela devolve `possivel=True` e uma lista de temas.
    """

    possivel: bool
    faltas: tuple[str, ...] = ()
    periodos: tuple[str, ...] = ()
    subiram: tuple[tuple[str, float, float], ...] = ()  # (termo, antes, depois)

    def para_json(self) -> dict[str, Any]:
        return {
            "possivel": self.possivel,
            "faltas": list(self.faltas),
            "periodos": list(self.periodos),
            "subiram": [{"termo": t, "antes": a, "depois": d}
                        for t, a, d in self.subiram],
        }


def _mes(data: str) -> str:
    return data[:7]


def tendencia(numeros: Sequence[NumerosSessao],
              vocabularios: Mapping[str, Vocabulario],
              *, min_sessoes: int = MIN_SESSOES_POR_PERIODO,
              min_cobertura: float = MIN_COBERTURA_PARA_TENDENCIA) -> Tendencia:
    """Temas que cresceram entre dois períodos da mesma cidade.

    As condições são declaradas antes de olhar o dado, e todas são sobre a
    comparabilidade, não sobre o tamanho do efeito:

    1. dois meses com pelo menos `min_sessoes` sessões cada; com menos, a
       diferença entre duas sessões é a diferença entre dois oradores;
    2. cobertura de transcrição ≥ `min_cobertura` em todas: comparar 9% de uma
       sessão com 42% de outra mede a janela, não a pauta;
    3. o mesmo modelo e o mesmo viés nos dois períodos: trocar o ASR no meio
       compara os modelos, não os meses (o mesmo viés muda o texto de forma
       diferente em regimes diferentes).

    Falhar qualquer uma devolve `possivel=False` com a falta nomeada. Não há
    caminho em que ela devolva tendência "parcial".
    """
    faltas: list[str] = []
    if not numeros:
        return Tendencia(False, ("não há sessão transcrita",))

    cidades = {n.cidade for n in numeros}
    if len(cidades) != 1:
        faltas.append(
            "a comparação só vale dentro de uma mesma Casa: pauta, ritual e "
            f"vocabulário mudam por cidade (aqui há {len(cidades)})"
        )

    por_mes: dict[str, list[NumerosSessao]] = collections.defaultdict(list)
    for n in numeros:
        por_mes[_mes(n.data)].append(n)

    aptos = {m: ss for m, ss in por_mes.items() if len(ss) >= min_sessoes}
    if len(aptos) < 2:
        maior = max((len(ss) for ss in por_mes.values()), default=0)
        faltas.append(
            f"são precisos 2 meses com ao menos {min_sessoes} sessões cada; "
            f"há {len(por_mes)} "
            + ("mês" if len(por_mes) == 1 else "meses")
            + f" com sessão transcrita, e o maior tem {maior} "
            + ("sessão" if maior == 1 else "sessões")
        )

    ruins = [n for n in numeros if n.cobertura < min_cobertura]
    if ruins:
        pior = min(n.cobertura for n in ruins)
        verbo = "tem" if len(ruins) == 1 else "têm"
        faltas.append(
            f"{len(ruins)} de {len(numeros)} sessões {verbo} menos de "
            f"{100 * min_cobertura:.0f}% do vídeo transcrito (a menor tem "
            f"{100 * pior:.1f}".replace(".", ",")
            + "%); a diferença mediria a janela, não a pauta"
        )

    combos = {(n.modelo, n.vies) for n in numeros}
    if len(combos) > 1:
        faltas.append(
            "o texto comparado veio de configurações diferentes de ASR ("
            + ", ".join(f"{m}/{v}" for m, v in sorted(combos))
            + "); a diferença mediria a configuração, não o mês"
        )

    # Vocabulário ausente é zero latente, e foi o defeito real: a página de
    # período chamava esta função com o mapa vazio. Enquanto o acervo não
    # atendia às outras condições, `possivel` era False por outro motivo e
    # ninguém via. No dia em que atendesse, a função devolveria `possivel=True`
    # com `subiram` vazio, e a página renderizaria uma tabela em branco sob
    # "Temas que cresceram": um zero publicado sem nada por trás.
    #
    # Sem vocabulário não há tema a comparar. Isso é falta de entrada, não
    # resultado, e tem de dizer o próprio nome.
    sem_voc = [n.video_id for n in numeros if n.video_id not in vocabularios]
    if sem_voc:
        faltas.append(
            f"{len(sem_voc)} de {len(numeros)} sessões não têm contagem de "
            "termo para comparar; sem ela não há tema, e uma comparação sobre "
            "o que falta devolveria uma tabela vazia com cara de resultado"
        )

    if faltas:
        return Tendencia(False, tuple(faltas))

    meses = sorted(aptos)
    antes, depois = meses[0], meses[-1]

    def densidade(mes: str) -> dict[str, float]:
        ss = aptos[mes]
        palavras = sum(n.palavras for n in ss) or 1
        acc: dict[str, float] = collections.defaultdict(float)
        for n in ss:
            voc = vocabularios.get(n.video_id)
            if not voc:
                continue
            for t in voc.termos:
                acc[t.termo] += t.trechos
        return {t: 1000.0 * v / palavras for t, v in acc.items()}

    d0, d1 = densidade(antes), densidade(depois)
    subiram = sorted(
        ((t, round(d0.get(t, 0.0), 3), round(v, 3))
         for t, v in d1.items() if v > d0.get(t, 0.0)),
        key=lambda x: x[2] - x[1], reverse=True,
    )[:10]
    return Tendencia(True, (), (antes, depois), tuple(subiram))


# ---------------------------------------------------------------------------
# O que não tem fonte nenhuma
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class SemFonte:
    """Estatística pedida para a qual não existe entrada no sistema.

    Distinta de `Tendencia(possivel=False)`: ali há dado e ele não basta; aqui
    não há dado nenhum. As duas viram a mesma frase para o leitor: "sem
    evidência", e pedem trabalhos opostos de quem for resolver.
    """

    assunto: str
    porque: str
    o_que_faltaria: tuple[str, ...]


SEM_FONTE: tuple[SemFonte, ...] = (
    SemFonte(
        assunto="Comissões que se reuniram, e as que não se reuniram",
        porque=(
            "o sistema não tem cadastro de comissões nem fonte de pauta. O "
            "YAML da cidade registra nome de comissão apenas como vocabulário "
            "do reconhecimento de fala — é uma lista de palavras a transcrever "
            "bem, não um registro de quem se reuniu. Dizer que uma comissão "
            "não se reuniu a partir da ausência dela no áudio de uma sessão "
            "plenária seria afirmar ausência a partir de silêncio, que é "
            "exatamente o que este site recusa fazer com pessoa."
        ),
        o_que_faltaria=(
            "um bloco `comissoes:` no cadastro da cidade, com composição datada",
            "a pauta ou a ata de cada reunião de comissão, que é fonte "
            "diferente da transmissão do plenário",
            "uma regra escrita de o que conta como reunião realizada",
        ),
    ),
    SemFonte(
        assunto="Proposições apresentadas, aprovadas e rejeitadas",
        porque=(
            "o resultado de uma votação não está no texto transcrito de forma "
            "recuperável, e inferi-lo da fala do plenário seria regra nova "
            "sobre texto degradado. O projeto já mediu o custo disso: nas "
            "cinco vezes em que um orador devolveu a palavra numa sessão, a "
            "fórmula que o regimento prevê não foi dita nenhuma vez — o "
            "vereador não devolve a palavra, ele se despede."
        ),
        o_que_faltaria=(
            "o sistema de proposições da Casa (SAPL ou equivalente), que é o "
            "registro oficial e não depende de ASR",
        ),
    ),
)
