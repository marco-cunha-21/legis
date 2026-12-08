"""Gera o site estático das sessões transcritas de cada câmara.

Gera um site estático: uma seção por cidade, uma página por sessão com
transcrição, timestamp e link para o segundo do vídeo, e busca por assunto.
Zero dependência além da biblioteca padrão: o projeto fixa versões exatas, e
acrescentar um motor de template para produzir HTML previsível seria pagar com
superfície de risco por conveniência de sintaxe.

Não há página por vereador. Ela existiu e foi removida depois de medida: com
atribuição publicável em 2 de 13 vereadores, 11 das 13 páginas nasciam vazias,
inclusive a de uma vereadora que falou 742 palavras na sessão e cuja página
dizia "nenhuma fala registrada". Uma página vazia afirma ausência; uma página
que não existe não afirma nada.

O visitante que abre uma página com o nome de alguém no título e não encontra
fala nenhuma conclui que a pessoa não falou. Isso é uma afirmação falsa sobre
uma pessoa real, publicada sob o nome dela: a mesma família de dano que
atribuir fala errada, por omissão em vez de comissão. O projeto recusa as duas.

Volta quando a atribuição por voz estiver validada e a página tiver conteúdo
que sustente o título.

O que este gerador não faz, que é o ponto dele:

    O site não afirma quem falou.

A atribuição automática está em 0,750 de precisão no melhor caso medido
(`pesquisa/experimentos/diarizacao-aberta/README.md`, Fase 1), e o
erro dominante é estrutural: quem preside nunca é anunciado e sai com o nome de
outra pessoa. Publicar esse palpite como nome seria colocar palavra na boca de
alguém, que é o defeito que este projeto trata como o pior possível.

Daí a regra, que vale no tipo e de novo na trava:

    Nome só aparece com procedência `ritual` ou `voz`. Procedência fraca
    aparece sem nome, não com nome duvidoso.

`verificar_pagina` reprova o build se um segmento `propagado` ou `desconhecido`
sair com nome. Ela roda sobre o HTML já renderizado, não sobre a estrutura que o
produziu, porque uma trava que lê a mesma estrutura que ela deveria vigiar não
vigia nada: seria um detector que nunca dispara. A
trava tem controle positivo em `tests/test_sitio.py`.

Ficam fora da v1 a audiência pública, porque dado pessoal de cidadão comum
exige uma política antes de ser indexado, e o clipe de áudio.

Uso:
    python -m legis.sitio construir                 # todas as cidades com sessão
    python -m legis.sitio construir --cidade itaperuna --saida site/dist
"""

from __future__ import annotations

import argparse
import datetime as dt
import html
import json
import logging
import re
import shutil
import sys
import urllib.parse
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Sequence

from legis.armazenamento import RAIZ_DADOS, Armazem
from legis.cadastro import Cadastro
from legis.clipes import Clipe, ErroClipe, clipes_de_sessao
from legis.ordem_do_dia import (
    Deliberacao,
    ErroOrdemDoDia,
    LeituraDaAta,
    ler_ata,
)
from legis.estatistica import (
    MODELO_PUBLICAVEL,
    SEM_FONTE,
    NumerosSessao,
    Termo,
    Tendencia,
    Vocabulario,
    periodo,
    tendencia,
    vocabulario,
)
from legis.procedencia import (
    PROCEDENCIAS,
    PUBLICAVEIS,
    Atribuicao,
    atribuir,
    resumo,
    turnos,
)

log = logging.getLogger(__name__)

SAIDA_PADRAO = Path("site/dist")
RAIZ_CIDADES = Path("dados/cidades")

# Viés de transcrição preferido. `hotwords` é o default estabelecido por McNemar
# exato (p = 0,01182) para recall de nome de vereador, que é o que a atribuição
# usa. Ele degrada WER global e nome livre, ver a tabela em docs/invariantes.md, e essa
# troca está reportada na página da sessão, não escondida.
VIES_PREFERIDO = ("hotwords", "comprompt", "semprompt")

# Ordem de preferência entre modelos, do melhor para o pior. Modelo fora desta
# lista, e o `desconhecido` que `modelo_da_transcricao` devolve quando o nome
# do arquivo não traz o campo: fica abaixo de todos, inclusive do `tiny`.
#
# Ficar abaixo do `tiny` não é dizer que um modelo desconhecido é pior que o
# `tiny`. É recusar ordená-lo por um posto que ninguém mediu: preferir um
# arquivo cujo modelo não se sabe seria escolher a transcrição publicada por
# palpite, e a página passaria a dizer "transcrita com `desconhecido`". O custo
# disso hoje é zero [medido]: nenhum arquivo do acervo com janela no nome
# deixa de nomear o modelo (`test_nenhum_arquivo_do_acervo_tem_modelo_desconhecido`).
ORDEM_MODELOS = ("large-v3", "large-v2", "large", "medium", "small", "base", "tiny")

_DATA_NO_TITULO = re.compile(r"(\d{2})/(\d{2})/(\d{4})")
# Trechos de áudio da Câmara dos Deputados não têm data no título; a data da
# gravação vai na URL: ...hrInicio=2025,7,02,15,56,00...
_DATA_NA_URL = re.compile(r"hrInicio=(\d{4}),(\d{1,2}),(\d{1,2}),")
_BLOCO_FALA = re.compile(
    r'<article class="fala"[^>]*data-procedencia="(?P<proc>[a-z]+)"[^>]*>'
    r'(?P<corpo>.*?)</article>',
    re.DOTALL,
)
# `[^>]*` e não `>` fechado: quando a linha ganhou `id="t627"`, a versão
# estreita parou de casar, o texto falado deixou de ser excluído da varredura
# e a trava reprovou a página real por um nome que estava na fala. A trava
# acusou certo; o recorte é que estava errado.
# O grupo de captura preserva a tag de abertura, e isso conserta um buraco real.
#
# A versão anterior apagava o elemento inteiro, atributos incluídos, antes de
# procurar nome. Resultado: `<p class="texto" title="provavelmente Fulano
# Exemplo">` passava na trava, e blocos `propagado` podiam publicar um nome que
# o leitor vê ao passar o mouse.
#
# `docs/portal.md` afirmava que a área verificada incluía atributos. Não
# incluía. O controle positivo que existia exercitava o `title` no `div.cab`,
# um elemento acima: a prova cobria um caso, e a documentação afirmava a
# família inteira.
#
# Agora só o conteúdo da fala sai da varredura. A tag de abertura fica, e com
# ela todo atributo que alguém pense em usar para "ajudar o leitor".
_TEXTO_FALADO = re.compile(r'(<p class="texto"[^>]*>).*?</p>', re.DOTALL)
_SPAN_FALANTE = re.compile(r'<span class="falante">(?P<nome>.*?)</span>', re.DOTALL)


class ErroSitio(Exception):
    """Falha de construção. O build para; não publica meio certo."""


# ---------------------------------------------------------------------------
# Carga
# ---------------------------------------------------------------------------

@dataclass
class SessaoSite:
    """Uma sessão pronta para virar página."""

    cidade: str            # slug
    cidade_nome: str
    uf: str
    video_id: str
    titulo: str
    data: str              # AAAA-MM-DD
    url_video: str
    duracao_s: float
    vies: str
    modelo: str
    trecho_inicio_s: float
    trecho_duracao_s: float
    atribuicoes: list[Atribuicao]
    sha256_original: str | None

    @property
    def cobre_sessao_inteira(self) -> bool:
        if not self.duracao_s:
            return False
        coberto = self.trecho_duracao_s
        return coberto >= self.duracao_s - 5 and self.trecho_inicio_s <= 5

    @property
    def transcrito_real_s(self) -> float:
        """Do primeiro ao último segmento que o ASR de fato produziu.

        Diferente de `trecho_duracao_s`, que é a janela entregue. Os dois
        divergem quando o modelo recebe áudio e não devolve texto, e divergem
        muito: um arquivo do acervo declara 60 min e seu primeiro segmento
        começa aos 27. Ver `NumerosSessao.cobertura`.
        """
        if not self.atribuicoes:
            return 0.0
        return self.atribuicoes[-1].fim - self.atribuicoes[0].inicio

    @property
    def resumo(self) -> dict[str, Any]:
        return resumo(self.atribuicoes)


def data_da_sessao(sessao: dict[str, Any]) -> str:
    """AAAA-MM-DD da sessão: do título ("Dia: 28/05/2026"), da publicação ou,
    nos trechos de áudio da Câmara dos Deputados, da URL de gravação.

    Falha alto se não der para determinar: a data escolhe o mandato vigente
    (invariante 2), e errar nela é resolver falante contra a legislatura errada.
    """
    m = _DATA_NO_TITULO.search(sessao.get("titulo") or "")
    if m:
        d, mes, a = m.groups()
        return f"{a}-{mes}-{d}"
    pub = str(sessao.get("publicado_em") or "")
    if re.fullmatch(r"\d{8}", pub):
        return f"{pub[:4]}-{pub[4:6]}-{pub[6:]}"
    m = _DATA_NA_URL.search(str(sessao.get("url") or ""))
    if m:
        a, mes, d = (int(x) for x in m.groups())
        return f"{a:04d}-{mes:02d}-{d:02d}"
    raise ErroSitio(
        f"sessão {sessao.get('video_id')!r}: não consegui determinar a data. "
        "Sem data não há escopo de mandato, e sem escopo a resolução de "
        "falante é contra a lista errada."
    )


def posto_do_modelo(modelo: str) -> int:
    """Posto do modelo na ordem de preferência. Desconhecido fica em último."""
    if modelo in ORDEM_MODELOS:
        return len(ORDEM_MODELOS) - ORDEM_MODELOS.index(modelo)
    return 0


def escolher_transcricao(caminhos: Sequence[Path],
                         video_id: str) -> tuple[Path, str]:
    """A melhor transcrição disponível e o viés dela.

    Ordem de preferência, nesta ordem e sem exceção:

        1. o modelo melhor (`ORDEM_MODELOS`);
        2. empatando o modelo, a janela mais longa;
        3. empatando também a janela, o viés de maior prioridade.

    O primeiro critério mudou em 2026-09-21, e a tabela de `docs/portal.md`
    foi refeita na mesma mudança: trocar esta função sem refazer aquela tabela
    deixaria o documento afirmando números de uma régua que não existe mais, e
    nada no `git diff` denunciaria.

    Por que o modelo vem antes da janela, que é a decisão de fato

    Os dois eixos não medem a mesma coisa. A janela mede quanto da sessão está
    no registro; o modelo mede o quanto daquilo está certo. Publicar a janela
    longa de um modelo pior troca texto certo por mais texto, e o projeto já
    decidiu essa troca na direção contrária, duas vezes escritas:

    - cobertura perdida se recupera reprocessando o áudio guardado (invariante
      8); texto errado já foi publicado e já foi lido. É a mesma assimetria de
      custo de reparo que manda trocar erro tipo 1 por tipo 3;
    - o `tiny` não produz texto obviamente quebrado, produz texto fluente e
      errado. Mais cobertura de um modelo
      assim é mais afirmação errada publicada, não mais registro.

    E o projeto já tratava essa saída como imprópria: sessão fora do modelo de
    referência já não recebia contagem de termo. A escolha antiga
    publicava como transcrição principal exatamente o arquivo que a estatística
    se recusava a contar. Isto aqui é as duas pontas passarem a dizer o mesmo.

    De que isso depende, e por que não virou limiar

    Não é óbvio em todo caso: um `large-v3` de 30 s contra um `tiny` da sessão
    inteira é uma escolha diferente desta. A regra continua simples de
    propósito. Uma regra com limiar ("prefira a janela longa se ela for N vezes
    maior") tem um N que ninguém mediu, e constante inventada é a mudança de
    arquitetura que o `docs/invariantes.md` proíbe antes de saber qual métrica está ruim.
    Enquanto não houver esse número, o caso extremo aparece na cobertura que a
    própria página publica, e aí é decisão, com o dado na mão.

    O `video_id` passou a ser obrigatório porque o modelo é lido do nome do
    arquivo e o id contém `_` (`KlZ_1WKUGsg`): quebrar o nome sem conhecer o
    prefixo devolveria `1WKUGsg` como nome de modelo. Ver
    `modelo_da_transcricao`.
    """
    def chave(p: Path) -> tuple[int, float, int]:
        m = re.search(r"_(\d+)-(\d+)_([a-z]+)\.json$", p.name)
        if not m:
            return (-1, 0.0, -1)
        dur = float(m.group(2))
        vies = m.group(3)
        pri = (len(VIES_PREFERIDO) - VIES_PREFERIDO.index(vies)
               if vies in VIES_PREFERIDO else 0)
        return (posto_do_modelo(modelo_da_transcricao(p, video_id)), dur, pri)

    melhor = max(caminhos, key=chave)
    m = re.search(r"_(\d+)-(\d+)_([a-z]+)\.json$", melhor.name)
    return melhor, (m.group(3) if m else "desconhecido")


def modelo_da_transcricao(caminho: Path, video_id: str) -> str:
    """Qual modelo produziu este arquivo, lido do nome.

    A página dizia `faster-whisper large-v3` para toda sessão, fixo no
    template, e isso era falso para pelo menos uma sessão publicada: a
    escolha prefere a janela mais longa, e numa sessão de Goiânia a janela mais
    longa era a do `tiny` (3 600 s) contra 1 500 s do `large-v3`. O site
    afirmava um modelo e servia outro.

    Duas coisas saíram daquele achado, em mudanças separadas e nesta ordem:
    primeiro a página parou de afirmar o que não sabia (e passou a ler o modelo
    daqui); depois, em 2026-09-21, `escolher_transcricao` passou a preferir o
    modelo melhor, com a tabela de `docs/portal.md` refeita na mesma
    mudança. A ordem importa: a segunda troca a régua dos números publicados, e
    fazê-la como efeito colateral da primeira teria deixado aquela tabela
    irreprodutível sem nada no `git diff` denunciar.

    Esta função é hoje o insumo da escolha, não só do texto da página. O id da
    sessão é passado porque ele mesmo contém `_` (`KlZ_1WKUGsg`), e quebrar o
    nome do arquivo sem conhecer o prefixo devolve o pedaço errado.
    """
    nome = caminho.name
    prefixo = f"{video_id}_"
    if not nome.startswith(prefixo) or not nome.endswith(".json"):
        return "desconhecido"
    partes = nome[len(prefixo):-len(".json")].split("_")
    if not partes or not partes[0] or re.fullmatch(r"\d+-\d+", partes[0]):
        # Nome sem campo de modelo (`<id>_<ini>-<dur>_<viés>.json`). Devolver
        # o primeiro pedaço aqui daria "0-532" como nome de modelo, que é pior
        # que não saber: a página passaria a afirmar uma bobagem com confiança.
        return "desconhecido"
    return partes[0]


def carregar_sessoes(cad: Cadastro, slug: str,
                     raiz: Path = RAIZ_DADOS) -> list[SessaoSite]:
    """Sessões da cidade que têm transcrição. Sem transcrição não há página."""
    arm = Armazem(slug, raiz=raiz)
    if not arm.dir_sessoes.exists():
        return []
    saida: list[SessaoSite] = []
    for sid in sorted(arm.listar_sessoes()):
        sessao = arm.carregar_sessao(sid)
        cands = sorted(arm.dir_transcricoes.glob(f"{sid}_*.json"))
        if not cands:
            log.info("sessão %s sem transcrição — fora do site", sid)
            continue
        caminho, vies = escolher_transcricao(cands, sid)
        t = json.loads(caminho.read_text(encoding="utf-8"))
        data = data_da_sessao(sessao)
        segs = t.get("segmentos") or []
        trecho = t.get("trecho") or {}
        saida.append(SessaoSite(
            cidade=slug,
            cidade_nome=cad.cidade,
            uf=cad.uf,
            video_id=sid,
            titulo=sessao.get("titulo") or sid,
            data=data,
            url_video=sessao.get("url") or f"https://www.youtube.com/watch?v={sid}",
            duracao_s=float(sessao.get("duracao_s") or 0),
            vies=vies,
            modelo=modelo_da_transcricao(caminho, sid),
            trecho_inicio_s=float(trecho.get("inicio_s") or 0),
            trecho_duracao_s=float(t.get("duracao_audio_s")
                                   or trecho.get("duracao_s") or 0),
            atribuicoes=atribuir(cad, segs, data),
            sha256_original=(sessao.get("original") or {}).get("sha256"),
        ))
    return saida


# ---------------------------------------------------------------------------
# Render
# ---------------------------------------------------------------------------

def e(texto: Any) -> str:
    return html.escape(str(texto), quote=True)


def relogio(segundos: float) -> str:
    s = int(segundos)
    h, resto = divmod(s, 3600)
    m, s = divmod(resto, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def pct(fracao: float, casas: int = 1) -> str:
    """Porcentagem com vírgula. O leitor é brasileiro; o `%.1f` do Python não."""
    return f"{100 * fracao:.{casas}f}".replace(".", ",") + "%"


def plural(n: int, singular: str, plural_: str) -> str:
    return singular if n == 1 else plural_


def link_video(url: str, segundos: float) -> str:
    sep = "&" if "?" in url else "?"
    return f"{url}{sep}t={int(segundos)}s"


SELOS = {
    "ritual": ("ritual", "A presidência anunciou este orador no segundo anterior. "
                         "Confira no vídeo."),
    "voz": ("voz", "Identificado por diarização."),
    "propagado": ("propagado", "Ninguém anunciou quem fala aqui. O sistema "
                               "arrastaria o nome do orador anterior, e é assim "
                               "que ele erra. Por isso não há nome."),
    "desconhecido": ("desconhecido", "Nenhum anúncio em vigor. Falante não "
                                     "identificado."),
}

AVISO_ATRIBUICAO = (
    "A identificação de quem fala é <strong>automática e não verificada por "
    "pessoa</strong>. Ela vem do ritual do plenário: quando a presidência "
    "anuncia um orador, o sistema registra o anúncio. Onde não houve anúncio, "
    "<strong>este site não arrisca um nome</strong> — mostra o trecho sem "
    "atribuição. Quem preside a mesa nunca é anunciado por ninguém e por isso "
    "praticamente nunca aparece identificado aqui."
)


# `noindex` em toda página, e `robots.txt` fechando o diretório inteiro: o
# registro transcrito não é publicado antes de haver número de erro de
# atribuição, e um site indexável o tornaria público pelo buscador. Abrir a
# indexação é uma decisão separada de publicar o código.
#
# `noarchive` e `nosnippet` estão junto porque índice não é só listagem: o
# buscador que guarda cache ou mostra trecho continua publicando o texto mesmo
# depois de a página sair do ar.
META_ROBOS = ('<meta name="robots" content="noindex, nofollow, noarchive, '
              'nosnippet, noimageindex">')

# Cabeçalho HTTP, para os hosts estáticos que leem este formato (Netlify e
# Cloudflare Pages). É a terceira camada do mesmo pedido: `robots.txt` pede que
# o robô não busque, a `<meta>` pede que ele não indexe o que buscou, e o
# `X-Robots-Tag` chega até no arquivo que não é HTML: `indice.json` e
# `dados.json` carregam o texto inteiro e não têm onde pôr uma meta tag.
#
# Host que não leia este arquivo simplesmente o serve como texto, e as outras
# duas camadas continuam de pé. Nenhuma delas sozinha basta.
# Cabeçalhos para host estático que lê `_headers` (Cloudflare Pages, Netlify).
# Um host que não lê este arquivo serve o site do mesmo jeito e perde as
# garantias abaixo: por isso nenhuma delas é a única camada de nada.
#
# `X-Robots-Tag` existe pelo `indice.json` e pelo `dados.json`: eles carregam o
# texto inteiro e não têm onde pôr uma meta tag.
#
# A CSP é o eixo que faltava para a afirmação "nenhum recurso externo". Hoje
# ela é verdadeira e testada sobre a saída
# (`test_a_saida_inteira_so_fala_com_um_host_e_so_por_link`), mas o teste olha o
# que o build escreveu; a CSP faz o navegador recusar o que passar por ali
# depois. `default-src 'none'` é o certo aqui porque a saída não tem script
# inline, estilo inline, fonte, imagem nem iframe: isso está verificado no
# mesmo teste, e se algum dia passar a ter, a página quebra em vez de vazar.
# Link para o YouTube é navegação, que a CSP não governa: o leitor clica.
#
# `media-src 'self'` é o que deixa o `<audio>` do clipe tocar. Sem ele o
# `default-src 'none'` vale também para mídia, e o navegador recusa o clipe no
# site hospedado sem que nada falhe no build: em `file://` não há CSP, e o
# clipe toca na máquina de quem o fez.
CABECALHOS = """/*
  X-Robots-Tag: noindex, nofollow, noarchive, nosnippet
  Referrer-Policy: no-referrer
  X-Content-Type-Options: nosniff
  Content-Security-Policy: default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self'; media-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'
"""

ROBOTS_TXT = """# Este site NÃO deve ser indexado. Ver `docs/portal.md`.
# A regra de verdade é a `<meta name="robots" content="noindex">` de cada
# página: `robots.txt` só pede que o robô não busque, e um robô que ignora o
# pedido ainda encontra a meta tag. Os dois juntos, nunca um só.
User-agent: *
Disallow: /
"""

# Navegação. A metodologia e a política de correção ficam no topo, ao lado da
# busca, e não no rodapé: um aviso que só aparece depois do conteúdo é um aviso
# que o leitor já não precisava.
def _nav(raiz: str) -> str:
    itens = [("semana.html", "Decidido"), ("busca.html", "Buscar"),
             ("numeros.html", "Números"),
             ("metodologia.html", "Como é feito"),
             ("correcoes.html", "Correções"), ("contato.html", "Contato")]
    return "".join(f'<a href="{raiz}{alvo}">{rotulo}</a>' for alvo, rotulo in itens)


def _pagina(titulo: str, corpo: str, prof: int = 0, extra_head: str = "") -> str:
    raiz = "../" * prof
    return f"""<!doctype html>
<html lang="pt-BR">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
{META_ROBOS}
<title>{e(titulo)}</title>
<link rel="stylesheet" href="{raiz}estilo.css">
{extra_head}
</head>
<body>
<header class="topo">
  <a class="marca" href="{raiz}index.html">Legis</a>
  <nav>{_nav(raiz)}</nav>
</header>
<main>
{corpo}
</main>
<footer class="rodape">
  <p>Registro automático de sessões legislativas municipais. A transcrição é
  <strong>ponteiro, não verdade</strong>: todo trecho leva ao segundo do vídeo,
  que é a fonte. Texto produzido por reconhecimento automático de fala, sem
  revisão humana e sem reescrita por modelo de linguagem.</p>
</footer>
</body>
</html>
"""


def bloco_aviso(sessao: SessaoSite) -> str:
    r = sessao.resumo
    pal = r["palavras"]
    total = r["total_palavras"] or 1
    com_nome = sum(pal[p] for p in PUBLICAVEIS)
    fracao_nome = com_nome / total
    linhas = "".join(
        f"<tr><td><span class='selo selo-{p}'>{e(SELOS[p][0])}</span></td>"
        f"<td class='num'>{r['segmentos'][p]}</td>"
        f"<td class='num'>{pal[p]}</td>"
        f"<td class='num'>{100 * pal[p] / total:.1f}%</td></tr>"
        for p in PROCEDENCIAS if r["segmentos"][p]
    )
    return f"""<section class="aviso" id="atribuicao">
<h2>Como ler quem falou</h2>
<p>{AVISO_ATRIBUICAO}</p>
<p class="destaque">Nesta sessão, <strong>{pct(fracao_nome)} do texto</strong>
({com_nome} de {total} palavras) tem procedência forte o bastante para
mostrar um nome. O resto aparece sem nome, de propósito.</p>
<table class="contagem">
<thead><tr><th>procedência</th><th>trechos</th><th>palavras</th><th>do texto</th></tr></thead>
<tbody>{linhas}</tbody>
</table>
<dl class="legenda">
{"".join(f"<dt><span class='selo selo-{p}'>{e(SELOS[p][0])}</span></dt><dd>{e(SELOS[p][1])}</dd>"
         for p in PROCEDENCIAS if r["segmentos"][p])}
</dl>
</section>"""


def bloco_evidencia(clipe: "Clipe | None", pediu_clipe: bool) -> str:
    """O clipe de áudio embaixo do trecho, ou a ausência dele, dita.

    Só é chamado para bloco publicável: onde o site afirma um nome e portanto
    há atribuição a auditar. A regra e o porquê estão em `legis/clipes.py`.

    Quando o clipe foi pedido e não existe, isto escreve a ausência em vez de
    calar: trecho com nome e sem evidência é afirmação sem prova, e o leitor
    tem direito de saber qual dos dois está lendo.
    """
    if clipe is None:
        if not pediu_clipe:
            return ""
        return ('<p class="evidencia-falta">Clipe indisponível — o áudio '
                'original desta sessão não está guardado. O vídeo continua '
                'linkado em cada linha.</p>')

    # `bloco_turno` só é renderizado na página de sessão, em
    # `<cidade>/sessao/<id>.html`; os clipes ficam em `<cidade>/clipe/`.
    href = f"../clipe/{clipe.caminho.name}"
    if clipe.comeca_no_anuncio:
        nota = (f"Clipe de {int(round(clipe.duracao))}s que começa no anúncio "
                f"da mesa, em {e(relogio(clipe.inicio))}. Ouça para conferir "
                f"o nome.")
    else:
        nota = (f"Clipe de {int(round(clipe.duracao))}s, a partir de "
                f"{e(relogio(clipe.inicio))}. <strong>O anúncio da mesa está "
                f"fora deste clipe</strong> — para conferir o nome, use o "
                f"vídeo.")
    return (f'<div class="evidencia">'
            f'<audio class="clipe" controls preload="none" src="{e(href)}">'
            f'</audio>'
            f'<p class="evidencia-nota">{nota}</p></div>')


def bloco_turno(sessao: SessaoSite, bloco: list[Atribuicao],
                cad: Cadastro, prof: int,
                clipe: "Clipe | None" = None,
                pediu_clipe: bool = False) -> str:
    """Um turno contíguo. O selo é por turno; o link, por linha.

    O nome só é escrito quando `at.publicavel`. Não há caminho neste código em
    que um bloco fraco receba `<span class="falante">`.

    O clipe também só entra em bloco publicável, e por isso não tem como
    vazar nome para a área de atribuição de bloco fraco: bloco fraco não
    recebe `<audio>` nenhum.
    """
    raiz = "../" * prof
    cab = bloco[0]
    selo, _ = SELOS[cab.procedencia]

    if cab.publicavel and cab.falante:
        nome = cad.nome_de(cab.falante)
        cabecalho = f'<span class="falante">{e(nome)}</span>'
    else:
        cabecalho = '<span class="sem-nome">falante não identificado</span>'

    ancora = ""
    if not cab.publicavel and cab.ancora_s is not None:
        # Ponteiro para a evidência, não o nome dela. Quem quiser saber quem a
        # presidência anunciou vai ao vídeo e ouve, que é a única forma de
        # saber, e é o que este site diz o tempo todo.
        ancora = (f'<a class="ancora" href="{e(link_video(sessao.url_video, cab.ancora_s))}"'
                  f' rel="nofollow noopener" target="_blank">último anúncio da mesa:'
                  f' {e(relogio(cab.ancora_s))}</a>')

    linhas = "".join(
        f'<p class="texto" id="t{int(at.inicio)}"><a class="t" '
        f'href="{e(link_video(sessao.url_video, at.inicio))}" '
        f'rel="nofollow noopener" target="_blank">{e(relogio(at.inicio))}</a>'
        f'<span class="fala-txt">{e(at.texto)}</span></p>'
        for at in bloco
    )
    marca_suspeito = ('<span class="suspeito" title="Trecho de baixa confiança '
                      'do reconhecimento de fala.">baixa confiança</span>'
                      if any(a.suspeito for a in bloco) else "")
    evidencia = (bloco_evidencia(clipe, pediu_clipe)
                 if cab.publicavel and cab.falante else "")
    return (f'<article class="fala" data-procedencia="{e(cab.procedencia)}">'
            f'<div class="cab">{cabecalho}'
            f'<span class="selo selo-{e(cab.procedencia)}">{e(selo)}</span>'
            f'{marca_suspeito}{ancora}</div>'
            f'{linhas}{evidencia}</article>')


def pagina_sessao(sessao: SessaoSite, cad: Cadastro,
                  clipes: "dict[int, Clipe] | None" = None) -> str:
    prof = 2  # <cidade>/sessao/<id>.html
    blocos = turnos(sessao.atribuicoes)
    # `clipes is None` significa "clipe desligado nesta construção"; dicionário
    # vazio significa "pedido e nenhum saiu", que a página precisa dizer.
    pediu = clipes is not None
    mapa = clipes or {}
    corpo_falas = "".join(
        bloco_turno(sessao, b, cad, prof,
                    clipe=mapa.get(int(b[0].inicio)), pediu_clipe=pediu)
        for b in blocos)

    if sessao.cobre_sessao_inteira:
        recorte = "<p class='nota'>A transcrição cobre a sessão inteira.</p>"
    else:
        ini, dur = sessao.trecho_inicio_s, sessao.trecho_duracao_s
        recorte = (
            f"<p class='nota'><strong>Trecho parcial.</strong> O texto abaixo "
            f"cobre de {e(relogio(ini))} a {e(relogio(ini + dur))} de uma sessão "
            f"de {e(relogio(sessao.duracao_s))}. O que está fora não foi "
            f"transcrito — ausência aqui não é ausência na sessão.</p>"
        )

    proc = (f"<p class='proc'>Áudio original preservado, sha256 "
            f"<code>{e(sessao.sha256_original[:16])}…</code>. "
            f"Transcrição por <code>faster-whisper {e(sessao.modelo)}</code>, "
            f"viés <code>{e(sessao.vies)}</code>. "
            f"<a href='../../metodologia.html'>Como é feito</a>.</p>"
            if sessao.sha256_original else "")
    if sessao.modelo != MODELO_PUBLICAVEL:
        proc += (
            f"<p class='nota'><strong>Modelo menor.</strong> Esta sessão foi "
            f"transcrita com <code>{e(sessao.modelo)}</code>, e não com o "
            f"<code>{e(MODELO_PUBLICAVEL)}</code> que o projeto usa como "
            f"referência. O texto abaixo erra mais e parte palavras ao meio. "
            f"Ele continua publicado porque é o que existe desta janela, e "
            f"porque o vídeo está a um clique de cada linha — mas nenhuma "
            f"contagem de termo é feita sobre ele "
            f"(<a href='../../numeros.html'>Números</a>).</p>"
        )

    corpo = f"""<article class="sessao">
<nav class="migalha"><a href="../index.html">{e(sessao.cidade_nome)}/{e(sessao.uf)}</a></nav>
<h1>{e(sessao.titulo)}</h1>
<p class="meta">{e(sessao.data)} ·
<a href="{e(sessao.url_video)}" rel="nofollow noopener" target="_blank">vídeo da sessão</a></p>
{recorte}
{proc}
{bloco_aviso(sessao)}
<section class="transcricao">
<h2>Transcrição</h2>
{corpo_falas}
</section>
</article>"""
    return _pagina(f"{sessao.titulo} — {sessao.cidade_nome}/{sessao.uf}", corpo, prof)


# ---------------------------------------------------------------------------
# O que a Casa decidiu: lido da ata, não do áudio
# ---------------------------------------------------------------------------
#
# Esta página é de outra natureza que a de transcrição, e a diferença precisa
# ficar visível para o leitor, não só no código:
#
#   página de sessão  -> "nós inferimos que esta voz é de fulano"
#   página de decisões -> "a Casa registrou, no documento dela, que fulano
#                          propôs isto"
#
# Por isso aqui o nome aparece sem selo de procedência: não há atribuição de
# fala a qualificar. O que há é citação de ato oficial, e o que ela deve ao
# leitor é o trecho, que vai junto, em `<details>`, na letra da ata.

_ATA_DATA = re.compile(r"(\d{1,2})-(\d{1,2})-(\d{2,4})(?=\.pdf$|$)")
_ATA_NUMERO = re.compile(r"ata-d[ae]-(\d+)[ªa]?-", re.IGNORECASE)


@dataclass
class SessaoDecidida:
    """Uma ata lida, com o que dela se extraiu."""

    arquivo: str
    data: str            # AAAA-MM-DD, ou "" quando o nome não revela
    numero: str
    leitura: LeituraDaAta


def data_da_ata(nome: str) -> str:
    """`AAAA-MM-DD` a partir do nome do arquivo, ou "" quando não dá.

    Os dois formatos convivem no acervo: `...-17-06-26.pdf` e
    `...-4-3-2026.pdf`. Devolver "" em vez de chutar é a regra de sempre: data
    errada num registro de decisão é pior que data ausente, porque ninguém
    duvida de uma data que parece plausível.
    """
    m = _ATA_DATA.search(nome.removesuffix(".pdf"))
    if not m:
        return ""
    d, mes, a = m.groups()
    ano = int(a) if len(a) == 4 else 2000 + int(a)
    try:
        return dt.date(ano, int(mes), int(d)).isoformat()
    except ValueError:
        return ""


def carregar_decisoes(cad: Cadastro, slug: str,
                      raiz: Path = RAIZ_DADOS) -> list[SessaoDecidida]:
    """Lê todas as atas legíveis da cidade. Ata ilegível é pulada e contada.

    Não levanta: o acervo tem páginas de desafio anti-robô salvas com extensão
    `.pdf` (ver `lote.ata_legivel`), e derrubar o site inteiro por causa de um
    arquivo desses seria trocar um problema conhecido por um pior.
    """
    pasta = raiz / slug / "atas"
    if not pasta.is_dir():
        return []
    saida: list[SessaoDecidida] = []
    # Um memo de resolução de nome para a cidade toda: os mesmos ~30 nomes
    # assinam as ~400 matérias do ano, e resolver cada um uma vez em vez de
    # 400 é a diferença entre 2,70 s e 0,18 s por construção do site.
    memo: dict = {}
    for caminho in sorted(pasta.glob("*.pdf")):
        data = data_da_ata(caminho.name)
        try:
            leitura = ler_ata(caminho, cad, data or None, memo)
        except ErroOrdemDoDia as exc:
            log.info("ata ilegível, fora do site: %s (%s)", caminho.name, exc)
            continue
        if not leitura.deliberacoes:
            continue
        mn = _ATA_NUMERO.search(caminho.name)
        saida.append(SessaoDecidida(
            arquivo=caminho.name, data=data,
            numero=mn.group(1) if mn else "", leitura=leitura))
    saida.sort(key=lambda x: (x.data, x.numero), reverse=True)
    return saida


def autor_visivel(d: Deliberacao, cad: Cadastro) -> str:
    """Como o autor aparece na página. Três estados, três textos diferentes.

    O terceiro caso é o que exige cuidado: quando o cargo casou e o nome não,
    mostrar só o cargo ("Vereadora") parece um nome e engana. Ou se nomeia
    quem é, ou se diz que não se sabe.
    """
    if d.autor_e_orgao:
        return f'<span class="autor-orgao">{e(d.autor_cargo or d.autor_texto)}</span>'

    # Todos os coautores. Publicar só o primeiro dizia menos do que a ata
    # citada logo abaixo, e tirava crédito de quem coassinou. Apareceu na
    # primeira construção real: a página dizia um autor e o trecho da ata, no
    # mesmo cartão, trazia dois, separados por barra.
    partes = []
    for nome, alvo in (d.autores or ((d.autor_texto, d.autor_id),)):
        if not nome:
            continue
        if alvo:
            partes.append(f'<span class="autor">{e(cad.nome_de(alvo))}</span>')
        else:
            partes.append(
                f'<span class="autor-ata">{e(nome)}</span>'
                f'<span class="nota-autor" title="Este nome está na ata, mas '
                f'não consta do nosso cadastro desta Casa. Ele é reproduzido '
                f'como a ata o escreveu.">como consta na ata</span>')
    if not partes:
        return '<span class="sem-nome">autoria não identificada</span>'
    return " e ".join(partes)


def bloco_deliberacao(d: Deliberacao, cad: Cadastro) -> str:
    res = d.resultado or "sem resultado registrado"
    ementa = (f'<p class="ementa">{e(d.ementa)}</p>' if d.ementa else "")
    return (
        f'<article class="deliberacao" data-resultado="{e(d.resultado or "")}">'
        f'<div class="cab"><span class="res res-{e(d.resultado or "nenhum")}">'
        f'{e(res)}</span>'
        f'<span class="materia">{e(d.tipo)} {e(d.numero)}</span></div>'
        f'<p class="autoria">autoria: {autor_visivel(d, cad)}</p>'
        f'{ementa}'
        f'<details class="fonte"><summary>o que a ata diz</summary>'
        f'<blockquote>{e(d.bruto)}</blockquote></details>'
        f'</article>')


def pagina_decisoes(cad: Cadastro, slug: str,
                    sessoes: Sequence[SessaoDecidida]) -> str:
    prof = 1
    if not sessoes:
        corpo_sessoes = "<p class='vazio'>Nenhuma ata legível no acervo.</p>"
    else:
        partes = []
        for s in sessoes:
            itens = "".join(bloco_deliberacao(d, cad) for d in s.leitura.deliberacoes)
            titulo = (f"{s.numero}ª sessão" if s.numero else s.arquivo)
            quando = s.data or "data não identificada no arquivo"
            ind = s.leitura.indeterminadas
            aviso = (f'<p class="nota">{ind} '
                     f'{plural(ind, "item desta pauta não teve", "itens desta pauta não tiveram")} '
                     f'resultado localizado no texto da ata. '
                     f'{"Ele aparece" if ind == 1 else "Eles aparecem"} abaixo '
                     f'sem resultado, e não como se tivesse sido decidido.</p>'
                     if ind else "")
            partes.append(
                f'<section class="pauta"><h2>{e(titulo)}'
                f'<span class="meta">{e(quando)}</span></h2>{aviso}{itens}</section>')
        corpo_sessoes = "".join(partes)

    total = sum(len(s.leitura.deliberacoes) for s in sessoes)
    decididas = sum(len(s.leitura.decididas) for s in sessoes)

    corpo = f"""<article>
<nav class="migalha"><a href="index.html">{e(cad.cidade)}/{e(cad.uf)}</a></nav>
<h1>O que a Câmara decidiu</h1>
<p class="proc"><strong>Esta página não vem do áudio.</strong> Tudo aqui foi
lido das <strong>atas oficiais</strong> publicadas pela própria Casa. Quando
esta página diz que alguém propôs uma matéria, quem está dizendo isso é a ata —
não o nosso sistema. Por isso cada item traz, em "o que a ata diz", o trecho na
letra do documento: se você discordar, não precisa acreditar em nós, leia o
parágrafo.</p>
<p class="proc">É uma pergunta diferente da que as páginas de sessão respondem.
Lá o assunto é <em>quem falou o quê</em>, e a identificação é automática e
incerta — por isso ela quase sempre aparece sem nome. Aqui o assunto é
<em>o que foi proposto e decidido</em>, e a fonte é documental.</p>
<p class="meta">{total} {plural(total, "item", "itens")} de pauta ·
{decididas} com resultado registrado ·
{len(sessoes)} {plural(len(sessoes), "ata lida", "atas lidas")}</p>
{corpo_sessoes}
</article>"""
    return _pagina(f"Decisões — {cad.cidade}/{cad.uf}", corpo, prof)


def pagina_cidade(cad: Cadastro, slug: str, sessoes: Sequence[SessaoSite]) -> str:
    prof = 1
    if sessoes:
        itens = "".join(
            f'<li><a href="sessao/{e(s.video_id)}.html">{e(s.titulo)}</a>'
            f'<span class="meta">{e(s.data)} · '
            f'{s.resumo["total_palavras"]} palavras · '
            f'{100 * s.resumo["fracao_com_nome"]:.1f}% com nome</span></li>'
            for s in sorted(sessoes, key=lambda x: x.data, reverse=True)
        )
        lista = f"<ul class='sessoes'>{itens}</ul>"
    else:
        lista = "<p class='vazio'>Nenhuma sessão transcrita ainda.</p>"

    corpo = f"""<article>
<nav class="migalha"><a href="../index.html">todas as cidades</a></nav>
<h1>{e(cad.cidade)}/{e(cad.uf)}</h1>
<section><h2>Sessões</h2>{lista}</section>
<section><h2>O que foi decidido</h2>
<p><a href="decisoes.html">Matérias em pauta e o resultado de cada uma</a>,
lidas das atas oficiais da Casa — com o trecho do documento ao lado de cada
item. Não vem do áudio, e por isso não depende da identificação de quem
falou.</p></section>
<section><h2>Números desta Casa</h2>
<p><a href="numeros.html">Duração das sessões, quanto delas foi transcrito e os
termos mais falados</a> — contagem que não cita ninguém, com o método e o
caminho de volta aos trechos ao lado de cada número.</p></section>
</article>"""
    return _pagina(f"{cad.cidade}/{cad.uf} — Legis", corpo, prof)


# ---------------------------------------------------------------------------
# A semana: o formato de jornal, e o relógio do próprio registro
# ---------------------------------------------------------------------------
#
# Duas coisas aqui, e a segunda é a que faltava no projeto inteiro.
#
# A primeira é o agrupamento por semana, que é como se lê um jornal.
#
# A segunda é a idade do registro, dita em voz alta. Em 29/09/2026 a ata mais
# recente do acervo era de 12/08: sete semanas de silêncio que ninguém notou,
# porque o site construía bonito com o que tinha e nenhuma página dizia quão
# velho era esse "tinha". Um registro que não declara a própria defasagem
# parece atual por omissão, e essa é a pior forma de errar num jornal.
#
# Por isso a página abre pelo atraso e não pelo conteúdo, e por isso semana sem
# ata diz "nenhuma ata desta semana foi publicada ainda": nunca "nada foi
# decidido". A ata é aprovada na sessão seguinte, então a semana corrente está
# quase sempre vazia por procedimento, não por inatividade.

SEMANAS_NA_PAGINA = 8

# Acima disto o registro está defasado o bastante para a página avisar em
# destaque. Duas semanas cobre o procedimento normal (ata aprovada na sessão
# seguinte) com folga; além disso é sinal de que a colheita parou.
DIAS_PARA_AVISAR_ATRASO = 21


def semana_de(data_iso: str) -> tuple[int, int] | None:
    """`(ano ISO, semana ISO)`, ou `None` quando a data não é utilizável."""
    try:
        a, sem, _ = dt.date.fromisoformat(data_iso).isocalendar()
        return int(a), int(sem)
    except (ValueError, TypeError):
        return None


def intervalo_da_semana(ano: int, semana: int) -> tuple[dt.date, dt.date]:
    inicio = dt.date.fromisocalendar(ano, semana, 1)
    return inicio, inicio + dt.timedelta(days=6)


def idade_do_registro(datas: Sequence[str],
                      hoje: dt.date | None = None) -> tuple[str, int] | None:
    """`(data da ata mais recente, dias desde então)`, ou `None` se não há data.

    É o número que teria acusado as sete semanas de silêncio. Ele existe para
    ser publicado, não só medido: quem lê precisa saber se está vendo o
    presente ou um arquivo.
    """
    validas = sorted(d for d in datas if semana_de(d))
    if not validas:
        return None
    hoje = hoje or dt.date.today()
    return validas[-1], (hoje - dt.date.fromisoformat(validas[-1])).days


def pagina_semana(
    cidades: Sequence[tuple[str, Cadastro, list["SessaoDecidida"]]],
    hoje: dt.date | None = None,
) -> str:
    """O que as câmaras decidiram, semana a semana."""
    hoje = hoje or dt.date.today()

    # (ano, semana) -> lista de (slug, cadastro, sessão)
    por_semana: dict[tuple[int, int], list[tuple[str, Cadastro, Any]]] = {}
    todas_datas: list[str] = []
    sem_data = 0
    for slug, cad, sessoes in cidades:
        for ses in sessoes:
            sem = semana_de(ses.data)
            if sem is None:
                sem_data += 1
                continue
            todas_datas.append(ses.data)
            por_semana.setdefault(sem, []).append((slug, cad, ses))

    idade = idade_do_registro(todas_datas, hoje)
    if idade is None:
        cabecalho_idade = (
            '<p class="atraso-forte">Nenhuma ata com data utilizável no '
            'acervo. Esta página não está mostrando o presente.</p>')
    else:
        ultima, dias = idade
        if dias > DIAS_PARA_AVISAR_ATRASO:
            cabecalho_idade = (
                f'<p class="atraso-forte"><strong>Registro atrasado.</strong> '
                f'A ata mais recente é de {e(ultima)} — '
                f'{dias} dias atrás. O que aconteceu depois disso '
                f'<strong>não está aqui</strong>, e a ausência abaixo não '
                f'significa que nada foi decidido.</p>')
        else:
            cabecalho_idade = (
                f'<p class="atraso-ok">Ata mais recente: {e(ultima)} '
                f'({dias} {plural(dias, "dia", "dias")} atrás).</p>')

    semanas = sorted(por_semana, reverse=True)[:SEMANAS_NA_PAGINA]
    partes = []
    for ano, num in semanas:
        ini, fim = intervalo_da_semana(ano, num)
        itens = []
        for slug, cad, ses in sorted(por_semana[(ano, num)],
                                     key=lambda x: x[2].data, reverse=True):
            for d in ses.leitura.deliberacoes:
                res = d.resultado or "sem resultado registrado"
                itens.append(
                    f'<li class="linha-semana" data-resultado="{e(d.resultado or "")}">'
                    f'<span class="res res-{e(d.resultado or "nenhum")}">{e(res)}</span> '
                    f'<span class="materia">{e(d.tipo)} {e(d.numero)}</span> '
                    f'<span class="cidade-tag">{e(cad.cidade)}</span>'
                    f'<span class="ementa-curta">{e(d.ementa[:170])}</span>'
                    f'<span class="autoria">{autor_visivel(d, cad)}</span> '
                    f'<a class="ver" href="{e(slug)}/decisoes.html">ver a ata</a>'
                    f'</li>')
        partes.append(
            f'<section class="semana"><h2>{ini.strftime("%d/%m")} a '
            f'{fim.strftime("%d/%m/%Y")}'
            f'<span class="meta">{len(itens)} '
            f'{plural(len(itens), "item", "itens")}</span></h2>'
            f'<ul class="lista-semana">{"".join(itens)}</ul></section>')

    if not partes:
        partes.append('<p class="vazio">Nenhuma ata com data utilizável. '
                      'Isto é ausência de <em>registro publicado</em>, não de '
                      'atividade da Casa.</p>')

    nota_sem_data = (
        f'<p class="nota">{sem_data} '
        f'{plural(sem_data, "ata está", "atas estão")} fora desta página porque '
        f'o nome do arquivo não revela a data. '
        f'{"Ela aparece" if sem_data == 1 else "Elas aparecem"} na página de '
        f'decisões da cidade.</p>' if sem_data else "")

    corpo = f"""<article>
<h1>O que as câmaras decidiram</h1>
{cabecalho_idade}
<p class="proc">Tudo aqui vem das <strong>atas oficiais</strong> publicadas
pelas próprias Casas — não do áudio das sessões. A ata costuma ser aprovada na
sessão seguinte, então <strong>a semana corrente quase sempre aparece vazia por
procedimento</strong>, não por inatividade.</p>
{nota_sem_data}
{"".join(partes)}
</article>"""
    return _pagina("O que as câmaras decidiram — Legis", corpo, 0)


def pagina_inicial(cidades: Sequence[tuple[str, Cadastro, list[SessaoSite]]]) -> str:
    itens = "".join(
        f'<li><a href="{e(slug)}/index.html">{e(cad.cidade)}/{e(cad.uf)}</a>'
        f'<span class="meta">{len(ss)} sessão(ões) transcrita(s)</span></li>'
        for slug, cad, ss in cidades
    )
    corpo = f"""<article>
<h1>Legis</h1>
<p class="chamada">O que a câmara da sua cidade <strong>decidiu</strong>, e o
que se <strong>disse</strong> nas sessões — cada coisa com a sua fonte à
vista.</p>
<section class="duas-fontes">
<h2>Duas perguntas, duas fontes</h2>
<p><a href="semana.html"><strong>O que foi decidido</strong></a> vem das
<strong>atas oficiais</strong> publicadas pelas próprias Casas. Quando esta
parte do site diz que alguém propôs uma matéria, quem está dizendo isso é a
ata — e o trecho do documento vai ao lado de cada item.</p>
<p><strong>O que foi dito</strong> vem do áudio, por reconhecimento automático
de fala, e a identificação de quem falou é <strong>automática e incerta</strong>
— por isso a maior parte dos trechos aparece <strong>sem nome</strong>. Onde há
nome, há o clipe do áudio embaixo, começando no anúncio da mesa.</p>
<p>As duas não se misturam, e a diferença está marcada em cada página. Citar um
documento e inferir uma voz não são a mesma coisa.</p>
</section>
<section class="aviso">
<h2>Antes de usar</h2>
<p>{AVISO_ATRIBUICAO}</p>
<p>O texto é produzido por reconhecimento automático de fala. Ele erra, e
<strong>às vezes erra calado</strong>: pode deixar de transcrever um trecho sem
qualquer sinal de que deixou. Por isso cada linha leva ao segundo do vídeo.
<strong>O vídeo é a fonte; este site é um índice dele.</strong></p>
</section>
<section><h2>Cidades</h2><ul class="sessoes">{itens}</ul></section>
</article>"""
    return _pagina("Legis", corpo, 0)


def pagina_busca() -> str:
    corpo = """<article>
<h1>Buscar</h1>
<p class="chamada">Busca por termo no texto transcrito. Roda no seu navegador,
sobre um índice estático.</p>
<section class="aviso">
<p><strong>O que a busca não prova.</strong> Não achar um termo não significa
que ninguém o disse: o reconhecimento de fala pode ter escrito outra coisa, ou
não ter transcrito o trecho. E o resultado mostra o nome do orador apenas onde
a procedência é forte; o resto aparece sem nome, de propósito.</p>
</section>
<form id="f" onsubmit="return false"><input id="q" type="search"
  placeholder="ex.: iluminação, DNIT, Cidade Nova" autocomplete="off"
  aria-label="termo de busca"></form>
<p id="recorte" class="nota" hidden></p>
<p id="status" class="meta" role="status"></p>
<ol id="r" class="resultados"></ol>
</article>"""
    return _pagina("Buscar — Legis", corpo, 0,
                   extra_head='<script defer src="busca.js"></script>')


# ---------------------------------------------------------------------------
# Números: a notícia que não cita ninguém
# ---------------------------------------------------------------------------

AVISO_CONTAGEM = (
    "<strong>Estes números contam o que foi transcrito, não o que foi dito.</strong> "
    "Entre a sessão e a contagem há duas perdas, e nenhuma delas deixa marca no "
    "texto: o pedaço do vídeo que ainda não foi transcrito, e a palavra que o "
    "reconhecimento de fala deixou de escrever. A segunda é a pior — numa "
    "medição deste projeto o modelo apagou 82 palavras de uma janela e o número "
    "de palavras trocadas até caiu, de modo que nada no texto denunciava a "
    "falta. Por isso cada linha abaixo mostra quanto da sessão entrou na conta, "
    "e cada número leva aos trechos que o sustentam."
)


def numeros_da_sessao(s: SessaoSite) -> NumerosSessao:
    r = s.resumo
    return NumerosSessao(
        cidade=s.cidade, cidade_nome=s.cidade_nome, uf=s.uf,
        video_id=s.video_id, titulo=s.titulo, data=s.data,
        url_video=s.url_video, duracao_s=s.duracao_s,
        trecho_inicio_s=s.trecho_inicio_s, trecho_duracao_s=s.trecho_duracao_s,
        transcrito_real_s=s.transcrito_real_s,
        modelo=s.modelo, vies=s.vies,
        segmentos=r["total_segmentos"], palavras=r["total_palavras"],
    )


def textos_de(s: SessaoSite) -> list[str]:
    """Os trechos transcritos da sessão, na forma em que a busca os indexa."""
    return [a.texto for a in s.atribuicoes if a.texto.strip()]


def _link_termo(raiz: str, termo: Termo, *, cidade: str | None = None,
                sessao: str | None = None, modelo: str | None = None) -> str:
    """Link que reproduz a contagem publicada: a regra e o escopo.

    Dois parâmetros, e os dois foram aprendidos errando:

    `exato=1` faz a busca casar palavra inteira, que é a regra da contagem.

    `c=` e `s=` recortam o índice para a mesma cidade e a mesma sessão que
    produziram o número. Sem eles o link levava a uma busca sobre o índice
    inteiro, todas as cidades, todas as sessões, e 12 dos 26 links
    publicados mostravam um número diferente do que a página afirmava:
    `prefeito` saía 14 na página de Itaperuna e 27 na busca; `cidade` saía 10
    na de Goiânia e 24 na busca. Os 14 que batiam batiam por acidente, porque
    o termo só ocorria numa sessão.

    A conferência Python × JS não pegou isto, e a lição vale mais que o
    conserto: ela media a quebra de palavra, e a quebra estava certa. O
    que divergia era o escopo, que nenhum controle olhava. Controle que
    verifica um eixo não verifica os outros.
    """
    partes = [f"q={urllib.parse.quote(termo.chave)}", "exato=1"]
    if cidade:
        partes.append(f"c={urllib.parse.quote(cidade)}")
    if sessao:
        partes.append(f"s={urllib.parse.quote(sessao)}")
    if modelo:
        # O acumulado da cidade conta só as sessões do modelo de referência.
        # Sem este recorte o link devolveria também a sessão de `tiny`, que a
        # contagem não viu: a mesma divergência de escopo, um nível acima.
        partes.append(f"m={urllib.parse.quote(modelo)}")
    return f"{raiz}busca.html?" + "&amp;".join(partes)


def bloco_termos(raiz: str, voc: Vocabulario, escopo: str, *,
                 cidade: str | None = None, sessao: str | None = None,
                 modelo: str | None = None) -> str:
    if not voc.termos:
        corpo = ("<p class='vazio'>Nenhum termo passou pelos filtros neste "
                 "recorte.</p>")
    else:
        linhas = "".join(
            f"<tr><td><a href=\""
            f"{_link_termo(raiz, t, cidade=cidade, sessao=sessao, modelo=modelo)}\">"
            f"{e(t.termo)}</a></td>"
            f"<td class='num'>{t.trechos}</td></tr>" for t in voc.termos)
        corpo = (f"<table class='contagem'><thead><tr><th>termo</th>"
                 f"<th>trechos</th></tr></thead><tbody>{linhas}</tbody></table>")
    perdidos = ""
    n = voc.bloqueados_cadastro_minusculos
    if n:
        perdidos = (
            f" {n} {plural(n, 'deles aparece', 'deles aparecem')} no texto "
            f"também em minúscula no meio de frase, o que indica que ao menos "
            f"parte das ocorrências era palavra comum e não nome — apelido "
            f"parlamentar contém palavra comum, e o site prefere perder o "
            f"assunto a arriscar a pessoa."
        )
    return f"""<section class="termos">
<h3>Termos mais falados — {e(escopo)}</h3>
{corpo}
<p class="meta"><strong>Método.</strong> Conta-se em quantos trechos
transcritos cada palavra aparece <em>inteira</em> — não como pedaço de outra
palavra. Mínimo de {voc.minimo_trechos} trechos, sobre
{voc.total_trechos} trechos {e(escopo)}. Clicar no termo abre a busca
<strong>com a mesma regra e no mesmo recorte</strong>, e devolve exatamente
esses trechos, cada um com link para o segundo do vídeo. A busca diz qual
recorte está aplicado e deixa ampliá-lo.</p>
<p class="meta"><strong>Ninguém é citado, e isso custa termos.</strong> Dos
{voc.candidatos} candidatos, {voc.bloqueados_cadastro} foram descartados por
coincidirem com nome de pessoa do cadastro da Casa e {voc.bloqueados_maiuscula}
por aparecerem em maiúscula no meio de frase — que é como o reconhecimento de
fala escreve nome próprio de quem não está em lista nenhuma (morador,
autoridade, homenageado de rua).{perdidos}</p>
<p class="meta"><strong>E o filtro não alcança tudo:
três caminhos conhecidos continuam abertos.</strong>
Passa o nome que o reconhecimento escreveu em minúscula e não está no
cadastro; o nome que só aparece em começo de frase, onde a maiúscula não
distingue nada; e o nome com grafia sem acento, que a conferência final compara
letra a letra. <strong>Nenhum dos três está medido</strong>, e medir exigiria
transcrição conferida à mão. Se um nome aparecer nesta lista,
<a href="{e(raiz)}contato.html">avise</a> — ele sai antes de qualquer
apuração.</p>
</section>"""


def bloco_tendencia(t: Tendencia) -> str:
    if t.possivel and not t.subiram:
        # `possivel` e nada subiu é um zero, e zero se diz por extenso. Uma
        # tabela vazia sob o título "Temas que cresceram" é a pior forma de
        # publicar zero: parece resultado e não diz o que mediu.
        return f"""<section><h3>Temas que cresceram</h3>
<div class="aviso"><p><strong>Nenhum tema cresceu</strong> entre
{e(t.periodos[0])} e {e(t.periodos[-1])}. Aqui isto é medição, não ausência de
dado: os dois períodos tinham material comparável e nenhum termo publicado
subiu de um para o outro.</p></div></section>"""
    if t.possivel:
        linhas = "".join(
            f"<tr><td>{e(termo)}</td><td class='num'>{antes:.2f}</td>"
            f"<td class='num'>{depois:.2f}</td></tr>"
            for termo, antes, depois in t.subiram)
        return f"""<section><h3>Temas que cresceram</h3>
<p class="meta">Trechos por mil palavras transcritas, de {e(t.periodos[0])} para
{e(t.periodos[-1])}.</p>
<table class="contagem"><thead><tr><th>termo</th><th>antes</th><th>depois</th>
</tr></thead><tbody>{linhas}</tbody></table></section>"""
    faltas = "".join(f"<li>{e(f)}</li>" for f in t.faltas)
    return f"""<section><h3>Temas que cresceram</h3>
<div class="aviso">
<p><strong>Sem evidência.</strong> Não é que nenhum tema tenha crescido — é que
com o material de hoje a pergunta não pode ser feita. Dizer que algo cresceu
aqui seria inventar tendência.</p>
<p>O que falta:</p>
<ul>{faltas}</ul>
</div></section>"""


def bloco_sem_fonte() -> str:
    itens = "".join(
        f"<dt>{e(sf.assunto)}</dt><dd><p>{e(sf.porque)}</p>"
        f"<p class='meta'>Faltaria: "
        + "; ".join(e(x) for x in sf.o_que_faltaria) + ".</p></dd>"
        for sf in SEM_FONTE
    )
    return f"""<section><h3>O que este site ainda não conta</h3>
<p>Estatística pedida para a qual <strong>não existe fonte</strong> no sistema.
Não é zero: é ausência de medição, e as duas coisas se parecem.</p>
<dl class="legenda">{itens}</dl></section>"""


def tabela_de_sessoes(raiz: str, numeros: Sequence[NumerosSessao],
                      com_link_de_cidade: bool) -> str:
    linhas = []
    for n in numeros:
        cid = (f"<td>{e(n.cidade_nome)}/{e(n.uf)}</td>"
               if com_link_de_cidade else "")
        alvo = f"{raiz}{n.cidade}/sessao/{n.video_id}.html"
        video = link_video(n.url_video, n.trecho_inicio_s)
        linhas.append(
            f"<tr>{cid}<td><a href=\"{e(alvo)}\">{e(n.data)}</a></td>"
            f"<td class='num'>{e(relogio(n.duracao_s))}</td>"
            f"<td class='num'><a href=\"{e(video)}\" rel=\"nofollow noopener\" "
            f"target=\"_blank\">{e(relogio(n.trecho_duracao_s))}</a></td>"
            f"<td class='num'>{100 * n.cobertura:.0f}%</td>"
            f"<td class='num'>{n.palavras}</td>"
            f"<td class='num'>{n.segmentos}</td>"
            f"<td><code>{e(n.modelo)}</code>/<code>{e(n.vies)}</code></td></tr>"
        )
    cab = ("<th>cidade</th>" if com_link_de_cidade else "") + (
        "<th>sessão</th><th>duração</th><th>transcrito</th><th>cobertura</th>"
        "<th>palavras</th><th>trechos</th><th>ASR</th>")
    return (f"<table class='contagem'><thead><tr>{cab}</tr></thead>"
            f"<tbody>{''.join(linhas)}</tbody></table>"
            "<p class='meta'><strong>Método.</strong> <em>Duração</em> vem do "
            "metadado do vídeo e não passa por reconhecimento de fala — é a "
            "medida mais firme desta tabela. <em>Transcrito</em> é a janela de "
            "áudio que foi processada, e leva ao segundo em que ela começa. "
            "<em>Palavras</em> e <em>trechos</em> vêm do texto do ASR e valem "
            "só para a janela transcrita.</p>")


def vocabularios_de(cad: Cadastro, sessoes: Sequence[SessaoSite],
                    outros: Sequence[Cadastro] = ()) -> dict[str, Vocabulario]:
    """Vocabulário por sessão, só das que têm o modelo de referência."""
    return {s.video_id: vocabulario(cad, textos_de(s), outros=outros)[0]
            for s in sessoes if s.modelo == MODELO_PUBLICAVEL}


def pagina_numeros(cidades: Sequence[tuple[str, Cadastro, list[SessaoSite]]],
                   ) -> str:
    numeros = [numeros_da_sessao(s) for _, _, ss in cidades for s in ss]
    numeros.sort(key=lambda n: (n.data, n.cidade))
    p = periodo(numeros)
    # Mapa real, não `{}`. Passar vazio era um zero latente: no dia em que o
    # acervo satisfizesse as outras condições, a função diria `possivel=True`
    # sem ter tema nenhum para comparar.
    vocs: dict[str, Vocabulario] = {}
    cads = [c for _, c, _ in cidades]
    for _, cad, ss in cidades:
        vocs.update(vocabularios_de(cad, ss,
                                    [c for c in cads if c is not cad]))

    por_cidade = "".join(
        f'<li><a href="{e(slug)}/numeros.html">{e(cad.cidade)}/{e(cad.uf)}</a>'
        f'<span class="meta">{len(ss)} sessão(ões)</span></li>'
        for slug, cad, ss in cidades)

    corpo = f"""<article>
<h1>Números</h1>
<p class="chamada">Contagem sobre o registro. <strong>Nenhuma pessoa é citada
nesta página</strong> — nem vereador, nem secretário, nem morador. O que se
conta é assunto e tempo, não quem falou.</p>
<section class="aviso"><h2>O que estes números medem</h2>
<p>{AVISO_CONTAGEM}</p>
<p>Por que sem nome: a identificação automática de quem fala está em 0,750 de
precisão na melhor medição do projeto, e o erro é estrutural — quem preside a
mesa nunca é anunciado e herdaria o nome de outra pessoa. Contar assunto não
depende de resolver isso; contar &ldquo;quem mais falou&rdquo; depende, e por
isso não existe aqui.</p></section>

<section><h2>O período</h2>
<table class="contagem"><tbody>
<tr><td>sessões com transcrição</td><td class="num">{p.sessoes}</td></tr>
<tr><td>cidades</td><td class="num">{p.cidades}</td></tr>
<tr><td>tempo de sessão (metadado do vídeo)</td>
    <td class="num">{e(relogio(p.duracao_total_s))}</td></tr>
<tr><td>tempo transcrito</td>
    <td class="num">{e(relogio(p.transcrito_total_s))}</td></tr>
<tr><td>fração da sessão que entrou nas contas</td>
    <td class="num">{pct(p.cobertura)}</td></tr>
<tr><td>palavras transcritas</td><td class="num">{p.palavras}</td></tr>
<tr><td>trechos indexados</td><td class="num">{p.segmentos}</td></tr>
</tbody></table>
<p class="meta"><strong>{pct(1 - p.cobertura)} do tempo de sessão deste acervo
não foi transcrito.</strong> Nada que esteja fora da janela transcrita aparece
em contagem alguma desta página — ausência aqui não é ausência na sessão.</p>
{tabela_de_sessoes("", numeros, com_link_de_cidade=True)}
</section>

<section><h2>Por cidade</h2><ul class="sessoes">{por_cidade}</ul></section>
{bloco_tendencia(tendencia(numeros, vocs))}
{bloco_sem_fonte()}
</article>"""
    return _pagina("Números — Legis", corpo, 0)


def pagina_numeros_cidade(cad: Cadastro, slug: str,
                          sessoes: Sequence[SessaoSite],
                          outros: Sequence[Cadastro] = ()) -> str:
    prof = 1
    raiz = "../"
    numeros = [numeros_da_sessao(s) for s in sessoes]
    numeros.sort(key=lambda n: n.data)

    partes: list[str] = []
    vocs: dict[str, Vocabulario] = {}
    textos_publicaveis: list[str] = []
    for s in sorted(sessoes, key=lambda x: x.data, reverse=True):
        n = numeros_da_sessao(s)
        alvo = f"sessao/{s.video_id}.html"
        cab = (f"<h3><a href=\"{e(alvo)}\">{e(s.titulo)}</a></h3>"
               f"<p class='meta'>{e(s.data)} · {e(relogio(s.duracao_s))} de "
               f"sessão, {100 * n.cobertura:.0f}% transcrito · "
               f"{n.palavras} palavras em {n.segmentos} trechos · "
               f"{n.palavras_por_minuto:.0f} palavras por minuto transcrito</p>")
        if s.modelo != MODELO_PUBLICAVEL:
            partes.append(
                f"<section>{cab}<div class='aviso'><p><strong>Sem lista de "
                f"termos.</strong> Esta sessão foi transcrita com "
                f"<code>{e(s.modelo)}</code>, e não com o modelo de referência "
                f"<code>{e(MODELO_PUBLICAVEL)}</code>. Contar termos sobre ela "
                f"devolve pedaço de palavra partida ao meio como se fosse "
                f"assunto da sessão. A transcrição continua publicada, com o "
                f"aviso, porque o vídeo está a um clique de cada linha; a "
                f"contagem não sai.</p></div></section>")
            continue
        textos = textos_de(s)
        textos_publicaveis += textos
        voc, _ = vocabulario(cad, textos, outros=outros)
        vocs[s.video_id] = voc
        partes.append(
            f"<section>{cab}"
            + bloco_termos(raiz, voc, "nesta sessão",
                           cidade=slug, sessao=s.video_id)
            + "</section>")

    if len(vocs) > 1:
        voc_cidade, _ = vocabulario(cad, textos_publicaveis,
                                    outros=outros)
        acumulado = ("<section><h2>Assunto acumulado</h2>"
                     + bloco_termos(raiz, voc_cidade,
                                    f"nas sessões de {cad.cidade} transcritas "
                                    f"com {MODELO_PUBLICAVEL}",
                                    cidade=slug, modelo=MODELO_PUBLICAVEL)
                     + "</section>")
    elif not vocs:
        acumulado = ("<section><h2>Assunto acumulado</h2>"
                     "<p class='vazio'>Nenhuma sessão desta Casa foi transcrita "
                     "com o modelo de referência, então não há contagem de "
                     "termo a acumular.</p></section>")
    else:
        # Uma sessão só: o acumulado seria a mesma tabela duas vezes, e repetir
        # um número dá a ele o peso de dois.
        acumulado = ""

    # Todas as sessões, e não só as do modelo de referência. Filtrar aqui fazia
    # a página dizer "1 de 1 sessões tem menos de 80% transcrito" logo abaixo de
    # uma tabela que lista 2: o leitor via a contradição e não tinha como saber
    # de onde ela vinha. A falta de configuração de ASR já cobre o caso, e agora
    # com o denominador que está na tela.
    corpo = f"""<article>
<nav class="migalha"><a href="index.html">{e(cad.cidade)}/{e(cad.uf)}</a> ·
<a href="{raiz}numeros.html">todos os números</a></nav>
<h1>Números — {e(cad.cidade)}/{e(cad.uf)}</h1>
<p class="chamada"><strong>Nenhuma pessoa é citada nesta página.</strong></p>
<section class="aviso"><h2>O que estes números medem</h2>
<p>{AVISO_CONTAGEM}</p></section>
<section><h2>Sessões</h2>{tabela_de_sessoes(raiz, numeros, False)}</section>
{acumulado}
<section><h2>Sessão a sessão</h2>{"".join(partes)}</section>
{bloco_tendencia(tendencia(numeros, vocs))}
</article>"""
    return _pagina(f"Números — {cad.cidade}/{cad.uf}", corpo, prof)


# ---------------------------------------------------------------------------
# Páginas institucionais
# ---------------------------------------------------------------------------

# Canal de contato. Fica vazio até alguém preencher: inventar endereço num site
# que promete direito de resposta é prometer um canal que não existe, e a
# promessa é pior que a ausência dela. O build não falha por isso: ele mostra
# o que falta, na própria página, para o buraco não passar despercebido.
CONTATO: dict[str, str | None] = {
    "responsavel": None,   # nome de quem responde por editoria
    "email": None,         # e-mail que alguém lê
    "telefone": None,      # opcional; WhatsApp serve, se for atendido
    "endereco": None,      # exigido se houver CNPJ
    "cnpj": None,          # opcional hoje; necessário para faturar
}

PRAZO_CORRECAO_DIAS = 7
PRAZO_RESPOSTA_LEGAL_DIAS = 60  # Lei 13.188/2015: prazo para pedir a resposta

CAMINHO_CORRECOES = Path("correcoes.json")
_CAMPOS_CORRECAO = ("data", "pagina", "o_que_mudou", "motivo")


def carregar_correcoes(caminho: Path = CAMINHO_CORRECOES) -> list[dict[str, str]]:
    """Histórico de edição, de um arquivo versionado. Vazio é um estado válido.

    Histórico de edição visível é defesa, não boa prática
    (`docs/arquitetura.md`, seção 4). Num sistema automatizado, a página
    que muda sozinha e não diz que mudou é indefensável diante de um pedido de
    retratação.

    Falha alto se o arquivo existir e estiver malformado: um histórico de
    correções que engole entrada quebrada é um histórico que não serve para o
    que ele existe.
    """
    if not caminho.exists():
        return []
    try:
        bruto = json.loads(caminho.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ErroSitio(f"{caminho}: histórico de correções ilegível: {exc}") from exc
    if not isinstance(bruto, list):
        raise ErroSitio(f"{caminho}: esperado uma lista de correções")
    for i, c in enumerate(bruto):
        if not isinstance(c, dict) or any(k not in c for k in _CAMPOS_CORRECAO):
            raise ErroSitio(
                f"{caminho}: correção {i} precisa de {_CAMPOS_CORRECAO}")
    return sorted(bruto, key=lambda c: str(c["data"]), reverse=True)


def pagina_correcoes(correcoes: Sequence[dict[str, str]]) -> str:
    if correcoes:
        linhas = "".join(
            f"<tr><td>{e(c['data'])}</td><td>{e(c['pagina'])}</td>"
            f"<td>{e(c['o_que_mudou'])}</td><td>{e(c['motivo'])}</td></tr>"
            for c in correcoes)
        registro = (f"<table class='contagem'><thead><tr><th>data</th>"
                    f"<th>página</th><th>o que mudou</th><th>por quê</th></tr>"
                    f"</thead><tbody>{linhas}</tbody></table>")
    else:
        registro = ("<p class='vazio'>Nenhuma correção registrada até aqui. "
                    "Esta lista <em>é</em> o registro: se está vazia é porque "
                    "nada foi corrigido, não porque o registro não existe.</p>")

    corpo = f"""<article>
<h1>Política de correção</h1>
<p class="chamada">Este site publica texto produzido por máquina, sem revisão
humana. Ele erra. A pergunta não é se haverá correção, é como ela aparece.</p>

<section class="aviso"><h2>O princípio</h2>
<p>A transcrição é <strong>ponteiro, não verdade</strong>. O vídeo é a fonte, e
cada linha leva ao segundo dele. Quando o texto discordar do vídeo,
<strong>o vídeo vence</strong> — e é por isso que uma correção aqui nunca
substitui a conferência: ela registra que o ponteiro estava errado.</p></section>

<section><h2>O que se corrige</h2>
<dl class="legenda">
<dt>Erro de transcrição</dt><dd>A palavra escrita não é a palavra dita. Corrige-se
o texto, com o trecho anterior preservado no histórico abaixo.</dd>
<dt>Erro de atribuição</dt><dd>Um nome apareceu junto de uma fala que não é da
pessoa. É o erro mais grave que este site pode cometer, e tem prioridade sobre
qualquer outro pedido. Na dúvida, o nome sai e o trecho fica sem atribuição —
o site já é desenhado para preferir o silêncio ao palpite.</dd>
<dt>Erro de data, de sessão ou de link</dt><dd>Corrige-se.</dd>
<dt>Omissão</dt><dd>Um trecho que foi dito e não aparece. O reconhecimento de
fala apaga texto sem deixar sintoma, e este é o defeito mais difícil de
perceber de fora. Apontado o minuto, o trecho é reprocessado a partir do áudio
original, que fica guardado byte a byte.</dd>
</dl>
<p><strong>O que não se corrige:</strong> o que a pessoa disse. O site não
edita fala para ficar mais apresentável, não resume e não reescreve — nem com
modelo de linguagem. Discordar do que se disse não é erro de transcrição.</p>
</section>

<section><h2>Como pedir</h2>
<p>Pelo canal de <a href="contato.html">contato</a>, informando:</p>
<ul>
<li>o <strong>endereço da página</strong> e o <strong>minuto</strong> do trecho
(cada linha do site tem o seu, e ele leva direto ao segundo do vídeo);</li>
<li>o que está escrito e o que deveria estar;</li>
<li>se for pedido de <strong>direito de resposta</strong>, dizer isso com essas
palavras — o tratamento é diferente e o prazo é outro.</li>
</ul>
<p>Não é preciso advogado, formulário nem justificativa. Um e-mail com o link e
a frase basta.</p></section>

<section><h2>Em quanto tempo</h2>
<dl class="legenda">
<dt>Erro de atribuição — nome ligado a fala que não é da pessoa</dt>
<dd>O nome sai <strong>assim que o pedido for lido</strong>, antes de qualquer
apuração. Conferir vem depois; o dano de deixar no ar corre enquanto se
confere.</dd>
<dt>Demais correções</dt>
<dd>Até <strong>{PRAZO_CORRECAO_DIAS} dias</strong> da leitura do pedido, com
resposta dizendo o que foi feito — inclusive quando a conclusão for que não
havia erro.</dd>
<dt>Direito de resposta (Lei 13.188/2015)</dt>
<dd>O pedido pode ser feito em até <strong>{PRAZO_RESPOSTA_LEGAL_DIAS} dias</strong>
da publicação. A resposta é publicada com <strong>o mesmo destaque</strong> do
trecho que a motivou: na mesma página, no mesmo lugar, sem exigir clique a
mais. Não há edição do texto da resposta.</dd>
</dl></section>

<section><h2>Histórico de edição</h2>
<p>Toda correção fica registrada aqui, com data e motivo. Página que muda
sozinha e não diz que mudou é o defeito que um sistema automatizado tem de
evitar por escrito.</p>
{registro}</section>
</article>"""
    return _pagina("Política de correção — Legis", corpo, 0)


def pagina_contato() -> str:
    faltando = [k for k, v in CONTATO.items() if not v and k != "cnpj"]
    if faltando:
        canal = f"""<div class="aviso">
<p><strong>Canal de contato ainda não publicado.</strong> Este site está em
construção e não foi divulgado. Nenhum endereço é mostrado aqui porque
<strong>nenhum foi definido</strong> — e publicar um endereço inventado num
site que promete direito de resposta seria prometer um canal que não
atende.</p>
<p class="meta">Falta preencher: {e(", ".join(faltando))}.</p>
</div>"""
    else:
        linhas = "".join(
            f"<dt>{e(k)}</dt><dd>{e(v)}</dd>"
            for k, v in CONTATO.items() if v)
        canal = f"<dl class='legenda'>{linhas}</dl>"

    corpo = f"""<article>
<h1>Contato</h1>
<p class="chamada">Correção, direito de resposta, pedido de remoção de dado
pessoal, ou dúvida sobre como um número desta página foi obtido.</p>
{canal}
<section><h2>O que já dá para fazer sem canal nenhum</h2>
<p>Toda linha deste site leva ao <strong>segundo do vídeo</strong> na fonte
original, que é pública. Antes de pedir correção, ouvir o trecho resolve a
maior parte das dúvidas — e é o que a redação faria de qualquer forma.</p>
</section>
<section><h2>Prazos</h2>
<p>Estão na <a href="correcoes.html">política de correção</a>, junto com o que
se corrige e o que não se corrige.</p></section>
</article>"""
    return _pagina("Contato — Legis", corpo, 0)


def pagina_404() -> str:
    """Página de endereço inexistente, que a maioria dos hosts estáticos usa.

    Ela existe por um motivo específico deste projeto: endereço que não existe
    e endereço de sessão que ainda não foi transcrita são coisas diferentes, e
    um "não encontrado" mudo faria as duas parecerem a mesma. A maior parte das
    sessões da Casa não está aqui.
    """
    corpo = """<article>
<h1>Não encontrei esta página</h1>
<p class="chamada">O endereço não existe neste site.</p>
<section class="aviso">
<p><strong>Se você procurava uma sessão:</strong> este site publica apenas as
sessões que já foram transcritas, e elas são uma minoria das que a Casa
transmitiu. <strong>Não estar aqui não quer dizer que a sessão não
aconteceu</strong>: quer dizer que ela ainda não passou por este processo. O
canal da Câmara continua sendo a fonte.</p>
</section>
<p><a href="index.html">Voltar ao início</a> ·
<a href="busca.html">buscar por termo</a> ·
<a href="metodologia.html">como este site é feito</a></p>
</article>"""
    return _pagina("Não encontrado — Legis", corpo, 0)


def pagina_metodologia() -> str:
    corpo = f"""<article>
<h1>Como este site é feito</h1>
<p class="chamada">Em uma frase: uma máquina transcreve o áudio da sessão, e o
site publica o texto <strong>com o minuto do vídeo ao lado</strong>. Ninguém
revisa o texto antes de ele aparecer aqui.</p>

<section class="aviso"><h2>As três coisas que mais importam</h2>
<p><strong>1. O vídeo é a fonte; isto aqui é um índice dele.</strong> Se o texto
e o vídeo discordarem, o vídeo está certo.</p>
<p><strong>2. O site quase nunca diz quem falou.</strong> Não por cautela
genérica: a identificação automática acerta 0,750 na melhor medição do projeto,
e o erro é estrutural — quem preside a mesa nunca é anunciado por ninguém, então
a fala da presidência sairia com o nome de outra pessoa. Onde a evidência não
sustenta o nome, o trecho aparece <strong>sem nome</strong>, nunca com um nome
duvidoso.</p>
<p><strong>3. O texto erra, e às vezes erra calado.</strong> O reconhecimento de
fala às vezes deixa de transcrever um pedaço sem qualquer sinal de que deixou.
Não achar algo neste site <strong>não</strong> prova que não foi dito.</p>
</section>

<section><h2>O caminho, do vídeo até a página</h2>
<ol>
<li><strong>Áudio original guardado byte a byte</strong>, com um
<code>sha256</code> que aparece na página da sessão. Sem ele nada é auditável
nem reprocessável.</li>
<li><strong>Transcrição</strong> por <code>faster-whisper</code>. O modelo e o
viés de vocabulário usados aparecem em cada página de sessão: sessões
diferentes podem ter sido transcritas com configurações diferentes, e isso muda
o texto.</li>
<li><strong>Nenhuma limpeza por modelo de linguagem.</strong> O texto não é
&ldquo;melhorado&rdquo;, resumido nem reescrito. Reescrita fluente de fala é
onde a invenção entra sem deixar rastro.</li>
<li><strong>Atribuição pelo ritual do plenário</strong>: quando a presidência
anuncia um orador, o trecho seguinte recebe aquele nome. Só esse caso recebe
nome.</li>
<li><strong>Publicação</strong> com selo de procedência por trecho e link para o
segundo do vídeo em cada linha.</li>
</ol></section>

<section><h2>Os selos, e o que cada um admite</h2>
<dl class="legenda">
<dt><span class="selo selo-ritual">ritual</span></dt>
<dd>A presidência anunciou este orador no trecho anterior. É o único caso em que
um nome é publicado — e mesmo ele é conferível no vídeo, a um clique.</dd>
<dt><span class="selo selo-propagado">propagado</span></dt>
<dd>Ninguém anunciou quem fala aqui. O sistema arrastaria o nome do orador
anterior, e é assim que ele erra. Por isso <strong>não há nome</strong>.</dd>
<dt><span class="selo selo-desconhecido">desconhecido</span></dt>
<dd>Nenhum anúncio em vigor. Falante não identificado.</dd>
</dl>
<p>Na prática, <strong>quase todo o registro sai sem nome</strong>, e esse é o
resultado correto — não uma falha do site. A página de cada sessão diz a
porcentagem exata.</p></section>

<section><h2>Sobre as contagens</h2>
<p>{AVISO_CONTAGEM}</p>
<p>A página de <a href="numeros.html">números</a> não cita pessoa alguma, e o
filtro que garante isso tem duas camadas — a lista fechada do cadastro da Casa
e um teste de maiúscula sobre o texto. As duas estão descritas lá, com o que
cada uma descarta e o que nenhuma delas alcança.</p></section>

<section><h2>O que este site não publica</h2>
<ul>
<li><strong>Página por vereador.</strong> Ela existiu e foi removida: com nome
publicável em 2 de 13 parlamentares, onze páginas nasciam vazias — e uma página
vazia com o nome de alguém no título afirma que a pessoa não falou. Uma delas
falou 742 palavras na sessão. Página que não existe não afirma nada.</li>
<li><strong>Audiência pública.</strong> Cidadão que fala em audiência não é
agente público, e indexar nome, endereço e situação de saúde de gente comum
exige política escrita antes, não depois.</li>
<li><strong>Ranking de quem mais falou</strong>, ou qualquer número que dependa
de saber quem falou.</li>
</ul></section>

<section><h2>Erros, e como pedir correção</h2>
<p>Na <a href="correcoes.html">política de correção</a>: o que se corrige, como
se pede e em quanto tempo. Erro de atribuição — um nome ligado a fala que não é
da pessoa — sai do ar assim que o pedido é lido, antes de qualquer
apuração.</p></section>
</article>"""
    return _pagina("Como este site é feito — Legis", corpo, 0)


# ---------------------------------------------------------------------------
# A trava
# ---------------------------------------------------------------------------

def nomes_do_cadastro(cad: Cadastro) -> list[str]:
    """Toda forma pela qual um vereador do cadastro pode ser nomeado.

    Escopo de falante (invariante 2). É o que a trava da transcrição precisa:
    ela vigia a área de atribuição, e só vereador pode ser apontado como
    orador. Para a página de estatística, que não pode citar pessoa alguma,
    use `nomes_de_pessoas`.
    """
    fora: list[str] = []
    for v in cad.vereadores:
        fora.extend(v.nomes)
    return [n for n in dict.fromkeys(fora) if n.strip()]


def nomes_de_pessoas(cad: Cadastro) -> list[str]:
    """Vereador e entidade: ex-vereador, secretário, deputado, servidor.

    A regra da página de números é "nenhuma pessoa", e secretário é pessoa. O
    escopo ampliado existe no cadastro justamente porque essas pessoas são
    citadas em plenário sem poder falar (invariante 2); aqui elas entram na
    lista do que não pode aparecer.

    Topônimo fica de fora: é coisa, e o `tipo` do cadastro já garante isso.
    """
    fora = list(nomes_do_cadastro(cad))
    for ent in cad.config.entidades:
        fora.extend(ent.nomes)
    return [n for n in dict.fromkeys(fora) if n.strip()]


def verificar_pagina(pagina: str, cad: Cadastro, origem: str = "?") -> None:
    """Reprova o build se procedência fraca sair com nome. Levanta ErroSitio.

    Roda sobre o HTML renderizado, de propósito: uma trava que consulta a mesma
    estrutura que produziu a página não detecta o erro de quem alterou a
    renderização. Ela precisa ler o que o leitor leria.

    O texto falado é ignorado na varredura de nomes, e tem de ser: "com a
    palavra o vereador <nome>" é o que se ouviu, e censurá-lo seria
    apagar a evidência em vez de qualificá-la. O que se verifica é a área de
    atribuição: tudo no bloco que não é fala transcrita.
    """
    achou_bloco = False
    for m in _BLOCO_FALA.finditer(pagina):
        achou_bloco = True
        proc, corpo = m.group("proc"), m.group("corpo")
        if proc not in PROCEDENCIAS:
            raise ErroSitio(f"{origem}: procedência fora do vocabulário: {proc!r}")

        spans = _SPAN_FALANTE.findall(corpo)
        atribuicao = _TEXTO_FALADO.sub(r"\1", corpo)

        if proc in PUBLICAVEIS:
            if len(spans) != 1:
                raise ErroSitio(
                    f"{origem}: bloco {proc!r} deveria ter exatamente um nome, "
                    f"tem {len(spans)}"
                )
            continue

        # Procedência fraca: nem span de falante, nem nome do cadastro em
        # lugar nenhum da área de atribuição (título, aria-label, link).
        if spans:
            raise ErroSitio(
                f"{origem}: TRAVA DA FASE 7 — segmento {proc!r} saiu com nome "
                f"atribuído: {spans!r}. Procedência fraca aparece SEM NOME. "
                "Ver docs/invariantes.md, tipos de erro de atribuição."
            )
        # A varredura é sobre a área de atribuição crua, com tags e atributos.
        # Apagar as tags antes de varrer deixava passar o nome escondido em
        # `title=`, que para o leitor é atribuição igual. Foi o controle
        # positivo `test_trava_reprova_nome_vazado_por_atributo` que mostrou
        # o buraco, e é por isso que ele existe.
        for nome in nomes_do_cadastro(cad):
            if re.search(rf"\b{re.escape(nome)}\b", atribuicao, re.IGNORECASE):
                raise ErroSitio(
                    f"{origem}: TRAVA DA FASE 7 — nome {nome!r} do cadastro "
                    f"aparece na área de atribuição de um bloco {proc!r}. "
                    "Procedência fraca aparece SEM NOME."
                )
    if not achou_bloco and "class=\"transcricao\"" in pagina:
        raise ErroSitio(f"{origem}: página de transcrição sem nenhum bloco de fala")


def verificar_sem_pessoa(pagina: str, cadastros: Iterable[Cadastro],
                         origem: str = "?") -> None:
    """Reprova a página se qualquer nome do cadastro aparecer nela.

    É a trava das páginas de estatística, e ela é mais dura que a da
    transcrição por um motivo simples: ali existe fala transcrita, que é
    evidência e não pode ser censurada; aqui não existe texto de ninguém: a
    página inteira é escrita pelo gerador. Então nenhum nome tem o que fazer
    nela, em lugar nenhum, nem dentro de atributo.

    Varre os cadastros de todas as cidades do build, não só o da página: a
    página de período mistura cidades, e um nome de Goiânia numa lista de
    termos de Itaperuna passaria por uma trava que só olhasse o cadastro local.

    O que esta trava não alcança: nome de quem não está no cadastro. Contra
    esse, o que existe é o gate de maiúscula de `legis/estatistica.py`, que é
    heurístico e não está medido. A trava é a lista fechada; o gate é o resto.
    """
    for cad in cadastros:
        for nome in nomes_de_pessoas(cad):
            if re.search(rf"\b{re.escape(nome)}\b", pagina, re.IGNORECASE):
                raise ErroSitio(
                    f"{origem}: TRAVA DE ESTATÍSTICA — nome {nome!r} do "
                    f"cadastro de {cad.cidade} aparece numa página que não "
                    "pode citar ninguém."
                )


def verificar_noindex(saida: Path) -> int:
    """Toda página HTML gerada precisa pedir para não ser indexada.

    Varre a saída, não a lista de páginas que o gerador acha que escreveu. A
    diferença é a razão de a função existir: uma página nova, acrescentada por
    quem não leu isto, entra na varredura sozinha. Uma conferência à mão, ou
    uma lista de páginas mantida em paralelo, protege só o que já existia no
    dia em que foi escrita.

    Devolve quantas páginas conferiu, e falha se não conferiu nenhuma: zero
    páginas varridas passaria como sucesso de um detector que não olhou nada.
    """
    paginas = sorted(saida.rglob("*.html"))
    faltando = [p for p in paginas
                if 'name="robots"' not in p.read_text(encoding="utf-8")
                or "noindex" not in p.read_text(encoding="utf-8")]
    if faltando:
        raise ErroSitio(
            "páginas sem `noindex`: "
            + ", ".join(str(p.relative_to(saida)) for p in faltando)
            + ". O site não é indexado antes de haver número de erro de atribuição."
        )
    robots = saida / "robots.txt"
    if not robots.exists():
        raise ErroSitio("falta `robots.txt` na raiz da saída")
    texto = robots.read_text(encoding="utf-8")
    if "User-agent: *" not in texto or "Disallow: /" not in texto:
        raise ErroSitio("`robots.txt` não bloqueia tudo")
    if not paginas:
        raise ErroSitio("nenhuma página HTML foi gerada — nada foi verificado")
    return len(paginas)


# ---------------------------------------------------------------------------
# Índice de busca
# ---------------------------------------------------------------------------

def indice_busca(cidades: Sequence[tuple[str, Cadastro, list[SessaoSite]]]
                 ) -> list[dict[str, Any]]:
    """Índice estático. `nome` só existe onde a procedência permite."""
    linhas: list[dict[str, Any]] = []
    for slug, cad, sessoes in cidades:
        for s in sessoes:
            for at in s.atribuicoes:
                if not at.texto.strip():
                    continue
                linhas.append({
                    "c": slug,
                    "cn": f"{cad.cidade}/{cad.uf}",
                    "s": s.video_id,
                    "st": s.titulo,
                    "d": s.data,
                    "t": int(at.inicio),
                    "p": at.procedencia,
                    # O modelo viaja com a linha porque o recorte da busca
                    # precisa dele: o acumulado da cidade conta só as sessões
                    # do modelo de referência, e o link tem de recortar igual.
                    "m": s.modelo,
                    "n": cad.nome_de(at.falante) if (at.publicavel and at.falante) else None,
                    "x": at.texto,
                    "v": link_video(s.url_video, at.inicio),
                })
    return linhas


BUSCA_JS = r"""// Busca estática, no navegador. Sem rede, sem servidor.
let IDX = [];
const q = document.getElementById('q');
const r = document.getElementById('r');
const st = document.getElementById('status');

const dobra = s => s.normalize('NFD').replace(/[̀-ͯ]/g, '').toLowerCase();

// Quebra em palavras IGUAL à de `legis/estatistica.py`. A página de números
// publica "N trechos" e manda o leitor para cá com `exato=1`; se as duas
// quebras divergirem, o site desmente o próprio número, que é pior do que não
// tê-lo publicado.
//
// Conferido contra o corpus real em 2026-09-21, rodando ESTAS linhas num motor
// JS: 15 de 15 termos com a contagem idêntica à do Python. O controle positivo
// do mesmo cheque mostra que a comparação distingue alguma coisa: em modo
// subcadeia, `pública` dá 9 e não 8.
//
// ESSA CONFERÊNCIA MEDIU UM EIXO SÓ, E O OUTRO ESTAVA QUEBRADO. A quebra de
// palavra estava certa; o RECORTE não existia, e 12 dos 26 links publicados
// mostravam número diferente do que a página afirmava. Refeita cobrindo os
// dois: 26 de 26 conferem com recorte, 12 divergiriam sem ele.
//
// A lição vale mais que o conserto: controle que verifica um eixo não
// verifica os outros, e um controle verde num eixo dá a sensação de cobertura
// que ele não tem. Vale para esta função e para qualquer trava do projeto.
//
// As duas conferências são manuais e não estão na suíte: exigem um motor JS, e
// a suíte não deve passar a depender de um. O que está na suíte é o cheque em
// Python sobre TODOS os links publicados, com o controle que mostra o escopo
// importando (`test_todo_link_de_termo_devolve_o_numero_que_a_pagina_afirma`).
const TOKEN = /[a-zà-ÿ][a-zà-ÿ'’-]*/g;
const toks = s => new Set(dobra(s).match(TOKEN) || []);

const par = new URLSearchParams(location.search);
// `exato` e o recorte vêm da URL e não têm controle na interface de propósito:
// eles existem para reproduzir uma contagem publicada, não para ser opção de
// busca. O recorte é o que faltava: sem ele o link da página de números caía
// numa busca sobre o índice INTEIRO e mostrava outro número.
let EXATO = par.get('exato') === '1';
const CIDADE = par.get('c') || '';
const SESSAO = par.get('s') || '';
const MODELO = par.get('m') || '';
const RECORTADO = !!(CIDADE || SESSAO || MODELO);
if (par.get('q')) q.value = par.get('q');

const noRecorte = o => (!CIDADE || o.c === CIDADE) &&
                       (!SESSAO || o.s === SESSAO) &&
                       (!MODELO || o.m === MODELO);

fetch('indice.json').then(x => x.json()).then(d => {
  IDX = d.map(o => Object.assign({k: dobra(o.x), w: toks(o.x)}, o));
  mostraRecorte();
  st.textContent = escopoAtual().length + ' trechos no recorte atual.';
  if (q.value) buscar();
});

function escopoAtual() { return RECORTADO ? IDX.filter(noRecorte) : IDX; }

// O recorte aparece, e dá para sair dele. Filtrar sem mostrar seria devolver
// menos trechos do que o leitor espera sem dizer por quê, a mesma família de
// defeito que o número que não confere, pela porta oposta.
function mostraRecorte() {
  const alvo = document.getElementById('recorte');
  if (!alvo || !RECORTADO) return;
  const um = escopoAtual()[0];
  const partes = [];
  if (CIDADE) partes.push(um ? um.cn : CIDADE);
  if (SESSAO) partes.push(um ? um.st : SESSAO);
  if (MODELO) partes.push('transcrição por ' + MODELO);
  alvo.innerHTML = '<strong>Busca restrita a:</strong> ' +
    escapa(partes.join(' · ')) + '. É o mesmo recorte da contagem publicada na ' +
    'página de números. <a href="busca.html?q=' + encodeURIComponent(q.value) +
    '">buscar em tudo</a>';
  alvo.hidden = false;
}

function realca(texto, termo) {
  const i = dobra(texto).indexOf(termo);
  if (i < 0) return escapa(texto);
  return escapa(texto.slice(0, i)) + '<mark>' +
         escapa(texto.slice(i, i + termo.length)) + '</mark>' +
         escapa(texto.slice(i + termo.length));
}
function escapa(s) {
  return s.replace(/[&<>"]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
}

const TETO = 200;

function buscar() {
  const termo = dobra(q.value.trim());
  const base = escopoAtual();
  if (termo.length < 2) { r.innerHTML = ''; st.textContent = base.length + ' trechos no recorte atual.'; return; }
  // Conta ANTES de cortar em TETO. Contar depois fazia o total virar "200+"
  // e deixava de bater com o número publicado assim que um termo passasse do
  // teto: o mesmo defeito do escopo, por outro caminho.
  const todos = base.filter(o => EXATO ? o.w.has(termo) : o.k.includes(termo));
  const hits = todos.slice(0, TETO);
  st.textContent = todos.length + ' trecho(s) para "' +
    q.value.trim() + '"' + (EXATO ? ', como palavra inteira' : '') +
    (RECORTADO ? ', no recorte acima' : '') + '.' +
    (todos.length > TETO ? ' Mostrando os ' + TETO + ' primeiros.' : '');
  r.innerHTML = hits.map(o => {
    // O nome só é escrito quando o índice o traz. Procedência fraca vem com
    // n = null, e aqui isso vira "falante não identificado", nunca um palpite.
    const quem = o.n
      ? '<span class="falante">' + escapa(o.n) + '</span>'
      : '<span class="sem-nome">falante não identificado</span>';
    return '<li><div class="cab">' + quem +
      '<span class="selo selo-' + o.p + '">' + o.p + '</span></div>' +
      '<p class="texto">' + realca(o.x, termo) + '</p>' +
      '<p class="meta"><a href="' + o.c + '/sessao/' + o.s + '.html#t' + o.t + '">' +
      escapa(o.cn) + ' · ' + escapa(o.st) + '</a> · ' +
      '<a href="' + o.v + '" rel="nofollow noopener" target="_blank">ver no vídeo</a></p></li>';
  }).join('');
}
// Digitar solta o modo exato: a partir daí é busca livre, não a reprodução de
// um número publicado, e deixar `exato` ligado sem mostrar devolveria menos
// resultados do que o leitor espera sem dizer por quê.
q.addEventListener('input', () => { EXATO = false; buscar(); });
"""


ESTILO = """/* Legis: o layout trata incerteza como conteúdo, não como nota de
   rodapé. O selo de procedência tem o mesmo peso visual que o nome, e o bloco
   sem nome não é mais apagado que o bloco com nome: ele é o estado normal. */
:root{
  --tinta:#16181d; --fundo:#fbfaf8; --papel:#fff; --linha:#e2ded6;
  --meta:#666; --acento:#1f4e79;
  --ritual:#1c6b3f; --ritual-bg:#e8f4ec;
  --propagado:#8a5a00; --propagado-bg:#fbf1dd;
  --desconhecido:#5a5f6b; --desconhecido-bg:#eceef1;
  --voz:#1f4e79; --voz-bg:#e6eef6;
  --aviso-bg:#fff8e6; --aviso-borda:#e0b93a;
}
@media (prefers-color-scheme: dark){
  :root{
    --tinta:#e6e3dd; --fundo:#14161a; --papel:#1b1e24; --linha:#2e333c;
    --meta:#9aa1ad; --acento:#8ab4e8;
    --ritual:#7fd3a4; --ritual-bg:#14301f;
    --propagado:#e0b060; --propagado-bg:#332714;
    --desconhecido:#a8b0bd; --desconhecido-bg:#23272e;
    --voz:#8ab4e8; --voz-bg:#16263a;
    --aviso-bg:#2b2413; --aviso-borda:#7a6521;
  }
}
*{box-sizing:border-box}
[hidden]{display:none!important}
body{margin:0;background:var(--fundo);color:var(--tinta);
  font:16px/1.65 Charter,"Iowan Old Style",Georgia,serif;}
main{max-width:46rem;margin:0 auto;padding:1.5rem 1.15rem 4rem}
.topo{display:flex;justify-content:space-between;align-items:center;gap:1rem;
  padding:.7rem 1.15rem;border-bottom:1px solid var(--linha);background:var(--papel);
  position:sticky;top:0;z-index:5}
.marca{font-weight:700;text-decoration:none;color:var(--tinta);letter-spacing:.01em}
.topo nav{display:flex;flex-wrap:wrap;gap:.4rem .85rem;justify-content:flex-end}
.topo nav a{color:var(--acento);font-size:.9rem}
a{color:var(--acento)}
h1{font-size:1.65rem;line-height:1.25;margin:.4rem 0 .3rem}
h2{font-size:1.1rem;margin:2rem 0 .6rem;padding-bottom:.25rem;
  border-bottom:1px solid var(--linha)}
.migalha{font-size:.85rem;margin-bottom:.4rem}
.meta{color:var(--meta);font-size:.87rem;margin:.2rem 0}
.chamada{font-size:1.05rem}
.nota{font-size:.9rem;background:var(--papel);border-left:3px solid var(--linha);
  padding:.55rem .8rem;margin:.8rem 0}
.proc{font-size:.8rem;color:var(--meta)}
code{font:.85em/1 ui-monospace,SFMono-Regular,Menlo,monospace;word-break:break-all}

/* Aviso: não é rodapé. Fica acima da transcrição e tem cor própria. */
.aviso{background:var(--aviso-bg);border:1px solid var(--aviso-borda);
  border-radius:6px;padding:.9rem 1.05rem;margin:1.4rem 0}
.aviso h2{margin-top:0;border:0}
.aviso p{margin:.5rem 0;font-size:.93rem}
.destaque{font-size:1rem!important}

.contagem{width:100%;border-collapse:collapse;font-size:.87rem;margin:.7rem 0}
.contagem th,.contagem td{text-align:left;padding:.3rem .45rem;
  border-bottom:1px solid var(--aviso-borda)}
.contagem .num{text-align:right;font-variant-numeric:tabular-nums}
.legenda{margin:.6rem 0 0;font-size:.86rem}
.legenda dt{margin-top:.45rem;font-weight:700}
.legenda dd{margin:.15rem 0 0 0;color:var(--meta)}
.termos{margin:.8rem 0 1.6rem}
.termos h3{font-size:1rem;margin:.6rem 0 .3rem}
.contagem td a{text-decoration:none}
.contagem td a:hover{text-decoration:underline}
ol{padding-left:1.2rem}
ol li,ul li{margin:.3rem 0}

/* Bloco de fala */
.fala{background:var(--papel);border:1px solid var(--linha);border-radius:6px;
  padding:.7rem .9rem;margin:.75rem 0}
.fala[data-procedencia="propagado"],.fala[data-procedencia="desconhecido"]{
  border-style:dashed}
.cab{display:flex;flex-wrap:wrap;align-items:center;gap:.45rem;margin-bottom:.35rem}
.quem{text-decoration:none}
.falante{font-weight:700;font-size:1rem}
.sem-nome{font-weight:700;font-size:1rem;color:var(--meta);font-style:italic}
.selo{font:600 .7rem/1 ui-monospace,SFMono-Regular,Menlo,monospace;
  text-transform:uppercase;letter-spacing:.06em;padding:.25rem .45rem;border-radius:3px}
.selo-ritual{color:var(--ritual);background:var(--ritual-bg)}
.selo-voz{color:var(--voz);background:var(--voz-bg)}
.selo-propagado{color:var(--propagado);background:var(--propagado-bg)}
.selo-desconhecido{color:var(--desconhecido);background:var(--desconhecido-bg)}
.suspeito{font-size:.7rem;color:var(--propagado);border:1px dashed currentColor;
  padding:.18rem .4rem;border-radius:3px}
.ancora{font-size:.78rem;color:var(--meta)}
/* O clipe é evidência, então fica embaixo do trecho que ele prova, e não numa
   aba, não num modal. A nota que o acompanha diz DE ONDE o clipe começa,
   porque um clipe que não pega o anúncio não prova o nome. */
.evidencia{margin:.6rem 0 .2rem;padding:.5rem .6rem;border-left:3px solid var(--ritual);
  background:var(--ritual-bg);border-radius:0 4px 4px 0}
audio.clipe{width:100%;max-width:34rem;height:2.2rem;display:block}
.evidencia-nota{font-size:.76rem;color:var(--meta);margin:.35rem 0 0}
.evidencia-falta{font-size:.76rem;color:var(--propagado);margin:.5rem 0 .2rem;
  border-left:3px dashed currentColor;padding-left:.6rem}
/* Decisões. Visual deliberadamente DIFERENTE do bloco de fala: aqui a fonte é
   documental e o leitor não pode confundir "a ata diz que propôs" com "o
   sistema acha que falou". */
.deliberacao{border:1px solid var(--linha);border-radius:6px;padding:.7rem .8rem;
  margin:.6rem 0}
.deliberacao .cab{display:flex;gap:.6rem;align-items:baseline;flex-wrap:wrap}
.res{font-size:.7rem;text-transform:uppercase;letter-spacing:.04em;
  padding:.1rem .4rem;border-radius:3px;font-weight:600}
.res-aprovado{color:var(--ritual);background:var(--ritual-bg)}
.res-rejeitado,.res-mantido{color:var(--propagado);background:var(--propagado-bg)}
.res-sobrestado,.res-retirado,.res-adiado,.res-nenhum{color:var(--meta);
  background:var(--fundo-alt)}
.materia{font-weight:600;font-size:.86rem}
.autoria{font-size:.8rem;color:var(--meta);margin:.35rem 0 .2rem}
.autor{color:var(--texto);font-weight:600}
.autor-orgao{font-style:italic}
.autor-ata{font-weight:600}
.nota-autor{font-size:.68rem;color:var(--propagado);border:1px dashed currentColor;
  border-radius:3px;padding:0 .25rem;margin-left:.35rem;cursor:help}
.ementa{margin:.3rem 0;font-size:.92rem}
.fonte summary{font-size:.74rem;color:var(--meta);cursor:pointer}
.fonte blockquote{font-size:.78rem;color:var(--meta);margin:.4rem 0 0;
  padding-left:.6rem;border-left:2px solid var(--linha)}
.pauta h2 .meta{font-weight:400;font-size:.8rem;margin-left:.5rem}
/* A semana. O atraso do registro vem antes do conteúdo, e em destaque: um
   registro que não declara a própria defasagem parece atual por omissão. */
.atraso-forte{border-left:4px solid var(--propagado);background:var(--propagado-bg);
  padding:.6rem .8rem;border-radius:0 5px 5px 0;margin:.8rem 0}
.atraso-ok{font-size:.85rem;color:var(--meta);margin:.5rem 0}
.semana{margin:1.4rem 0}
.semana h2{font-size:1rem;border-bottom:1px solid var(--linha);padding-bottom:.3rem}
.lista-semana{list-style:none;padding:0;margin:.5rem 0}
.linha-semana{display:flex;gap:.5rem;align-items:baseline;flex-wrap:wrap;
  padding:.45rem 0;border-bottom:1px solid var(--linha)}
.cidade-tag{font-size:.7rem;text-transform:uppercase;letter-spacing:.04em;
  color:var(--meta);border:1px solid var(--linha);border-radius:3px;padding:0 .3rem}
.ementa-curta{flex:1 1 20rem;font-size:.86rem}
.linha-semana .autoria{margin:0;font-size:.78rem}
.ver{font-size:.74rem;white-space:nowrap}
.duas-fontes{border:1px solid var(--linha);border-radius:6px;padding:.8rem 1rem;
  margin:1rem 0}
.duas-fontes p{font-size:.92rem}
@media (max-width:620px){.linha-semana{gap:.3rem}.ementa-curta{flex:1 1 100%}}
.texto{margin:.3rem 0;display:flex;gap:.6rem;align-items:baseline;
  scroll-margin-top:4.5rem}
.texto:target{background:var(--aviso-bg);outline:2px solid var(--aviso-borda);
  outline-offset:3px;border-radius:3px}
.t{font:.78rem/1.6 ui-monospace,SFMono-Regular,Menlo,monospace;
  flex:0 0 auto;text-decoration:none;font-variant-numeric:tabular-nums}
.t:hover{text-decoration:underline}
.fala-txt{flex:1 1 auto}

ul.sessoes,ul.falas,ol.resultados{list-style:none;padding:0;margin:.5rem 0}
ul.sessoes li,ul.falas li,ol.resultados li{background:var(--papel);
  border:1px solid var(--linha);border-radius:6px;padding:.6rem .8rem;margin:.45rem 0}
ul.sessoes li a{font-weight:700;display:block}
ul.sessoes .meta{display:block}
.vazio{color:var(--meta);font-style:italic}

#f{margin:1rem 0}
#q{width:100%;padding:.65rem .8rem;font:1rem/1.4 inherit;border-radius:6px;
  border:1px solid var(--linha);background:var(--papel);color:var(--tinta)}
mark{background:#ffe9a8;color:#16181d;padding:0 .1em}
.resultados .texto{display:block}

.rodape{border-top:1px solid var(--linha);background:var(--papel);
  padding:1.1rem 1.15rem;color:var(--meta);font-size:.84rem}
.rodape p{max-width:46rem;margin:0 auto}
@media (max-width:30rem){
  .texto{display:block}
  .t{display:block;margin-bottom:.1rem}
}
"""


# ---------------------------------------------------------------------------
# Construção
# ---------------------------------------------------------------------------

def cidades_disponiveis(raiz_cidades: Path = RAIZ_CIDADES) -> list[str]:
    return sorted(p.stem for p in raiz_cidades.glob("*.yaml"))


def clipes_da_sessao_no_site(sessao: SessaoSite, destino: Path,
                             raiz_dados: Path, slug: str,
                             ) -> tuple[dict[int, Clipe], int]:
    """Corta os clipes desta sessão. Devolve `(clipes, turnos_sem_clipe)`.

    Áudio original ausente não derruba o build: guardar ou não o original é
    política de armazenamento, e o site segue honesto porque cada linha tem o
    link do vídeo. Mas a ausência é contada e a página a escreve: o que não
    pode acontecer é publicar nome sem evidência em silêncio.

    ffmpeg ausente é outra coisa: é ferramenta faltando, e `cortar` levanta
    `ErroClipe`. Quem não quer clipe desliga com `clipes=False`, o
    que é uma decisão; descobrir no fim que nenhum clipe saiu não é.
    """
    blocos = [b for b in turnos(sessao.atribuicoes)
              if b[0].publicavel and b[0].falante]
    if not blocos:
        return {}, 0

    origem = raiz_dados / slug / "originais" / f"{sessao.video_id}.webm"
    if not origem.exists():
        return {}, len(blocos)
    return clipes_de_sessao(blocos, sessao.video_id, origem, destino), 0


def construir(saida: Path = SAIDA_PADRAO,
              apenas: Sequence[str] | None = None,
              raiz_cidades: Path = RAIZ_CIDADES,
              raiz_dados: Path = RAIZ_DADOS,
              caminho_correcoes: Path = CAMINHO_CORRECOES,
              limpar: bool = True,
              clipes: bool = True) -> dict[str, Any]:
    """Gera o site. Reprova o build se a trava de atribuição disparar."""
    slugs = list(apenas) if apenas else cidades_disponiveis(raiz_cidades)
    montadas: list[tuple[str, Cadastro, list[SessaoSite]]] = []
    for slug in slugs:
        cad = Cadastro.carregar(raiz_cidades / f"{slug}.yaml")
        sessoes = carregar_sessoes(cad, slug, raiz=raiz_dados)
        montadas.append((slug, cad, sessoes))

    com_sessao = [t for t in montadas if t[2]]
    if not com_sessao:
        raise ErroSitio(
            "nenhuma cidade tem sessão transcrita. O site não nasce vazio: "
            "sem transcrição não há registro a publicar."
        )

    if limpar and saida.exists():
        shutil.rmtree(saida)
    saida.mkdir(parents=True, exist_ok=True)

    todos_cadastros = [cad for _, cad, _ in com_sessao]
    correcoes = carregar_correcoes(caminho_correcoes)

    paginas = 0
    clipes_cortados = 0
    clipes_faltando = 0
    decisoes_por_cidade: list[tuple[str, Cadastro, list[SessaoDecidida]]] = []
    deliberacoes_publicadas = 0
    deliberacoes_sem_resultado = 0
    nomes_fora_do_cadastro: set[str] = set()
    (saida / "estilo.css").write_text(ESTILO, encoding="utf-8")
    (saida / "busca.js").write_text(BUSCA_JS, encoding="utf-8")
    (saida / "robots.txt").write_text(ROBOTS_TXT, encoding="utf-8")
    (saida / "_headers").write_text(CABECALHOS, encoding="utf-8")
    (saida / "index.html").write_text(pagina_inicial(com_sessao), encoding="utf-8")
    (saida / "busca.html").write_text(pagina_busca(), encoding="utf-8")
    (saida / "metodologia.html").write_text(pagina_metodologia(), encoding="utf-8")
    (saida / "correcoes.html").write_text(pagina_correcoes(correcoes),
                                          encoding="utf-8")
    (saida / "contato.html").write_text(pagina_contato(), encoding="utf-8")
    (saida / "404.html").write_text(pagina_404(), encoding="utf-8")
    paginas += 6

    pag = pagina_numeros(com_sessao)
    verificar_sem_pessoa(pag, todos_cadastros, "numeros.html")
    (saida / "numeros.html").write_text(pag, encoding="utf-8")
    paginas += 1

    for slug, cad, sessoes in com_sessao:
        dcid = saida / slug
        (dcid / "sessao").mkdir(parents=True, exist_ok=True)

        pag = pagina_cidade(cad, slug, sessoes)
        verificar_pagina(pag, cad, f"{slug}/index.html")
        (dcid / "index.html").write_text(pag, encoding="utf-8")
        paginas += 1

        decisoes = carregar_decisoes(cad, slug, raiz_dados)
        decisoes_por_cidade.append((slug, cad, decisoes))
        pag = pagina_decisoes(cad, slug, decisoes)
        (dcid / "decisoes.html").write_text(pag, encoding="utf-8")
        paginas += 1
        deliberacoes_publicadas += sum(
            len(x.leitura.deliberacoes) for x in decisoes)
        deliberacoes_sem_resultado += sum(
            x.leitura.indeterminadas for x in decisoes)
        nomes_fora_do_cadastro |= {
            n for x in decisoes for n in x.leitura.nomes_sem_cadastro}

        pag = pagina_numeros_cidade(
            cad, slug, sessoes,
            outros=[c for c in todos_cadastros if c is not cad])
        verificar_sem_pessoa(pag, todos_cadastros, f"{slug}/numeros.html")
        (dcid / "numeros.html").write_text(pag, encoding="utf-8")
        paginas += 1

        for s in sessoes:
            cl: dict[int, Clipe] | None = None
            if clipes:
                cl, faltou = clipes_da_sessao_no_site(
                    s, dcid / "clipe", raiz_dados, slug)
                clipes_cortados += len(cl)
                clipes_faltando += faltou
            pag = pagina_sessao(s, cad, cl)
            verificar_pagina(pag, cad, f"{slug}/sessao/{s.video_id}.html")
            (dcid / "sessao" / f"{s.video_id}.html").write_text(pag, encoding="utf-8")
            paginas += 1

    pag = pagina_semana(decisoes_por_cidade)
    (saida / "semana.html").write_text(pag, encoding="utf-8")
    paginas += 1

    idx = indice_busca(com_sessao)
    (saida / "indice.json").write_text(
        json.dumps(idx, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")

    # Procedência viaja com o dado, não só com a interface (invariante 5).
    dados = {
        slug: {
            s.video_id: {
                "titulo": s.titulo, "data": s.data, "url": s.url_video,
                "vies": s.vies, "sha256_original": s.sha256_original,
                "resumo": s.resumo,
                "segmentos": [a.para_json() for a in s.atribuicoes],
            } for s in sessoes
        } for slug, _, sessoes in com_sessao
    }
    (saida / "dados.json").write_text(
        json.dumps(dados, ensure_ascii=False, indent=1), encoding="utf-8")

    total = {p: 0 for p in PROCEDENCIAS}
    for _, _, sessoes in com_sessao:
        for s in sessoes:
            for p in PROCEDENCIAS:
                total[p] += s.resumo["palavras"][p]
    palavras = sum(total.values()) or 1
    verificadas = verificar_noindex(saida)
    return {
        "saida": str(saida),
        "cidades": [slug for slug, _, _ in com_sessao],
        "sessoes": sum(len(ss) for _, _, ss in com_sessao),
        "paginas": paginas,
        "paginas_com_noindex": verificadas,
        "correcoes_registradas": len(correcoes),
        "trechos_indexados": len(idx),
        # Os dois juntos, sempre. `clipes_cortados` sozinho é o número que
        # agrada; `clipes_faltando` é o número que diz quantos trechos o site
        # nomeia sem poder mostrar a prova.
        "clipes_cortados": clipes_cortados,
        "clipes_faltando": clipes_faltando,
        "deliberacoes_publicadas": deliberacoes_publicadas,
        # Item de pauta cujo resultado não foi achado no texto. Vai junto do
        # total pelo mesmo motivo de `clipes_faltando`: o número que agrada
        # nunca viaja sozinho.
        "deliberacoes_sem_resultado": deliberacoes_sem_resultado,
        # Nomes que a ata traz e o cadastro não tem. É achado, não erro: a
        # ata é fonte de nomes independente do áudio e expõe lacuna que
        # nenhuma sessão transcrita mostraria. Alimenta a fila humana.
        "nomes_da_ata_fora_do_cadastro": sorted(nomes_fora_do_cadastro),
        "palavras_por_procedencia": total,
        "fracao_com_nome": round(
            sum(total[p] for p in PUBLICAVEIS) / palavras, 4),
    }


def _main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("construir", help="gera o site estático")
    c.add_argument("--saida", type=Path, default=SAIDA_PADRAO)
    c.add_argument("--cidade", action="append", dest="cidades")
    c.add_argument("--sem-clipe", action="store_true", dest="sem_clipe",
                   help="não corta clipe de áudio (build mais rápido; o site "
                        "diz em cada trecho nomeado que a evidência falta)")
    a = ap.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(message)s")
    try:
        r = construir(saida=a.saida, apenas=a.cidades,
                      clipes=not a.sem_clipe)
    except (ErroSitio, ErroClipe) as exc:
        print(f"BUILD REPROVADO: {exc}", file=sys.stderr)
        return 1

    print(json.dumps(r, ensure_ascii=False, indent=2))
    print(f"\nabra: file://{Path(r['saida']).resolve()}/index.html")
    return 0


if __name__ == "__main__":
    raise SystemExit(_main())
