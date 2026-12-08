"""Testes do site estático: a trava do build e as páginas que se recusam a afirmar.

A trava é o motivo deste arquivo existir. Um detector que nunca disparou não
foi verificado, e isso já aconteceu três vezes neste projeto. Por isso metade
destes testes são controles positivos: eles constroem a violação à mão e exigem
que o build reprove.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from tests import cadastro_gerado as G
from legis.cadastro import Cadastro
from legis.estatistica import (
    MODELO_PUBLICAVEL,
    contar_trechos,
    dobrar,
    tokens_de_nomes,
    vocabulario,
)
from legis.procedencia import PUBLICAVEIS, atribuir
from tests.sitio_sintetico import SLUG, montar as montar_sintetico
from legis.sitio import (
    CONTATO,
    ErroSitio,
    construir,
    carregar_correcoes,
    carregar_sessoes,
    data_da_sessao,
    escolher_transcricao,
    indice_busca,
    link_video,
    modelo_da_transcricao,
    pagina_contato,
    pagina_correcoes,
    pagina_numeros_cidade,
    pagina_sessao,
    relogio,
    textos_de,
    verificar_noindex,
    verificar_pagina,
    verificar_sem_pessoa,
    vocabularios_de,
)

RAIZ = Path(__file__).resolve().parents[1]


_PORTO = G.carregar("porto-exemplo")
_U = G.unicos(_PORTO)
NOME, ID = _U[0].nome_parlamentar, _U[0].id
NOME2 = _U[1].nome_parlamentar
NOME3, CIVIL3 = _U[2].nome_parlamentar, _U[2].nome_civil

@pytest.fixture(scope="module")
def cad_goiania() -> Cadastro:
    return Cadastro.carregar(RAIZ / "tests" / "cadastros" / "vila-exemplo.yaml")



@pytest.fixture(scope="module")
def cad() -> Cadastro:
    return Cadastro.carregar(RAIZ / "tests" / "cadastros" / "porto-exemplo.yaml")


# As páginas de sessão e o build completo rodam sobre uma câmara inventada (tests/sitio_sintetico.py), para que os
# controles do varredor não dependam da transcrição de uma câmara real estar no ambiente.
_FONTE: dict = {}


@pytest.fixture(scope="module")
def sintetico(tmp_path_factory):
    cidades, dados = montar_sintetico(tmp_path_factory.mktemp("sitio"))
    _FONTE.update(raiz_cidades=cidades, raiz_dados=dados)
    return cidades, dados


@pytest.fixture(scope="module")
def cad_s(sintetico) -> Cadastro:
    return Cadastro.carregar(sintetico[0] / f"{SLUG}.yaml")


@pytest.fixture(scope="module")
def sessoes(cad_s, sintetico):
    ss = carregar_sessoes(cad_s, SLUG, raiz=sintetico[1])
    assert ss, "a câmara inventada tem de ter sessões transcritas"
    return ss


def bloco(proc: str, cab: str, texto: str = "Bom dia a todos.") -> str:
    return (f'<article class="fala" data-procedencia="{proc}">'
            f'<div class="cab">{cab}</div>'
            f'<p class="texto">{texto}</p></article>')


# ---------------------------------------------------------------------------
# Controles positivos da trava: ela precisa disparar
# ---------------------------------------------------------------------------

def test_trava_reprova_nome_em_bloco_propagado(cad):
    """O caso exato que a trava existe para impedir: nome em bloco propagado."""
    pagina = bloco("propagado", f'<span class="falante">{NOME}</span>')
    with pytest.raises(ErroSitio, match="TRAVA DA FASE 7"):
        verificar_pagina(pagina, cad, "teste")


def test_trava_reprova_nome_em_bloco_desconhecido(cad):
    pagina = bloco("desconhecido", f'<span class="falante">{NOME2}</span>')
    with pytest.raises(ErroSitio, match="TRAVA DA FASE 7"):
        verificar_pagina(pagina, cad, "teste")


def test_trava_reprova_nome_vazado_por_atributo(cad):
    """Nome fora do span também reprova.

    Este é o vazamento sutil: alguém põe o palpite num `title` "só para
    ajudar o leitor". Para o leitor é atribuição igual.
    """
    pagina = bloco("propagado",
                   f'<span class="sem-nome" title="provavelmente {NOME3}">'
                   'falante não identificado</span>')
    with pytest.raises(ErroSitio, match="TRAVA DA FASE 7"):
        verificar_pagina(pagina, cad, "teste")


def test_trava_reprova_nome_civil_tambem(cad):
    """O cadastro tem dois rótulos por pessoa, e os dois nomeiam."""
    pagina = bloco("propagado",
                   f'<a class="ancora">anunciado: {CIVIL3}</a>')
    with pytest.raises(ErroSitio, match="TRAVA DA FASE 7"):
        verificar_pagina(pagina, cad, "teste")


def test_trava_reprova_procedencia_fora_do_vocabulario(cad):
    pagina = bloco("provavel", '<span class="sem-nome">x</span>')
    with pytest.raises(ErroSitio, match="fora do vocabulário"):
        verificar_pagina(pagina, cad, "teste")


def test_trava_reprova_bloco_ritual_sem_nome(cad):
    """A trava corta dos dois lados: `ritual` tem de mostrar quem é."""
    pagina = bloco("ritual", '<span class="sem-nome">falante não identificado</span>')
    with pytest.raises(ErroSitio, match="exatamente um nome"):
        verificar_pagina(pagina, cad, "teste")


# ---------------------------------------------------------------------------
# E precisa ficar quieta onde é legítimo
# ---------------------------------------------------------------------------

def test_trava_aceita_nome_no_texto_falado(cad):
    """"Com a palavra o vereador <nome>" é o que se ouviu.

    Censurar a fala transcrita para agradar à trava seria apagar a evidência
    em vez de qualificá-la. O que a trava vigia é a área de atribuição.
    """
    pagina = bloco("propagado",
                   '<span class="sem-nome">falante não identificado</span>',
                   texto=f"Com a palavra o vereador {NOME}.")
    verificar_pagina(pagina, cad, "teste")


def test_trava_aceita_bloco_ritual_com_um_nome(cad):
    pagina = bloco("ritual", f'<span class="falante">{NOME}</span>')
    verificar_pagina(pagina, cad, "teste")


# ---------------------------------------------------------------------------
# A página real
# ---------------------------------------------------------------------------

def test_pagina_real_passa_na_trava(cad_s, sessoes):
    for s in sessoes:
        verificar_pagina(pagina_sessao(s, cad_s), cad_s, s.video_id)


def test_pagina_tem_aviso_de_atribuicao_nao_verificada(cad_s, sessoes):
    """O aviso é conteúdo de primeira classe, não nota de rodapé."""
    pag = pagina_sessao(sessoes[0], cad_s)
    assert "automática e não verificada" in pag
    assert 'class="aviso"' in pag
    # e ele vem antes da transcrição, não depois
    assert pag.index('class="aviso"') < pag.index('class="transcricao"')


def test_pagina_declara_quanto_do_texto_tem_nome(cad_s, sessoes):
    pag = pagina_sessao(sessoes[0], cad_s)
    assert "% do texto</strong>" in pag


def test_trecho_parcial_e_declarado(cad_s, sessoes):
    """Ausência no trecho não pode parecer ausência na sessão: omissão tem de ser dita."""
    s = sessoes[0]
    if s.cobre_sessao_inteira:
        pytest.skip("esta sessão está transcrita por inteiro")
    assert "Trecho parcial" in pagina_sessao(s, cad_s)


def test_deep_link_aponta_para_o_segundo(cad_s, sessoes):
    pag = pagina_sessao(sessoes[1], cad_s)       # o trecho transcrito começa em 300 s do vídeo
    assert "&amp;t=300s" in pag or "?t=300s" in pag


def test_link_video_respeita_query_existente():
    assert link_video("https://y.tube/watch?v=A", 61) == "https://y.tube/watch?v=A&t=61s"
    assert link_video("https://y.tube/A", 61) == "https://y.tube/A?t=61s"


def test_relogio():
    assert relogio(627) == "10:27"
    assert relogio(3661) == "1:01:01"


def test_nao_existe_pagina_por_vereador(tmp_path, sessoes):
    """A v1 não publica página por vereador, e a ausência é o desenho.

    Com atribuição publicável em 2 de 13, onze páginas nasceriam vazias. Uma
    página vazia com o nome de alguém no título afirma que a pessoa não falou:
    e o vereador pode ter falado centenas de palavras nesta sessão. Página que
    não existe não afirma nada.

    Este teste é a trava: se alguém reintroduzir a página sem diarização, ele
    quebra e obriga a decisão a ser tomada de novo, no claro.
    """
    raiz = tmp_path / "dist"
    construir(saida=raiz, apenas=[SLUG], **_FONTE)
    assert not (raiz / SLUG / "vereador").exists(), \
        "página por vereador voltou sem a Fase 4"
    for pag in raiz.rglob("*.html"):
        assert "vereador/" not in pag.read_text(encoding="utf-8"), \
            f"{pag.name} ainda linka para página de vereador"


def test_nome_de_bloco_ritual_nao_e_link(cad_s, sessoes):
    """O nome aparece, mas não leva a lugar nenhum, não há destino."""
    pag = pagina_sessao(sessoes[0], cad_s)
    assert '<span class="falante">' in pag
    assert 'class="quem"' not in pag


# ---------------------------------------------------------------------------
# Índice de busca: a mesma regra, por outro caminho
# ---------------------------------------------------------------------------

def test_indice_nao_carrega_nome_em_procedencia_fraca(cad_s, sessoes):
    """A busca é onde um nome vazaria sem ninguém olhar a página."""
    for linha in indice_busca([(SLUG, cad_s, sessoes)]):
        if linha["p"] not in PUBLICAVEIS:
            assert linha["n"] is None, f"nome vazou na busca: {linha}"


def test_indice_tem_link_para_o_video(cad_s, sessoes):
    linhas = indice_busca([(SLUG, cad_s, sessoes)])
    assert linhas
    assert all(l["v"].endswith("s") and "t=" in l["v"] for l in linhas)


# ---------------------------------------------------------------------------
# Carga
# ---------------------------------------------------------------------------

def test_data_vem_do_titulo():
    assert data_da_sessao({"titulo": "Reunião de teste em 02/03/2061"}) == "2061-03-02"


def test_data_cai_para_publicado_em():
    assert data_da_sessao({"titulo": "Sessão", "publicado_em": "20610529"}) == "2061-05-29"


def test_data_cai_para_a_url_de_gravacao_da_camara():
    url = ("https://imagem.camara.leg.br/internet/audio/exibeaudio.asp?"
           "codGravacao=900001&hrInicio=2061,3,02,10,00,00&hrFim=2061,3,02,10,04,00")
    assert data_da_sessao({"titulo": "Câmara dos Deputados — sessão 90001, trecho 3",
                           "url": url}) == "2061-03-02"


def test_sessao_sem_data_falha_alto():
    """Sem data não há escopo de mandato, e o escopo errado resolve na lista errada."""
    with pytest.raises(ErroSitio, match="data"):
        data_da_sessao({"video_id": "X", "titulo": "Sessão"})


# ---------------------------------------------------------------------------
# A régua de escolha: modelo > janela > viés
#
# Os três eixos vão testados separados de propósito. A régua antiga tinha dois
# eixos e um teste por eixo, e ninguém percebeu que o eixo que faltava, o
# modelo, decidia a sessão mais longa do acervo: o site afirmava um modelo e
# servia outro.
# ---------------------------------------------------------------------------

def test_escolher_transcricao_prefere_o_modelo_melhor():
    """Eixo 1, e é o que mudou: janela longa de modelo pior perde.

    Nomes de arquivo no formato do acervo.
    """
    cands = [Path("a_tiny_0-3600_semprompt.json"),
             Path("a_large-v3_1635-1500_hotwords.json")]
    caminho, vies = escolher_transcricao(cands, "a")
    assert caminho.name == "a_large-v3_1635-1500_hotwords.json"
    assert vies == "hotwords"


def test_escolher_transcricao_desempata_por_janela_maior():
    """Eixo 2: empatado o modelo, mais registro é melhor."""
    cands = [Path("a_large-v3_0-532_hotwords.json"),
             Path("a_large-v3_627-1466_semprompt.json")]
    caminho, _ = escolher_transcricao(cands, "a")
    assert caminho.name == "a_large-v3_627-1466_semprompt.json"


def test_escolher_transcricao_desempata_por_vies():
    """Eixo 3: empatados modelo e janela, o viés de maior prioridade."""
    cands = [Path("a_large-v3_627-1466_semprompt.json"),
             Path("a_large-v3_627-1466_hotwords.json")]
    _, vies = escolher_transcricao(cands, "a")
    assert vies == "hotwords"


def test_modelo_desconhecido_perde_ate_para_o_tiny():
    """Não é dizer que desconhecido é pior. É recusar ordenar por palpite.

    Preferir o arquivo cujo modelo ninguém sabe publicaria uma página dizendo
    "transcrita com `desconhecido`", que é uma afirmação sem conteúdo.
    """
    cands = [Path("a_0-3600_semprompt.json"),        # sem campo de modelo
             Path("a_tiny_0-600_semprompt.json")]
    caminho, _ = escolher_transcricao(cands, "a")
    assert caminho.name == "a_tiny_0-600_semprompt.json"


def test_o_id_com_underscore_nao_vira_nome_de_modelo():
    """`QwE_7rTy0Ui` contém `_`; quebrar o nome sem o prefixo devolve lixo.

    Sem o `video_id`, o arquivo sem campo de modelo daria `1WKUGsg` como
    modelo, e um modelo inventado ganharia o desempate do eixo 1.
    """
    cands = [Path("QwE_7rTy0Ui_0-3600_semprompt.json"),
             Path("QwE_7rTy0Ui_tiny_0-600_semprompt.json")]
    caminho, _ = escolher_transcricao(cands, "QwE_7rTy0Ui")
    assert caminho.name == "QwE_7rTy0Ui_tiny_0-600_semprompt.json"


def test_nenhum_arquivo_do_acervo_tem_modelo_desconhecido(acervo):
    """O custo de pôr `desconhecido` em último é zero no acervo de hoje.

    Zero medido, não zero por ausência de caso: o controle positivo é
    `test_modelo_desconhecido_quando_o_nome_nao_traz_o_campo`, que mostra
    `modelo_da_transcricao` devolvendo `desconhecido` para um nome sem o campo.
    """
    vistos = 0
    for slug in ("goiania", "itaperuna"):
        dir_t = RAIZ / "dados" / slug / "transcricoes"
        cad = Cadastro.carregar(RAIZ / "dados" / "cidades" / f"{slug}.yaml")
        for s in carregar_sessoes(cad, slug, raiz=RAIZ / "dados"):
            assert s.modelo != "desconhecido", \
                f"{slug}/{s.video_id}: a página publicaria 'desconhecido'"
            for p in sorted(dir_t.glob(f"{s.video_id}_*.json")):
                if not re.search(r"_\d+-\d+_[a-z]+\.json$", p.name):
                    continue  # arquivo sem janela: já perde por outro eixo
                vistos += 1
                assert modelo_da_transcricao(p, s.video_id) != "desconhecido", \
                    f"{p.name} não nomeia o modelo e ficaria em último"
    assert vistos, "sem acervo o zero não foi medido"


# ---------------------------------------------------------------------------
# Build inteiro
# ---------------------------------------------------------------------------

def test_build_completo_gera_e_reprova_nada(tmp_path, sessoes):
    r = construir(saida=tmp_path / "dist", apenas=[SLUG], **_FONTE)
    assert r["sessoes"] >= 1
    assert (tmp_path / "dist" / "index.html").exists()
    assert (tmp_path / "dist" / "busca.html").exists()
    assert (tmp_path / "dist" / "indice.json").exists()
    assert (tmp_path / "dist" / SLUG / "sessao").is_dir()


def test_build_registra_procedencia_no_json(tmp_path, sessoes):
    """Invariante 5: procedência está no JSON, não só na interface."""
    construir(saida=tmp_path / "dist", apenas=[SLUG], **_FONTE)
    dados = json.loads((tmp_path / "dist" / "dados.json").read_text(encoding="utf-8"))
    segs = dados[SLUG]["SINTETICA01"]["segmentos"]
    assert segs
    for s in segs:
        assert s["procedencia"] in ("ritual", "voz", "propagado", "desconhecido")
        if s["procedencia"] not in PUBLICAVEIS:
            assert s["falante"] is None


def test_build_nao_nasce_vazio(tmp_path):
    """O build recusa montar site sem transcrição nenhuma."""
    vazio = tmp_path / "dados"
    (vazio / "itaperuna").mkdir(parents=True)
    with pytest.raises(ErroSitio, match="nenhuma cidade"):
        construir(saida=tmp_path / "dist", apenas=["itaperuna"], raiz_dados=vazio)


# ---------------------------------------------------------------------------
# Links internos: o site nasce local, e local é onde caminho relativo quebra
# ---------------------------------------------------------------------------

def test_todo_link_interno_resolve(tmp_path, sessoes):
    """156 links quebrados passaram por todos os outros testes deste arquivo.

    A causa: a página de vereador mora em `<cidade>/vereador/<id>.html`, dois
    níveis abaixo da raiz, e era renderizada como se estivesse um. Nenhum
    teste de conteúdo pega isso, só a travessia dos arquivos gerados. O site
    é servido de `file://`, onde não há redirecionamento que perdoe.
    """
    import html as _html
    import urllib.parse

    raiz = tmp_path / "dist"
    construir(saida=raiz, apenas=[SLUG], **_FONTE)
    quebrados: list[str] = []
    for pag in sorted(raiz.rglob("*.html")):
        for href in re.findall(r'href="([^"]+)"', pag.read_text(encoding="utf-8")):
            if href.startswith(("http", "#", "mailto")):
                continue
            # `#âncora` e `?q=termo` não fazem parte do caminho no disco. O
            # link de termo da página de números carrega os dois.
            caminho = _html.unescape(href).split("#")[0].split("?")[0]
            if not caminho:
                continue
            alvo = (pag.parent / urllib.parse.unquote(caminho)).resolve()
            if not alvo.exists():
                quebrados.append(f"{pag.relative_to(raiz)} -> {href}")
    assert not quebrados, f"links internos quebrados: {quebrados[:10]}"


def test_html_das_paginas_e_bem_formado(tmp_path, sessoes):
    from html.parser import HTMLParser

    vazios = {"meta", "link", "br", "hr", "img", "input", "source"}

    class Checa(HTMLParser):
        def __init__(self) -> None:
            super().__init__(convert_charrefs=True)
            self.pilha: list[str] = []
            self.erros: list[str] = []

        def handle_starttag(self, tag, attrs):
            if tag not in vazios:
                self.pilha.append(tag)

        def handle_endtag(self, tag):
            if tag in vazios:
                return
            if not self.pilha or self.pilha[-1] != tag:
                self.erros.append(f"</{tag}> fora de ordem")
            else:
                self.pilha.pop()

    raiz = tmp_path / "dist"
    construir(saida=raiz, apenas=[SLUG], **_FONTE)
    for pag in sorted(raiz.rglob("*.html")):
        c = Checa()
        c.feed(pag.read_text(encoding="utf-8"))
        assert not c.erros and not c.pilha, f"{pag.name}: {c.erros or c.pilha}"


def test_trava_reprova_nome_em_atributo_da_linha_de_transcricao(cad):
    """Controle positivo que faltava, e que deixou passar um buraco real.

    `test_trava_reprova_nome_vazado_por_atributo` cobria o `title` no
    `div.cab`. A partir dele o `docs/portal.md` passou a afirmar que a
    varredura incluía atributos, mas `_TEXTO_FALADO` apagava o `<p
    class="texto">` inteiro, atributos junto, e o mesmo truque um elemento
    abaixo passava.

    Um controle positivo prova o caso que ele roda, nunca a família dele.
    """
    pagina = ('<article class="fala" data-procedencia="propagado">'
              '<div class="cab"><span class="sem-nome">falante não identificado'
              '</span></div>'
              f'<p class="texto" title="provavelmente {NOME}">'
              'bom dia a todos</p></article>')
    with pytest.raises(ErroSitio, match="TRAVA DA FASE 7"):
        verificar_pagina(pagina, cad, "teste")


def test_trava_reprova_nome_em_aria_label_da_linha(cad):
    pagina = ('<article class="fala" data-procedencia="desconhecido">'
              '<div class="cab"><span class="sem-nome">x</span></div>'
              f'<p class="texto" aria-label="{NOME3}">bom dia</p></article>')
    with pytest.raises(ErroSitio, match="TRAVA DA FASE 7"):
        verificar_pagina(pagina, cad, "teste")


def test_trava_continua_aceitando_nome_na_fala_com_id_na_linha(cad):
    """O conserto não pode ter fechado o caminho legítimo.

    A linha real tem `id="t627"` e o texto falado pode conter o nome: é o que
    se ouviu. Se este teste quebrar junto com os dois acima, a trava virou
    censura da evidência em vez de qualificação dela.
    """
    pagina = ('<article class="fala" data-procedencia="propagado">'
              '<div class="cab"><span class="sem-nome">x</span></div>'
              '<p class="texto" id="t627">Com a palavra o vereador '
              f'{NOME}.</p></article>')
    verificar_pagina(pagina, cad, "teste")


# ---------------------------------------------------------------------------
# `noindex`: varredura da saída, não conferência à mão
# ---------------------------------------------------------------------------

def test_toda_pagina_gerada_pede_para_nao_ser_indexada(tmp_path, sessoes):
    """Vale para as páginas de hoje e para as que alguém acrescentar depois.

    O teste varre a saída em vez de listar páginas conhecidas, que é a única
    forma de ele continuar valendo sem manutenção. Uma lista paralela protege
    o que existia no dia em que foi escrita.
    """
    raiz = tmp_path / "dist"
    construir(saida=raiz, apenas=[SLUG], **_FONTE)
    paginas = sorted(raiz.rglob("*.html"))
    assert len(paginas) >= 7, "poucas páginas — a varredura não provaria nada"
    for pag in paginas:
        texto = pag.read_text(encoding="utf-8")
        assert 'name="robots"' in texto and "noindex" in texto, \
            f"{pag.relative_to(raiz)} pode ser indexada"
        assert "nofollow" in texto and "noarchive" in texto


def test_robots_txt_bloqueia_tudo(tmp_path, sessoes):
    raiz = tmp_path / "dist"
    construir(saida=raiz, apenas=[SLUG], **_FONTE)
    txt = (raiz / "robots.txt").read_text(encoding="utf-8")
    assert "User-agent: *" in txt and "Disallow: /" in txt


def test_controle_positivo_a_varredura_de_noindex_reprova(tmp_path, sessoes):
    """Um verificador que só foi visto dizendo `ok` não foi verificado."""
    raiz = tmp_path / "dist"
    construir(saida=raiz, apenas=[SLUG], **_FONTE)
    assert verificar_noindex(raiz) >= 7
    alvo = raiz / SLUG / "numeros.html"
    alvo.write_text(alvo.read_text(encoding="utf-8").replace("noindex", "index"),
                    encoding="utf-8")
    with pytest.raises(ErroSitio, match="noindex"):
        verificar_noindex(raiz)


def test_controle_positivo_varredura_reprova_robots_ausente(tmp_path, sessoes):
    raiz = tmp_path / "dist"
    construir(saida=raiz, apenas=[SLUG], **_FONTE)
    (raiz / "robots.txt").unlink()
    with pytest.raises(ErroSitio, match="robots"):
        verificar_noindex(raiz)


def test_controle_positivo_varredura_reprova_saida_vazia(tmp_path):
    """Zero páginas conferidas passaria como sucesso. É o detector inerte."""
    vazio = tmp_path / "nada"
    vazio.mkdir()
    (vazio / "robots.txt").write_text("User-agent: *\nDisallow: /\n")
    with pytest.raises(ErroSitio, match="nenhuma página"):
        verificar_noindex(vazio)


# ---------------------------------------------------------------------------
# A trava das páginas de estatística: nenhuma pessoa, em lugar nenhum
# ---------------------------------------------------------------------------

def test_controle_positivo_trava_de_estatistica_reprova_nome(cad):
    pagina = f"<p>o termo mais falado foi {NOME}</p>"
    with pytest.raises(ErroSitio, match="TRAVA DE ESTAT"):
        verificar_sem_pessoa(pagina, [cad], "teste")


def test_controle_positivo_trava_de_estatistica_pega_nome_de_outra_cidade(cad):
    """A página de período mistura cidades; a trava tem de olhar todas.

    Uma trava que só consultasse o cadastro da cidade da página deixaria passar
    um nome de Goiânia numa tabela de Itaperuna.
    """
    goiania = Cadastro.carregar(RAIZ / "tests" / "cadastros" / "vila-exemplo.yaml")
    nome = goiania.vereadores[0].nome_parlamentar
    with pytest.raises(ErroSitio, match="TRAVA DE ESTAT"):
        verificar_sem_pessoa(f"<p>{nome}</p>", [cad, goiania], "teste")


def test_trava_de_estatistica_aceita_pagina_sem_nome(cad):
    verificar_sem_pessoa("<p>asfalto, limpeza, licitação</p>", [cad], "teste")


def test_paginas_de_numeros_nao_citam_ninguem(acervo, tmp_path):
    """O build inteiro, contra o cadastro das duas cidades."""
    raiz = tmp_path / "dist"
    r = construir(saida=raiz)
    cads = [Cadastro.carregar(RAIZ / "dados" / "cidades" / f"{s}.yaml") for s in r["cidades"]]
    alvos = [raiz / "numeros.html"]
    alvos += [raiz / s / "numeros.html" for s in r["cidades"]]
    for alvo in alvos:
        assert alvo.exists()
        verificar_sem_pessoa(alvo.read_text(encoding="utf-8"), cads, alvo.name)


# ---------------------------------------------------------------------------
# O número tem de levar de volta aos trechos que o sustentam
# ---------------------------------------------------------------------------

def test_cada_termo_leva_a_busca_que_reproduz_a_contagem(cad_s, sessoes):
    """Clicar em "7 trechos" tem de devolver 7 trechos, não 9.

    Por isso o link carrega `exato=1`: sem ele a busca casa subcadeia e
    devolve mais, e a página passaria a ser desmentida pelo próprio site.
    """
    pag = pagina_numeros_cidade(cad_s, SLUG, sessoes)
    textos = [t for s in sessoes for t in textos_de(s)]
    voc, _ = vocabulario(cad_s, textos)
    assert voc.termos
    for t in voc.termos:
        assert f"q={t.chave}&amp;exato=1" in pag, f"termo {t.chave} sem link"
        assert t.trechos == contar_trechos(textos, t.chave)


def test_a_busca_sabe_ler_termo_e_modo_exato_da_url():
    """O link só reproduz a contagem se o outro lado souber o que fazer."""
    from legis.sitio import BUSCA_JS
    assert "URLSearchParams" in BUSCA_JS
    assert "exato" in BUSCA_JS
    assert "o.w.has(termo)" in BUSCA_JS


def test_pagina_de_numeros_declara_que_conta_o_transcrito(tmp_path, sessoes):
    raiz = tmp_path / "dist"
    construir(saida=raiz, apenas=[SLUG], **_FONTE)
    for alvo in (raiz / "numeros.html", raiz / SLUG / "numeros.html"):
        texto = alvo.read_text(encoding="utf-8")
        assert "contam o que foi transcrito, não o que foi dito" in texto
        assert "cobertura" in texto


def test_pagina_de_numeros_diz_sem_evidencia_para_tendencia(tmp_path, sessoes):
    raiz = tmp_path / "dist"
    construir(saida=raiz, apenas=[SLUG], **_FONTE)
    texto = (raiz / "numeros.html").read_text(encoding="utf-8")
    assert "Sem evidência" in texto
    assert "O que falta" in texto


def test_pagina_de_numeros_diz_quanto_o_filtro_de_nome_descartou(tmp_path, sessoes):
    """O descarte é parte do resultado. Sem ele a lista parece completa."""
    raiz = tmp_path / "dist"
    construir(saida=raiz, apenas=[SLUG], **_FONTE)
    texto = (raiz / SLUG / "numeros.html").read_text(encoding="utf-8")
    assert "Ninguém é citado, e isso custa termos" in texto
    assert "três caminhos conhecidos continuam abertos" in texto
    assert "Nenhum dos três está medido" in texto


# ---------------------------------------------------------------------------
# O modelo que a página afirma tem de ser o modelo que ela serviu
# ---------------------------------------------------------------------------

def test_modelo_vem_do_nome_do_arquivo():
    assert modelo_da_transcricao(
        Path("QwE_7rTy0Ui_large-v3_3300-600_comprompt.json"),
        "QwE_7rTy0Ui") == "large-v3"
    assert modelo_da_transcricao(
        Path("sDG9Po0Jjxw_tiny_semprompt.json"), "sDG9Po0Jjxw") == "tiny"


def test_modelo_desconhecido_quando_o_nome_nao_traz_o_campo():
    """Devolver "0-532" como nome de modelo é pior que não saber."""
    assert modelo_da_transcricao(Path("a_0-532_hotwords.json"), "a") == "desconhecido"


def test_pagina_nao_afirma_um_modelo_que_nao_usou(cad_s, sessoes):
    """O template dizia `large-v3` fixo, e servia `tiny` em uma sessão real."""
    for s in sessoes:
        pag = pagina_sessao(s, cad_s)
        if s.sha256_original:
            assert f"faster-whisper {s.modelo}" in pag


def test_controle_positivo_aviso_de_modelo_menor_dispara(cad_s, sessoes):
    """O aviso de modelo menor não dispara mais no acervo, e por isso é testado à mão.

    Desde que a régua passou a preferir o modelo melhor, toda sessão do acervo
    sai em `large-v3` e nenhuma recebe o aviso. Isso é um zero, e um zero sem
    controle positivo não se distingue de detector inerte: se alguém quebrasse
    o aviso hoje, nada acusaria.

    Aqui a sessão é forçada para `tiny` e o aviso tem de aparecer.
    """
    import dataclasses
    s = dataclasses.replace(sessoes[0], modelo="tiny")
    pag = pagina_sessao(s, cad_s)
    assert "Modelo menor" in pag
    assert "faster-whisper tiny" in pag

    # Controle negativo: com o modelo de referência, o aviso não sai.
    limpo = pagina_sessao(dataclasses.replace(sessoes[0],
                                              modelo=MODELO_PUBLICAVEL), cad_s)
    assert "Modelo menor" not in limpo


def test_controle_positivo_modelo_menor_nao_ganha_lista_de_termos(cad_s, sessoes):
    """Contar termo sobre `tiny` devolvia pedaço de palavra como assunto.

    Numa sessão, o `tiny` dava um nome próprio mal transcrito como segundo
    termo mais frequente, e aquilo não é palavra. A régua nova
    deixou de servir aquele arquivo, então esta exclusão também parou de
    disparar sobre dado real, e continua sendo a regra. Forçada aqui.
    """
    import dataclasses
    assert vocabularios_de(cad_s, sessoes), "sem sessão de referência não há caso"
    menores = [dataclasses.replace(s, modelo="tiny") for s in sessoes]
    assert vocabularios_de(cad_s, menores) == {}


# ---------------------------------------------------------------------------
# Páginas institucionais
# ---------------------------------------------------------------------------

def test_metodologia_esta_na_navegacao_de_toda_pagina(tmp_path, sessoes):
    """Aviso de metodologia não é rodapé: está no topo, em toda página."""
    raiz = tmp_path / "dist"
    construir(saida=raiz, apenas=[SLUG], **_FONTE)
    for pag in sorted(raiz.rglob("*.html")):
        texto = pag.read_text(encoding="utf-8")
        assert "metodologia.html" in texto, f"{pag.name} sem link de metodologia"
        assert "correcoes.html" in texto and "contato.html" in texto


def test_contato_nao_inventa_endereco():
    """Prometer um canal que não atende é pior que não prometer canal."""
    pag = pagina_contato()
    assert [v for v in CONTATO.values() if v] == [], \
        "CONTATO foi preenchido — este teste precisa ser revisto junto"
    assert "mailto:" not in pag
    assert "@" not in pag
    assert "Falta preencher" in pag


def test_correcoes_vazia_diz_que_o_registro_existe():
    """Lista vazia aqui afirma 'nada foi corrigido', e isso é verdade sabida.

    Diferente da página por vereador, cuja ausência de falas afirmaria algo que
    o sistema não sabe.
    """
    pag = pagina_correcoes([])
    assert "Nenhuma correção registrada" in pag
    assert "Lei 13.188/2015" in pag
    assert "60</strong> dias" in pag or "60 dias" in pag


def test_controle_positivo_correcoes_renderiza_uma_entrada():
    """Sem isto, a página vazia poderia ser uma página que não sabe encher."""
    pag = pagina_correcoes([{
        "data": "2026-09-30", "pagina": "itaperuna/sessao/X.html",
        "o_que_mudou": "trecho de 12:03 reprocessado",
        "motivo": "omissão apontada por leitor"}])
    assert "2026-09-30" in pag and "reprocessado" in pag
    assert "Nenhuma correção registrada" not in pag


def test_correcoes_carrega_do_arquivo(tmp_path):
    alvo = tmp_path / "correcoes.json"
    alvo.write_text(json.dumps([
        {"data": "2026-01-02", "pagina": "p", "o_que_mudou": "x", "motivo": "y"},
        {"data": "2026-03-04", "pagina": "p", "o_que_mudou": "x", "motivo": "y"},
    ]), encoding="utf-8")
    cs = carregar_correcoes(alvo)
    assert [c["data"] for c in cs] == ["2026-03-04", "2026-01-02"]


def test_correcoes_malformada_falha_alto(tmp_path):
    """Histórico que engole entrada quebrada não serve para o que existe."""
    alvo = tmp_path / "correcoes.json"
    alvo.write_text(json.dumps([{"data": "2026-01-02"}]), encoding="utf-8")
    with pytest.raises(ErroSitio, match="corre"):
        carregar_correcoes(alvo)


def test_correcoes_ausente_e_estado_valido(tmp_path):
    assert carregar_correcoes(tmp_path / "nao-existe.json") == []


def test_politica_de_correcao_prioriza_erro_de_atribuicao():
    pag = pagina_correcoes([])
    assert "Erro de atribuição" in pag
    assert "assim que o pedido for lido" in pag


def test_links_resolvem_no_build_com_todas_as_cidades(acervo, tmp_path):
    """O build de uma cidade só não exercita todo caminho relativo.

    O aviso de modelo menor, com seus dois links para a raiz, só é renderizado
    em Goiânia, e um `../` a mais ou a menos ali não apareceria no build de
    Itaperuna, que é o que os outros testes constroem.
    """
    import html as _html
    import urllib.parse

    raiz = tmp_path / "dist"
    construir(saida=raiz)
    quebrados: list[str] = []
    for pag in sorted(raiz.rglob("*.html")):
        for href in re.findall(r'href="([^"]+)"', pag.read_text(encoding="utf-8")):
            if href.startswith(("http", "#", "mailto")):
                continue
            caminho = _html.unescape(href).split("#")[0].split("?")[0]
            if not caminho:
                continue
            if not (pag.parent / urllib.parse.unquote(caminho)).resolve().exists():
                quebrados.append(f"{pag.relative_to(raiz)} -> {href}")
    assert not quebrados, f"links internos quebrados: {quebrados[:10]}"


# ---------------------------------------------------------------------------
# Pronto para hospedagem estática, e nada além disso
# ---------------------------------------------------------------------------

def test_o_site_nao_busca_nada_de_fora(tmp_path, sessoes):
    """Nenhum recurso externo: nem fonte, nem script, nem folha de estilo.

    Um site de registro público que carrega arquivo de terceiro entrega o IP de
    cada leitor a esse terceiro, e passa a depender de um serviço que pode
    sumir. Todo `src`/`href` de recurso é relativo; os únicos endereços
    absolutos são os links para o vídeo, que o leitor clica de propósito.
    """
    raiz = tmp_path / "dist"
    construir(saida=raiz, apenas=[SLUG], **_FONTE)
    externos: list[str] = []
    for pag in sorted(raiz.rglob("*.html")):
        texto = pag.read_text(encoding="utf-8")
        for m in re.finditer(r'<(script|link|img|iframe)\b[^>]*>', texto):
            if re.search(r'(src|href)="https?://', m.group(0)):
                externos.append(f"{pag.relative_to(raiz)}: {m.group(0)[:80]}")
    assert not externos, f"recurso externo no site: {externos}"


# --- os eixos que o teste acima não olha, e que a hospedagem obriga a olhar ---
#
# Ele varre quatro tags em arquivo `.html` de um build de uma cidade. Fica de
# fora: o `.css` (`@import`, `url(...)`), o `.js` (`fetch`, `WebSocket`), o
# `.json`, as demais tags (`form`, `use`, `object`, `source`, `video`), o
# atributo `srcset`, e a segunda cidade. Controle verde num eixo não cobre os
# outros, e por isso cada eixo tem o seu teste antes de o defeito aparecer.
#
# Isto importa quando o site é hospedado: enquanto ele roda em `file://` na
# máquina de quem o fez, um recurso externo é um inconveniente; servido a um
# leitor, ele entrega o IP desse leitor a um terceiro.

HOSTS_QUE_O_LEITOR_CLICA = {"www.youtube.com"}

# Domínios oficiais que a saída pode citar, e só como link que o leitor clica
# (`href` de `<a>`) ou como dado (`.json`). Lista fixa e explícita de propósito:
# derivá-la das sessões esvaziaria o teste, porque qualquer host que entrasse no
# acervo passaria sozinho.
#
# Hoje vazia: o gerador só publica sessões com vídeo no YouTube (Goiânia e
# Itaperuna), e o único host absoluto da saída é o de `HOSTS_QUE_O_LEITOR_CLICA`.
# Uma Casa cuja gravação fique no site oficial (Senado, Câmara dos Deputados,
# uma câmara municipal) entra aqui pelo domínio, de propósito e com o teste
# vermelho até lá.
DOMINIOS_OFICIAIS_SO_LINK: set[str] = set()

# Desenho da varredura: lista de formas permitidas, não lista do que proibir.
# Cada tentativa de ler HTML "como o navegador lê", com expressão regular ou
# com o parser do Python, foi burlada por um caso novo; é uma corrida que não
# se ganha (comentário, CDATA, svg, escape de JS e de CSS, atributo sem
# aspas...). Então:
#   1. só valem URLs na forma exata que o gerador produz: `https://` + host da
#      lista + caminho com caracteres seguros, numa tag `<a>` inteira igual a
#      uma das três que o gerador escreve, começando onde um tokenizador
#      conservador reconhece início de tag (não dentro de outra tag, nem em
#      script, style, svg, comentário), ou como string `"..."` num `.json`.
#      Fragmento, porta, aspas simples ou outra ordem de atributos não passam
#      (falham à vista). Cada ocorrência assim é
#      apagada do texto bruto;
#   2. no que sobra, de qualquer arquivo e sem parser, nada pode parecer URL:
#      esquema com barra, `//` ou `\\` seguidos de nome (depois de tirar tab e
#      quebra de linha, como o navegador), entidade numérica ou nomeada fora de
#      uma lista curta, `<base`, `javascript:`/`data:` em posição de valor,
#      pré-busca (preload, prefetch, preconnect, prerender, speculationrules), e
#      escape `\x`/`\u` em JS, CSS ou HTML. Domínio oficial escrito sem esquema
#      em texto corrido não busca nada e não é acusado.
# Falso positivo é aceitável (o teste falha à vista e se ajusta de propósito);
# falso negativo não. Limite declarado: URL montada em tempo de execução não é
# vista, seja por concatenação de pedaços sem cara de URL ("htt" + "ps:"), por
# decodificação (atob) ou lendo em JS o href de um link permitido; hoje o único
# `fetch` do site é literal e relativo, e o teste principal fixa isso. A defesa
# de fundo contra o que escapar daqui é a CSP do `_headers`, que o teste
# principal fixa: nada carrega ou executa de fora, nem script inline.
# Montado alternativa por alternativa: com a lista de domínios vazia, um grupo
# `(?:)` casaria com o vazio e aceitaria qualquer host terminado em ponto.
_HOST_PERMITIDO = "(?:" + "|".join(
    [re.escape(h) for h in sorted(HOSTS_QUE_O_LEITOR_CLICA)]
    + [r"(?:[a-z0-9-]+\.)*" + re.escape(d) for d in sorted(DOMINIOS_OFICIAIS_SO_LINK)]) + ")"
_URL_CANONICA = r"https://" + _HOST_PERMITIDO + r"(?:/[A-Za-z0-9._~%/?=&;,+-]*)?"
# a TAG inteira, exatamente como o gerador escreve (3 formas na saída real)
_PERMITIDA_HTML = re.compile(r'<a (?:class="(?:t|ancora)" )?href="(' + _URL_CANONICA
                             + r')" rel="nofollow noopener" target="_blank">')
_OPACAS = ("script", "style", "svg", "math", "title", "textarea", "template", "noscript",
           "iframe", "noembed", "noframes", "xmp", "plaintext", "object")


_NOME_DE_TAG = re.compile(r"</?([a-zA-Z][a-zA-Z0-9-]*)")
_FECHA_COM_LETRA = re.compile(r"</[a-zA-Z]")
# casa no FIM do trecho da tag (endpos), a partir do início dela: sem janela, o "^" é o começo da tag
_NOME_IGUAL = re.compile(r"(?:^|\s)[a-zA-Z_:][-a-zA-Z0-9_:.]*\s*=\s*\Z")


def _inicios_de_tag_a(texto: str) -> set[int]:
    """Posições em que começa, com certeza, uma tag `<a` em contexto de texto.

    Tokenizador conservador: aspa só abre valor logo depois de `=`; aspa em
    outra posição, comentário, declaração (fora `<!doctype html>`) ou `<?`
    tornam incerto todo o resto do arquivo (nenhum início é aceito depois).
    Elementos de texto cru ou estrangeiros (`<script>`, `<svg>`, `<title>`...)
    são opacos até o fechamento. Onde este modelo e o navegador puderem
    divergir, o resultado é não reconhecer a tag, e a URL é acusada.
    """
    aceitos: set[int] = set()
    i, n = 0, len(texto)
    while i < n:
        j = texto.find("<", i)
        if j < 0:
            break
        resto = texto[j:j + 16].lower()
        if resto.startswith("<!doctype html>"):
            i = j + len("<!doctype html>")
            continue
        if resto.startswith(("<!", "<?")):
            break                                   # comentário/declaração: incerto daqui em diante
        if texto[j + 1:j + 2] == "/" and not _FECHA_COM_LETRA.match(texto, j):
            break                                   # "</" sem letra: comentário falso no navegador
        m = _NOME_DE_TAG.match(texto, j)
        if not m:
            i = j + 1                               # "<" solto no texto
            continue
        nome = m.group(1).lower()
        k, aspa, ok = m.end(), None, True
        while k < n:                                # varre a tag até o ">" fora de valor
            c = texto[k]
            if aspa:
                if c == aspa:
                    aspa = None
            elif c in "\"'":
                # aspa só abre valor logo depois de `nome=`; depois de valor sem aspas é texto
                if not _NOME_IGUAL.search(texto, j, k):
                    ok = False
                    break
                aspa = c
            elif c == ">":
                break
            k += 1
        if not ok or k >= n:
            break
        if texto[j + 1] != "/" and nome == "a":
            aceitos.add(j)
        i = k + 1
        if texto[j + 1] != "/" and nome in _OPACAS:
            fim = re.compile(r"</" + nome + r"\s*>", re.IGNORECASE).search(texto, i)
            if not fim or "<!--" in texto[i:fim.start()] or "<![CDATA[" in texto[i:fim.start()] \
                    or nome == "plaintext":
                break                                   # escape de script, CDATA, plaintext: incerto
            i = fim.end()
    return aceitos
_PERMITIDA_JSON = re.compile(r'(?<=")' + _URL_CANONICA + r'(?=")')

_SINAIS_DE_URL = [
    ("esquema com barra", re.compile(r"(?i)[a-z][a-z0-9+.-]*:[/\\]")),
    # "http:exemplo.com" sem barras também é URL absoluta numa página servida por https
    ("esquema de rede", re.compile(r"(?i)(?<![a-z0-9+.-])(?:https?|wss?|ftp|file)\s*:")),
    ("// ou \\\\ seguido de nome", re.compile(r"[/\\]{2,}[^\s/\\]")),
    ("entidade numérica", re.compile(r"&#")),
    ("entidade nomeada fora da lista", re.compile(
        r"&(?!(?:amp|quot|lt|gt|ldquo|rdquo|lsquo|rsquo|nbsp|mdash|ndash|hellip|apos);)[A-Za-z][A-Za-z0-9]*;")),
    ("<base>", re.compile(r"(?i)<base\b")),
    ("URL partida por quebra de linha", re.compile(
        r"(?i)[/\\][\r\n\u2028\u2029]+[/\\][^\s/\\]|(?:https?|wss?|ftp):[\r\n\u2028\u2029]+[/\\]")),
    ("esquema executável", re.compile(r"(?i)[=\"'(`;,]\s*(?:javascript|vbscript|data|mailto)\s*:")),
    ("pré-busca", re.compile(r"(?i)speculationrules|preconnect|prefetch|preload|prerender")),
]
# JS não se varre por lista de sinais (ele navega de infinitas formas: click(),
# dispatchEvent, history, service worker...). Então o JS também vai por lista
# de formas permitidas: o único JS da saída é o `busca.js`, com o conteúdo
# fixado por sha256 (é a constante BUSCA_JS de legis/sitio.py), e a única tag de
# script é a que o carrega. Mudou o busca.js: o teste falha, alguém revê à mão
# se ele passou a buscar, executar ou navegar para fora, e só então atualiza o
# sha. Os sinais abaixo continuam valendo para JS como segunda camada.
SHA256_BUSCA_JS = "4de6147343e2ae70745cc811aa883e63b3f597d35aa62a64167e0a8eefcdbae0"
_TAG_SCRIPT_PERMITIDA = '<script defer src="busca.js"></script>'
# navegação por JS não passa pela CSP: só a leitura de `location.search` é permitida
_NAVEGACAO = re.compile(r"(?i)\blocation\b(?!\.search\b)|\bopen\s*\(|\bnavigate\s*\(|document\s*\.\s*domain")
_SUFIXOS_PERMITIDOS = {".html", ".css", ".js", ".json", ".txt"}
# o clipe de áudio (legis/clipes.py, legis/sitio.py `bloco_evidencia`): o único binário da
# saída. Só em `<cidade>/clipe/`, com o nome que o gerador dá, arquivo MP4 de verdade e
# sem esquema de URL nos bytes; a tag `<audio>` só na forma exata do gerador, apontando
# para um clipe que existe na saída. `preload="none"` é o oposto de pré-busca.
_NOME_CLIPE = r"[A-Za-z0-9_-]+-[0-9]+-[0-9]+\.m4a"
_NOME_CLIPE_INTEIRO = re.compile(_NOME_CLIPE + r"\Z")
_TAG_AUDIO_PERMITIDA = re.compile(
    r'<audio class="clipe" controls preload="none" src="\.\./clipe/(' + _NOME_CLIPE + r')"></audio>')
# em áudio comprimido, 3 bytes como "ws:" aparecem por acaso (aconteceu em 2 de 3 clipes
# reais); por isso o esquema curto só conta seguido de "//", e os outros pela palavra inteira
# `data:` e `blob:` só com o que os segue numa URL (tipo MIME, origem): 5 bytes soltos já
# dariam um falso positivo a cada ~10 mil clipes, e determinístico (medido em 200 clipes reais)
_ESQUEMA_EM_BINARIO = re.compile(
    rb"(?i)(?:https?|s?ftp|wss?|file)://|(?:javascript|vbscript):|data:[a-z]+/|blob:(?:https?|null)")
# fora da forma exata, nenhuma destas tags de mídia ou de conteúdo embutido (as que só
# apontam para a mesma origem, como <img>, ficam com a CSP): a forma do gerador é
# imposta por isto, não pelo acaso de ela ter `preload`
_TAG_DE_MIDIA = re.compile(r"(?i)<\s*(?:audio|video|source|track|embed|object|iframe|frame|portal)\b")


_CAIXAS_DO_TOPO = {b"ftyp", b"moov", b"free", b"mdat"}
# a árvore do `moov`, por pai: o que o ffmpeg escreve num clipe AAC (medido nos clipes
# reais e em centenas de cortes). Caixa fora desta lista é acusada, então `cmov` (moov
# comprimido, que o AVFoundation lê e a busca por bytes não vê), `rmra`, `rdrf`, `alis`
# e tipo desconhecido não precisam de regra própria. Folhas não são abertas.
_FILHAS_PERMITIDAS = {
    b"moov": {b"mvhd", b"trak", b"udta"},
    b"trak": {b"tkhd", b"edts", b"mdia"},
    b"edts": {b"elst"},
    b"mdia": {b"mdhd", b"hdlr", b"minf"},
    b"minf": {b"smhd", b"dinf", b"stbl"},
    b"dinf": {b"dref"},
    b"stbl": {b"stsd", b"stts", b"stsc", b"stsz", b"stco", b"co64", b"sgpd", b"sbgp"},
    b"udta": {b"meta"},
}
_DREF_AUTOCONTIDA = b"\x00\x00\x00\x0curl \x00\x00\x00\x01"


def _caixas(bruto: bytes):
    """(tipo, corpo) de cada caixa em sequência; ValueError se o tamanho não fecha."""
    import struct
    i = 0
    while i < len(bruto):
        if len(bruto) - i < 8:
            raise ValueError("sobra no fim do arquivo MP4")
        n, tipo = struct.unpack(">I4s", bruto[i:i + 8])
        cab = 8
        if n == 1 and len(bruto) - i >= 16:
            n, cab = struct.unpack(">Q", bruto[i + 8:i + 16])[0], 16
        if n < cab or i + n > len(bruto):
            raise ValueError(f"caixa {tipo!r} com tamanho inválido")
        yield tipo, bruto[i + cab:i + n]
        i += n


def _arvore_do_moov_fora(pai: bytes, corpo: bytes, contagem: dict) -> str | None:
    for tipo, filho in _caixas(corpo):
        if tipo not in _FILHAS_PERMITIDAS.get(pai, ()):
            return f"caixa {tipo!r} fora da lista dentro de {pai!r}"
        contagem[tipo] = contagem.get(tipo, 0) + 1
        if tipo == b"dref":
            # lista branca: cada entrada é `url ` de 12 bytes com a bandeira de autocontido
            quantas = int.from_bytes(filho[4:8], "big")
            # o tamanho antes da multiplicação: `quantas` vem do arquivo (0xFFFFFFFF alocaria 51 GB)
            if len(filho) < 8 or quantas < 1 or len(filho) != 8 + 12 * quantas \
                    or filho[8:] != _DREF_AUTOCONTIDA * quantas:
                return "dref com entrada que não é url autocontida"
        elif tipo == b"trak":
            da_trilha: dict = {}
            fora = _arvore_do_moov_fora(tipo, filho, da_trilha)
            if fora:
                return fora
            if da_trilha.get(b"dref", 0) != 1:
                return "trilha sem exatamente uma dref"
        elif tipo in _FILHAS_PERMITIDAS:
            fora = _arvore_do_moov_fora(tipo, filho, contagem)
            if fora:
                return fora
    return None


def _estrutura_mp4_fora(bruto: bytes) -> str | None:
    """O arquivo MP4 inteiro, caixa por caixa, contra listas brancas.

    Procurar bytes não prova que o arquivo é áudio (8 bytes com `ftyp` e depois
    HTML passariam), e o MP4 pode apontar para fora de si: filme de referência,
    `dref` sem a bandeira de autocontido, ou isso tudo escondido num `moov`
    comprimido. No topo só ftyp (primeiro), um moov, free e mdat, sem sobra; a
    árvore do moov só com as caixas de `_FILHAS_PERMITIDAS`, e cada trilha com
    exatamente um `dref` autocontido.

    A busca por esquema de URL nos bytes (`_ESQUEMA_EM_BINARIO`) vê só ASCII
    literal; URL sem esquema, em UTF-16 ou comprimida dentro do `mdat` passa.
    Não é caminho de carga: o arquivo começa por `ftyp` e sai como áudio, com
    `nosniff`. A fronteira é a estrutura, não a busca.
    """
    try:
        topo = list(_caixas(bruto))
        tipos = [tipo for tipo, _ in topo]
        if not tipos or tipos[0] != b"ftyp" or tipos.count(b"moov") != 1 or b"mdat" not in tipos:
            return "sem ftyp no começo, ou sem exatamente um moov, ou sem mdat"
        if topo[0][1][:4] != b"M4A ":
            return "ftyp sem a marca M4A (áudio MP4)"
        for tipo, _ in topo:
            if tipo not in _CAIXAS_DO_TOPO:
                return f"caixa {tipo!r} fora da lista no topo"
        contagem: dict = {}
        moov = next(corpo for tipo, corpo in topo if tipo == b"moov")
        fora = _arvore_do_moov_fora(b"moov", moov, contagem)
    except ValueError as erro:
        return str(erro)
    if fora:
        return fora
    if contagem.get(b"trak", 0) < 1 or contagem.get(b"dref", 0) != 0:
        return "moov sem trilha, ou dref fora de trilha"
    return None


def _clipe_fora_da_regra(rel: Path, bruto: bytes) -> list[str]:
    achados = []
    if len(rel.parts) != 3 or rel.parts[1] != "clipe" or not _NOME_CLIPE_INTEIRO.match(rel.name) \
            or not re.fullmatch(r"[a-z]+(?:-[a-z]+)*", rel.parts[0]):
        achados.append(f"{rel}: clipe de áudio fora de <cidade>/clipe/ ou com nome fora da forma")
    estrutura = _estrutura_mp4_fora(bruto)
    if estrutura:
        achados.append(f"{rel}: clipe de áudio fora da estrutura MP4: {estrutura}")
    for m in _ESQUEMA_EM_BINARIO.finditer(bruto):
        achados.append(f"{rel}: esquema de URL dentro do clipe: {m.group(0)[:20]!r}")
    return achados


_ESCAPE = re.compile(r"\\(?:x[0-9a-fA-F]{2}|u[0-9a-fA-F{]|[0-9a-fA-F]{1,6})")


def _texto_para_varredura(p: Path) -> str:
    """Todo arquivo da saída como texto, inclusive binário.

    Decodifica com `errors="replace"` em vez de pular arquivo binário. Pular
    criaria ponto cego exatamente onde a varredura promete cobertura total:
    uma URL ASCII dentro de um `.m4a` (metadado, tag de encoder) continuaria
    sendo uma URL que o site carrega. O clipe de áudio entrou em 2026-09-27 e
    foi o primeiro binário da saída; antes dele `read_text` bastava por
    acidente, não por desenho.

    Exceção, que não reabre o ponto cego: o `.m4a` não passa por aqui. Lido como texto, áudio comprimido
    dispara os sinais curtos por acaso; ele tem regra própria
    (`_clipe_fora_da_regra`): pasta e nome do gerador, estrutura MP4 inteira
    contra lista branca, e nenhum esquema de URL em ASCII nos bytes.
    É servido como áudio pela extensão, com `nosniff`.
    """
    return p.read_bytes().decode("utf-8", errors="replace")


_URL_CANONICA_INTEIRA = re.compile(_URL_CANONICA + r"\Z")


def _valores_json_fora(dado) -> list[str]:
    """Strings do JSON já decodificadas, como o busca.js as recebe e concatena em HTML.

    O busca.js põe valores sem escapar em href e innerHTML: escape de JSON
    (`\\t`, `\\n`, `\\u0022`) vira, depois do parse, aspa, controle ou esquema.
    Nenhuma string pode ter aspa, `<`, `>`, barra invertida ou controle; e a que,
    sem o que o navegador tira (controles, espaço, tab e quebra), começar por
    esquema ou `//` tem de ser exatamente uma URL canônica permitida.
    """
    fora: list[str] = []

    def anda(x):
        if isinstance(x, dict):
            for k, v in x.items():
                anda(k)
                anda(v)
        elif isinstance(x, list):
            for v in x:
                anda(v)
        elif isinstance(x, str):
            if re.search(r"[\"'<>\\\x00-\x1f\x7f\u2028\u2029]", x):
                fora.append(f"caractere perigoso em dado: {x[:50]!r}")
            limpo = re.sub(r"[\x00-\x20\x7f]", "", x)
            if limpo[:1] in "/\\" and limpo:
                fora.append(f"caminho absoluto em dado: {x[:50]!r}")
            if re.match(r"(?i)[a-z][a-z0-9+.-]*:|[/\\]{2}", limpo) and not _URL_CANONICA_INTEIRA.match(x):
                fora.append(f"esquema em dado fora da forma permitida: {x[:50]!r}")
    anda(dado)
    return fora


def _sobra_depois_das_permitidas(p: Path, texto: str) -> tuple[str, int]:
    """Apaga as URLs na forma permitida para o tipo de arquivo; devolve o resto e quantas apagou."""
    padrao = {".html": _PERMITIDA_HTML, ".json": _PERMITIDA_JSON}.get(p.suffix)
    if padrao is None:
        return texto, 0
    if p.suffix == ".html":
        inicios = _inicios_de_tag_a(texto)
        partes, ultimo, apagadas = [], 0, 0
        for m in padrao.finditer(texto):
            if m.start() in inicios:
                partes += [texto[ultimo:m.start(1)], " "]
                ultimo, apagadas = m.end(1), apagadas + 1
        partes.append(texto[ultimo:])
        return "".join(partes), apagadas
    return padrao.subn(" ", texto)


def _fora_da_regra(raiz: Path) -> list[str]:
    """Cada sinal de URL que sobra fora das formas permitidas: 'arquivo: tipo: trecho'."""
    achados: list[str] = []
    for p in sorted(raiz.rglob("*")):
        rel = p.relative_to(raiz)
        # Cloudflare Pages: `_worker.js`, `_routes.json`, `_redirects` e `functions/` mudam o
        # que o servidor responde (e podem tirar a CSP); só `_headers` na raiz é esperado
        if any(c.startswith("_") for c in rel.parts) and rel.parts != ("_headers",) \
                or rel.parts[0] == "functions":
            achados.append(f"{rel}: arquivo de configuração do servidor fora do esperado")
            continue
        if not p.is_file():
            continue
        if p.suffix == ".m4a":
            achados += _clipe_fora_da_regra(rel, p.read_bytes())
            continue
        if p.suffix not in _SUFIXOS_PERMITIDOS and rel.parts != ("_headers",):
            achados.append(f"{rel}: tipo de arquivo fora da lista")
        bruto = p.read_bytes()
        # o navegador obedece ao BOM (UTF-16 com BOM esconderia tudo da varredura em UTF-8)
        if bruto[:2] in (b"\xff\xfe", b"\xfe\xff") or bruto[:3] == b"\xef\xbb\xbf" or b"\x00" in bruto:
            achados.append(f"{rel}: BOM ou byte nulo")
        try:
            bruto.decode("utf-8")
        except UnicodeDecodeError:
            achados.append(f"{rel}: não é UTF-8 válido")
        if p.suffix == ".js":
            import hashlib
            if rel.parts != ("busca.js",):
                achados.append(f"{rel}: JS fora da lista (só busca.js)")
            elif hashlib.sha256(p.read_bytes()).hexdigest() != SHA256_BUSCA_JS:
                achados.append(f"{rel}: busca.js mudou; reveja rede e navegação e atualize SHA256_BUSCA_JS")
        if p.suffix == ".html":
            for m in re.finditer(r"(?is)<\s*script\b.*?(?:</\s*script\s*>|$)", _texto_para_varredura(p)):
                if m.group(0) != _TAG_SCRIPT_PERMITIDA:
                    achados.append(f"{rel}: tag de script fora da forma permitida: {m.group(0)[:60]}")
        resto, _ = _sobra_depois_das_permitidas(p, _texto_para_varredura(p))
        if p.suffix == ".html":
            def _audio(m, _pasta=p.parent):
                try:
                    existe = (_pasta.parent / "clipe" / m.group(1)).is_file()
                except OSError:         # nome longo demais para o sistema de arquivos
                    existe = False
                if len(rel.parts) == 3 and rel.parts[1] == "sessao" and existe:
                    return " "
                achados.append(f"{rel}: <audio> fora de <cidade>/sessao/ ou sem o clipe na saída")
                return m.group(0)
            resto = _TAG_AUDIO_PERMITIDA.sub(_audio, resto)
            for m in _TAG_DE_MIDIA.finditer(resto):
                achados.append(f"{rel}: tag de mídia fora da forma do gerador: {resto[m.start():m.start() + 60]}")
        # o navegador tira tab e quebra de linha de dentro da URL. No HTML (atributos) a busca
        # tira os dois; em JS e CSS tira só tab e form feed (quebra de linha separa código, e
        # juntá-las inventaria URL), e a URL partida por quebra de linha tem sinal próprio
        if p.suffix == ".html":
            resto = re.sub(r"[\t\r\n\f\u2028\u2029]", "", resto)
        else:
            resto = re.sub(r"[\t\f]", "", resto)
        if p.suffix in (".html", ".css") and re.search(r"\\[/\\]", resto):
            # em atributo HTML e em URL de CSS a barra invertida não é escape: o navegador a lê como "/"
            achados.append(f"{p.relative_to(raiz)}: barra invertida junto de barra")
        if p.suffix == ".js":
            # continuação de linha e escape simples de JS ("\:" é ":") não escondem URL
            resto = re.sub(r"\\(?:\r\n|[\r\n\u2028\u2029])", "", resto)
            resto = re.sub(r"\\([^0-9a-zA-Z\r\n\u2028\u2029])", r"\1", resto)
        sinais = list(_SINAIS_DE_URL)
        if p.suffix in (".js", ".css", ".html", ".json"):
            sinais.append(("escape de JS/CSS/JSON", _ESCAPE))
        if p.suffix in (".js", ".html"):
            sinais.append(("navegação por JS", _NAVEGACAO))
        if p.suffix == ".json":
            try:
                dado = json.loads(_texto_para_varredura(p))
            except ValueError:
                achados.append(f"{p.relative_to(raiz)}: não é JSON válido")
            else:
                achados += [f"{p.relative_to(raiz)}: {a}" for a in _valores_json_fora(dado)]

        for nome, rx in sinais:
            for m in rx.finditer(resto):
                trecho = resto[max(0, m.start() - 30):m.end() + 40].replace("\n", " ")
                achados.append(f"{p.relative_to(raiz)}: {nome}: {trecho}")
    return achados


def _urls_permitidas(raiz: Path) -> int:
    return sum(_sobra_depois_das_permitidas(p, _texto_para_varredura(p))[1]
               for p in raiz.rglob("*") if p.is_file())


def test_a_saida_inteira_so_fala_com_um_host_e_so_por_link(tmp_path, sessoes):
    """Varre todo arquivo da saída (`.html`, `.css`, `.js`, `.json`, `.txt`, `_headers`, binário).

    URL só na forma exata de link para host da lista, ou de dado em `.json`;
    fora disso, nada com cara de URL. Ver o desenho acima.
    """
    raiz = tmp_path / "dist"
    construir(saida=raiz, **_FONTE)

    fora = _fora_da_regra(raiz)
    assert not fora, f"URL fora das formas permitidas: {fora[:10]}"
    assert _urls_permitidas(raiz), "nenhuma URL encontrada: a varredura não provaria nada"

    css = (raiz / "estilo.css").read_text(encoding="utf-8")
    assert "@import" not in css and "url(" not in css, \
        "a folha de estilo passou a buscar arquivo"
    js = (raiz / "busca.js").read_text(encoding="utf-8")
    assert "WebSocket" not in js and "XMLHttpRequest" not in js
    assert js.count("fetch(") == 1 and "fetch('indice.json')" in js, \
        "o único fetch do site tem de ser literal e relativo"

    # defesa de fundo: a CSP não deixa carregar nem executar nada de fora, nem inline
    assert _csp_fixada(raiz / "_headers") == [], _csp_fixada(raiz / "_headers")


# A CSP inteira, literal: diretiva repetida, maiúscula, `-elem`, host sem esquema ou
# CSP só num caminho mudariam o efeito sem mudar uma busca por pedaço.
CSP_ESPERADA = ("default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
                "img-src 'self'; media-src 'self'; base-uri 'none'; form-action 'none'; "
                "frame-ancestors 'none'")
CABECALHOS_ESPERADOS = ("/*\n  X-Robots-Tag: noindex, nofollow, noarchive, nosnippet\n"
                        "  Referrer-Policy: no-referrer\n  X-Content-Type-Options: nosniff\n"
                        "  Content-Security-Policy: " + CSP_ESPERADA + "\n")


def _csp_fixada(arq: Path) -> list[str]:
    """Problemas do `_headers`: tem de ter um só bloco `/*`, uma só CSP igual à esperada, e nenhum `!`."""
    bruto = arq.read_bytes()
    erros = []
    # o servidor separa linhas só em \n; splitlines() quebraria também em U+2028, \x85, \x0b...
    if re.search(rb"[^\x20-\x7e\n]", bruto):
        erros.append("caractere fora de ASCII imprimível no _headers")
    linhas = bruto.decode("ascii", errors="replace").split("\n")
    caminhos = [l for l in linhas if l.strip() and not l[:1].isspace()]
    if caminhos != ["/*"]:
        erros.append(f"blocos de caminho: {caminhos}")
    csps = [l.strip() for l in linhas if "content-security-policy" in l.lower()]
    if csps != ["Content-Security-Policy: " + CSP_ESPERADA]:
        erros.append(f"CSP diferente da esperada: {csps}")
    if any(l.strip().startswith("!") for l in linhas):
        erros.append("linha `!` remove cabeçalho")
    if bruto != CABECALHOS_ESPERADOS.encode("ascii"):
        erros.append("_headers diferente do esperado (linha a mais, a menos ou mudada)")
    return erros


@pytest.fixture(scope="module")
def _saida_limpa(tmp_path_factory, sessoes):
    """Uma saída real, construída uma vez; cada controle planta numa cópia dela."""
    raiz = tmp_path_factory.mktemp("saida") / "dist"
    construir(saida=raiz, **_FONTE)
    assert not _fora_da_regra(raiz)
    return raiz


def _copia(origem: Path, tmp_path: Path) -> Path:
    import shutil
    destino = tmp_path / "dist"
    shutil.copytree(origem, destino)
    return destino


def _planta(raiz: Path, arquivo: str, trecho: str, *, inicio: bool = False) -> None:
    p = raiz / arquivo
    if not p.exists():                  # arquivo novo só com o trecho (JSON: a validade conta)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(trecho, encoding="utf-8")
        return
    texto = p.read_text(encoding="utf-8")
    if inicio:
        p.write_text(trecho + "\n" + texto, encoding="utf-8")
    elif "</body>" in texto:
        p.write_text(texto.replace("</body>", trecho + "</body>", 1), encoding="utf-8")
    else:
        p.write_text(texto + "\n" + trecho + "\n", encoding="utf-8")


@pytest.mark.parametrize("arquivo, trecho", [
    ("estilo.css", "@import url(https://fonts.googleapis.com/x.css);"),
    ("busca.js", "fetch('https://api.exemplo.com/i.json');"),
    ("index.html", '<source src="https://cdn.exemplo.com/a.mp4">'),
])
def test_controle_positivo_a_varredura_acusa_um_recurso_de_terceiro(tmp_path, _saida_limpa,
                                                                    arquivo, trecho):
    """Sem isto, o teste acima poderia estar passando por não procurar nada.

    Os três casos que a varredura de quatro tags deixava passar: uma fonte no
    `.css`, um `fetch` absoluto no `.js` e um `<source src>` no HTML.
    """
    raiz = _copia(_saida_limpa, tmp_path)
    assert not _fora_da_regra(raiz)
    _planta(raiz, arquivo, trecho)
    assert any(a.startswith(arquivo + ":") for a in _fora_da_regra(raiz)), trecho


# Cada caso: (arquivo, trecho). Todos têm de ser acusados. Reúne cada forma que
# já burlou uma versão anterior desta varredura.
_BURLAS = [
    ("index.html", '<a href="https://www.exemplo.com.br/x">x</a>'),
    # host terminado em ponto, na forma do gerador: um grupo vazio na lista de
    # domínios o aceitaria (ver `_HOST_PERMITIDO`)
    ("index.html", '<a href="https://exemplo.com./x" rel="nofollow noopener" target="_blank">x</a>'),
    ("index.html", '<a href="https://www.youtube.com:x@exemplo.invalid/a">x</a>'),
    ("index.html", '<a href="https://www.youtube.com:443@exemplo.invalid/">x</a>'),
    ("index.html", '<a href="https://exemplo.com#.www.youtube.com">x</a>'),
    ("index.html", '<a href="https://exemplo.com?.www.youtube.com">x</a>'),
    ("index.html", '<a href="https://exemplo.com\\.www.youtube.com/x">x</a>'),
    ("index.html", '<a href="https://www.youtube.com)@exemplo.com/x">x</a>'),
    ("index.html", "<a href=\"https://www.youtube.com'@exemplo.com/x\">x</a>"),
    ("index.html", '<a href="https://www.youtube.com\n.exemplo.com/">x</a>'),
    ("index.html", '<a href="https://naowww.youtube.com/a">x</a>'),
    ("index.html", '<a href="https://www.youtube.com.exemplo.com/a">x</a>'),
    ("index.html", '<a href="//exemplo.com/x">x</a>'),
    ("index.html", '<a href="///exemplo.com/x">x</a>'),
    ("index.html", '<a href="https&#x3A;//exemplo.com/x">x</a>'),
    ("index.html", '<a href="https:/exemplo.com/x">x</a>'),
    ("index.html", '<a href="javascript:void(0)">x</a>'),
    ("index.html", '<img src="https://www.youtube.com/x.png">'),
    ("index.html", "<a title='\" href=\"' style=background:url(https://www.youtube.com/f.png) href=\"#\">x</a>"),
    ("index.html", '<a href="#" ping="https://www.youtube.com/p">x</a>'),
    ("index.html", "<script>/*<a href=\"*/fetch('https://www.youtube.com/x')/*\"*/</script>"),
    ("index.html", "<style>@import 'https://www.youtube.com/x.css';</style>"),
    ("index.html", "<style>b{background:url(h\\74tps://exemplo.com/f.png)}</style>"),
    ("index.html", '<![CDATA[x><img src="https://exemplo.com/p.png">]]>'),
    ("index.html", '<!--><img src="https://www.youtube.com/x.png"><!-- -->'),
    ("index.html", '<meta http-equiv="refresh" content="0;url=//exemplo.com/">'),
    ("index.html", '<img srcset="a.png 1x, //exemplo.com/b.png 2x">'),
    ("index.html", "<img src=x onerror=fetch(`//www.youtube.com/p`)>"),
    ("index.html", '<iframe src="data:text/html;base64,PHA+">'),
    ("index.html", '<base href="//exemplo.com/">'),
    ("index.html", '<svg><title><img src="https://www.youtube.com/x.png"></title></svg>'),
    ("index.html", '<script type="speculationrules">{"prefetch":[{"source":"document"}]}</script>'),
    ("index.html", '<link rel="preconnect" href="https://www.youtube.com">'),
    ("busca.js", "new Image().src='https://www.youtube.com\\x2eexemplo.com/p';"),
    ("busca.js", "new Image().src='https://www.youtube.com/p.gif';"),
    ("busca.js", "fetch('/\\\\exemplo.com/x');"),
    ("estilo.css", "b{background:url(https://www.youtube.com\\9.exemplo.com)}"),
    ("estilo.css", "b{background:url(///exemplo.com/f.png)}"),
    ("extra.json", '{"u": "https://exemplo.com/x"}'),
    ("extra.json", '{"u": "https://www.youtube.com@exemplo.invalid/x"}'),
    ("index.html", '<link rel="stylesheet" href="https://www.youtube.com/x.css">'),
    ("index.html", '<link rel="icon" href="https://www.youtube.com/favicon.ico">'),
    ("index.html", '<link rel="modulepreload" href="https://www.youtube.com/m.js">'),
    ("index.html", '<svg><image href="https://www.youtube.com/p.png"/></svg>'),
    ("index.html", '<img src="/\t/exemplo.com/p.png">'),
    ("index.html", '<img src="/\n/exemplo.com/p.png">'),
    ("index.html", '<img src="/&Tab;/exemplo.com/p.png">'),
    ("index.html", '<img src="https:&NewLine;/&NewLine;/exemplo.com/p.png">'),
    ("index.html", '<meta http-equiv="refresh" content="0;url=/&Tab;/exemplo.com/">'),
    ("busca.js", "fetch(`/\n/exemplo.com/x`);"),
    ("busca.js", "fetch('/\t/exemplo.com/x');"),
    ("busca.js", "fetch(`https:\n//exemplo.com/x`);"),
    ("index.html", '<link rel=stylesheet <a href="https://www.youtube.com/x.css" rel="nofollow noopener" target="_blank">'),
    ("index.html", '<link rel=icon x=<a href="https://www.youtube.com/favicon.ico" rel="nofollow noopener" target="_blank">'),
    ("index.html", '<svg><script <a href="https://www.youtube.com/x.js" rel="nofollow noopener" target="_blank"></script></svg>'),
    ("index.html", '<svg><image <a href="https://www.youtube.com/p.png" rel="nofollow noopener" target="_blank"/></svg>'),
    ("index.html", '<img alt=">" <a href="https://www.youtube.com/x.png" rel="nofollow noopener" target="_blank">'),
    ("index.html", "<script>new Image().src='<a href=\"https://www.youtube.com/p.gif\" rel=\"nofollow noopener\" target=\"_blank\">'.split('\"')[1]</script>"),
    ("index.html", '<script><!--<script></script><a href="https://www.youtube.com/x.js" rel="nofollow noopener" target="_blank">\nfetch(document.currentScript.text.split(\'"\')[1])</script>'),
    ("index.html", '</ <b title="><script>/*"><a href="https://www.youtube.com/x" rel="nofollow noopener" target="_blank">*/fetch(1)</script>'),
    ("extra.json", '{"v": "https:\\u002f\\u002fexemplo.com/x"}'),
    ("extra.json", '{"p": "<img src=\\"https://www.youtube.com/x.png\\">"}'),
    ("extra.json", 'fetch("https://www.youtube.com/x")'),
    ("index.html", '<meta http-equiv="refresh" content="0;url=http:exemplo.com/">'),
    ("index.html", '<meta http-equiv="refresh" content="0;url=HTTP:exemplo.com/">'),
    ("busca.js", "location='http:exemplo.com/x';"),
    ("index.html", '<a href="http:exemplo.com/x">x</a>'),
    ("index.html", '<link rel=stylesheet alt=a=" x=">" y=<a href="https://www.youtube.com/x.css" rel="nofollow noopener" target="_blank">'),
    ("_worker.js", "export default { fetch(r, e) { return e.ASSETS.fetch(r) } }"),
    ("_routes.json", '{"version": 1, "include": ["/*"]}'),
    ("_redirects", "/ /goiania/ 301"),
    ("functions/x.js", "export function onRequest() {}"),
    ("x.mjs", "export const a = 1;"),
    ("x.svg", "<svg></svg>"),
    ("busca.js", "location.host='exemplo.com';"),
    ("busca.js", "location.hostname='exemplo.com';"),
    ("busca.js", "location='/\\\u2028/exemplo.com/';"),
    ("busca.js", "location='https\\:\\\u2028/\\\u2028/exemplo.com/';"),
    ("busca.js", "window.open('/x');"),
    ("index.html", "<script>location.host='exemplo.com'</script>"),
    ("busca.js", "q.addEventListener('keydown',()=>document.querySelector('a.t').click())"),
    ("busca.js", "document.links[0].dispatchEvent(new MouseEvent('click'))"),
    ("busca.js", "history.go(-1)"),
    ("busca.js", "Reflect.apply(open, window, ['/x'])"),
    ("sw.js", "self.addEventListener('fetch', e => e.respondWith(fetch(e.request)))"),
    ("index.html", '<script src="sw.js"></script>'),
    ("index.html", '<script defer src="busca.js"></script><script>navigator.serviceWorker.register("sw.js")</script>'),
    ("extra.json", '[{"v": "ht\\ttp:exemplo.com/x"}]'),
    ("extra.json", '[{"v": "\\nhttp:exemplo.com/x"}]'),
    ("extra.json", '[{"v": "\\thttp:exemplo.com/x"}]'),
    ("extra.json", '[{"v": "java\\tscript:alert(1)"}]'),
    ("extra.json", '[{"v": "#\\" ping=\\"/p"}]'),
    ("extra.json", '[{"c": "http:exemplo.com/x"}]'),
    ("extra.json", '[{"v": " //exemplo.com/x"}]'),
    ("index.html", '<meta http-equiv="refresh" content="0;url=\\/exemplo.com/">'),
    ("index.html", '<a href="\\/exemplo.com/x">x</a>'),
    ("index.html", '<meta http-equiv="refresh" content="0;url=\\/www.youtube.com/x">'),
]


@pytest.mark.parametrize("arquivo, trecho", _BURLAS, ids=[f"{i:02d}" for i in range(len(_BURLAS))])
def test_controle_positivo_cada_burla_conhecida_e_acusada(tmp_path, _saida_limpa, arquivo, trecho):
    raiz = _copia(_saida_limpa, tmp_path)
    assert not _fora_da_regra(raiz)
    _planta(raiz, arquivo, trecho)
    assert _fora_da_regra(raiz), trecho


@pytest.mark.parametrize("cabecalho", [
    "/*\n  Content-Security-Policy: script-src https://exemplo.com; " + CSP_ESPERADA,
    "/*\n  Content-Security-Policy: " + CSP_ESPERADA.replace("script-src", "Script-Src"),
    "/*\n  Content-Security-Policy: " + CSP_ESPERADA + "; script-src-elem exemplo.com",
    "/*\n  Content-Security-Policy: " + CSP_ESPERADA + "\n/goiania/*\n  ! Content-Security-Policy",
    "/*\n  Content-Security-Policy: " + CSP_ESPERADA + "\n  ! X-Robots-Tag",
    "/*\n  Content-Security-Policy: " + CSP_ESPERADA + "\u2028  ; script-src-elem * 'unsafe-inline'",
    "/*\n  Content-Security-Policy: " + CSP_ESPERADA + "\x85  ; frame-src *",
    CABECALHOS_ESPERADOS.replace("  X-Content-Type-Options: nosniff\n", ""),
    CABECALHOS_ESPERADOS + "  Refresh: 0;url=/goiania/\n",
    "/index.html\n  Content-Security-Policy: " + CSP_ESPERADA,
    "/*\n  X-Content-Type-Options: nosniff",
])
def test_controle_positivo_csp_afrouxada_e_acusada(tmp_path, cabecalho):
    arq = tmp_path / "_headers"
    arq.write_text(CABECALHOS_ESPERADOS, encoding="utf-8")
    assert _csp_fixada(arq) == []
    arq.write_text(cabecalho + "\n", encoding="utf-8")
    assert _csp_fixada(arq), cabecalho


@pytest.mark.parametrize("texto, aceito", [
    ('<p><a href="x">', True),
    ('<img alt=">" <a href="x">', False),
    ('<link rel=stylesheet <a href="x">', False),
    ('<link rel=stylesheet alt=a=" x=">" y=<a href="x">', False),
    ('<svg><a href="x"></svg>', False),
    ('<!-- --><a href="x">', False),
    ('</ x><a href="x">', False),
    ('<title><a href="x"></title><p>', False),
    ('<link rel=stylesheet x=' + "A" * 250 + '=" y=" >" <a href="x">', False),
])
def test_controle_positivo_tokenizador_so_aceita_inicio_real_de_a(texto, aceito):
    """O tokenizador, sozinho: nenhum caso depende de outra regra para ser acusado."""
    pos = texto.find("<a ")
    assert (pos in _inicios_de_tag_a(texto)) is aceito, texto


@pytest.mark.parametrize("trecho", [
    "fetch('https://exemplo.com/x');",
    "location='http:exemplo.com/x';",
    "location.host='exemplo.com';",
    "window.open('/x');",
    "x='\\u0068ttps://exemplo.com';",
])
def test_controle_positivo_sinais_de_js_valem_sem_o_sha(tmp_path, _saida_limpa, monkeypatch, trecho):
    """A segunda camada (sinais) acusa o JS mesmo com o sha256 atualizado para o JS plantado."""
    import hashlib
    raiz = _copia(_saida_limpa, tmp_path)
    _planta(raiz, "busca.js", trecho)
    monkeypatch.setitem(globals(), "SHA256_BUSCA_JS",
                        hashlib.sha256((raiz / "busca.js").read_bytes()).hexdigest())
    achados = _fora_da_regra(raiz)
    assert achados and not any("busca.js mudou" in a for a in achados), (trecho, achados)


@pytest.mark.parametrize("arquivo, trecho, motivo", [
    ("estilo.css", 'b{content:"\\61"}', "escape de JS/CSS/JSON"),
    ("index.html", "<p>a\\\\ b</p>", "barra invertida junto de barra"),
    ("extra.json", '[{"c": "/"}]', "caminho absoluto em dado"),
    ("extra.json", '[{"x": "<b>"}]', "caractere perigoso em dado"),
    ("extra.json", '[{"c": "tel:x"}]', "esquema em dado fora da forma permitida"),
    ("index.html", '<base target="_blank">', "<base>"),
    ("index.html", "<p>&#65;</p>", "entidade numérica"),
    ("index.html", '<link rel="prefetch">', "pré-busca"),
    ("estilo.css", "b{x:'/\n/a'}", "URL partida por quebra de linha"),
])
def test_controle_positivo_cada_camada_tem_caso_so_dela(tmp_path, _saida_limpa, arquivo, trecho, motivo):
    """Cada caso só é acusado pela camada nomeada: os outros sinais não o pegam."""
    raiz = _copia(_saida_limpa, tmp_path)
    _planta(raiz, arquivo, trecho)
    achados = _fora_da_regra(raiz)
    assert achados and all(motivo in a for a in achados), (trecho, achados)


@pytest.mark.parametrize("codificacao", ["utf-16", "utf-16-le", "utf-16-be", "utf-8-sig"])
def test_controle_positivo_html_em_outra_codificacao_e_acusado(tmp_path, _saida_limpa, codificacao):
    raiz = _copia(_saida_limpa, tmp_path)
    alvo = raiz / "404.html"
    texto = alvo.read_text(encoding="utf-8").replace(
        "</body>", '<meta http-equiv="refresh" content="0;url=https://exemplo.com/"></body>')
    bom = {"utf-16-le": b"\xff\xfe", "utf-16-be": b"\xfe\xff"}.get(codificacao, b"")
    alvo.write_bytes(bom + texto.encode(codificacao))
    assert _fora_da_regra(raiz), codificacao


def test_controle_negativo_link_na_forma_do_gerador_passa(tmp_path, _saida_limpa):
    """O outro lado: link para host permitido na forma exata do gerador não é acusado."""
    raiz = _copia(_saida_limpa, tmp_path)
    antes = _urls_permitidas(raiz)
    _planta(raiz, "index.html",
            '<a href="https://www.youtube.com/watch?v=abc&amp;t=967s" '
            'rel="nofollow noopener" target="_blank">vídeo</a>')
    assert not _fora_da_regra(raiz)
    assert _urls_permitidas(raiz) == antes + 1


def _caixa(tipo: bytes, corpo: bytes) -> bytes:
    return (8 + len(corpo)).to_bytes(4, "big") + tipo + corpo


_DREF = _caixa(b"dref", bytes(4) + (1).to_bytes(4, "big") + _caixa(b"url ", b"\x00\x00\x00\x01"))
_FTYP = _caixa(b"ftyp", b"M4A \x00\x00\x02\x00isomM4A ")


def _trak(dref: bytes = _DREF) -> bytes:
    return _caixa(b"trak", _caixa(b"mdia", _caixa(b"minf", _caixa(b"dinf", dref))))


_MOOV = _caixa(b"moov", _trak())
_MDAT = _caixa(b"mdat", bytes(range(256)) * 8)
_MP4 = _FTYP + _MOOV + _caixa(b"free", b"") + _MDAT


def _com_clipe(raiz: Path, nome: str = "VID-967080-984800.m4a", conteudo: bytes = _MP4,
               pasta: str = "itaperuna/clipe", pagina: str = "itaperuna/sessao/VID.html") -> None:
    c = raiz / pasta / nome
    c.parent.mkdir(parents=True, exist_ok=True)
    c.write_bytes(conteudo)
    _planta(raiz, pagina, '<!doctype html><html><body><audio class="clipe" controls preload="none" '
                          f'src="../clipe/{nome}"></audio></body></html>')


def test_controle_negativo_clipe_na_forma_do_gerador_passa(tmp_path, _saida_limpa):
    """O clipe real (binário, com bytes nulos e não UTF-8) e a tag do gerador não são acusados."""
    raiz = _copia(_saida_limpa, tmp_path)
    _com_clipe(raiz)
    assert not _fora_da_regra(raiz)


@pytest.mark.parametrize("pasta, nome", [
    ("itaperuna/outra", "VID-1-2.m4a"), ("itaperuna/clipe", "x.m4a"), ("clipe", "VID-1-2.m4a"),
    (".well-known/clipe", "VID-1-2.m4a"), ("itaperuna/clipe/sub", "VID-1-2.m4a"),
    ("itaperuna/clipe", "VID-1-2.m4a.m4a")])
def test_controle_positivo_clipe_sozinho_fora_do_lugar_e_acusado(tmp_path, _saida_limpa, pasta, nome):
    """Só o arquivo, sem página que o cite: acusa pela regra de pasta e nome, não pela tag."""
    raiz = _copia(_saida_limpa, tmp_path)
    (raiz / pasta).mkdir(parents=True, exist_ok=True)
    (raiz / pasta / nome).write_bytes(_MP4)
    assert any("fora de <cidade>/clipe/" in a for a in _fora_da_regra(raiz)), pasta


@pytest.mark.parametrize("tag", [
    '<audio controls autoplay src="../clipe/VID-967080-984800.m4a"></audio>',
    '<AUDIO CONTROLS SRC="../clipe/VID-967080-984800.m4a"></AUDIO>',
    '<video src="../clipe/VID-967080-984800.m4a"></video>',
    '<embed src="../clipe/VID-967080-984800.m4a">',
    '<object data="../clipe/VID-967080-984800.m4a"></object>',
    '<iframe src="../clipe/VID-967080-984800.m4a"></iframe>',
])
def test_controle_positivo_midia_fora_da_forma_sem_preload_e_acusada(tmp_path, _saida_limpa, tag):
    raiz = _copia(_saida_limpa, tmp_path)
    _com_clipe(raiz)
    _planta(raiz, "itaperuna/sessao/VID.html", tag)
    assert any("tag de mídia" in a for a in _fora_da_regra(raiz)), tag


@pytest.mark.parametrize("esquema", [b"http://", b"https://", b"ftp://", b"sftp://", b"ws://",
                                     b"wss://", b"file://", b"javascript:", b"vbscript:",
                                     b"data:text/", b"blob:https"])
def test_controle_positivo_cada_esquema_dentro_do_clipe_e_acusado(tmp_path, _saida_limpa, esquema):
    raiz = _copia(_saida_limpa, tmp_path)
    _com_clipe(raiz, conteudo=_MP4.replace(bytes(range(256))[:len(esquema)], esquema.upper(), 1))
    assert any("esquema de URL" in a for a in _fora_da_regra(raiz)), esquema


@pytest.mark.parametrize("tag", ['<track src="../clipe/VID-967080-984800.m4a">',
                                 '<frame src="x.html">', '<portal src="x.html"></portal>'])
def test_controle_positivo_outras_tags_de_conteudo_embutido_sao_acusadas(tmp_path, _saida_limpa, tag):
    raiz = _copia(_saida_limpa, tmp_path)
    _com_clipe(raiz)
    _planta(raiz, "itaperuna/sessao/VID.html", tag)
    assert any("tag de mídia" in a for a in _fora_da_regra(raiz)), tag


@pytest.mark.parametrize("caso", ["fora-da-pasta", "nome", "sem-ftyp", "url-dentro",
                                  "data-dentro", "stub-html", "html-anexado",
                                  "caixa-estranha", "referencia", "dref-externo",
                                  "audio-em-outra-pasta", "audio-sem-clipe", "ftyp-depois",
                                  "moov-duplo", "sem-mdat", "rdrf", "alis", "sobra", "truncado",
                                  "urn-no-dref", "javascript-dentro", "source-solto", "cmov",
                                  "trilha-sem-dref", "segunda-trilha-externa", "dref-vazio",
                                  "caixa-desconhecida-no-moov", "nome-longo", "dois-moov",
                                  "caixa-de-tamanho-zero", "rmra-ao-lado", "duas-dref-numa-trilha",
                                  "moov-sem-trilha", "audio-com-atributo-a-mais", "extensao-dupla",
                                  "dref-contagem-enorme", "filme-de-referencia-no-moov", "marca-quicktime", "audio-fora-da-sessao",
                                  "audio-externo", "audio-com-autoplay"])
def test_controle_positivo_clipe_fora_da_regra_e_acusado(tmp_path, _saida_limpa, caso):
    raiz = _copia(_saida_limpa, tmp_path)
    if caso == "fora-da-pasta":
        _com_clipe(raiz, pasta="itaperuna/outra")
    elif caso == "nome":
        _com_clipe(raiz, nome="x.m4a")
    elif caso == "sem-ftyp":
        _com_clipe(raiz, conteudo=b"<html>" + _MP4)
    elif caso == "url-dentro":
        _com_clipe(raiz, conteudo=_MP4.replace(bytes(range(256))[:21], b"\x00https://exemplo.com/a"[:21], 1))
    elif caso == "data-dentro":
        _com_clipe(raiz, conteudo=_MP4.replace(bytes(range(256))[:16], b"DATA:text/html,x", 1))
    elif caso == "stub-html":
        _com_clipe(raiz, conteudo=b"\x00\x00\x00\x08ftyp<html><script>x</script>")
    elif caso == "html-anexado":
        _com_clipe(raiz, conteudo=_MP4 + b"<iframe src='//exemplo.com/x'>")
    elif caso == "caixa-estranha":
        _com_clipe(raiz, conteudo=_MP4 + _caixa(b"uuid", b"<html>"))
    elif caso == "referencia":
        _com_clipe(raiz, conteudo=_MP4.replace(b"dinf", b"rmra", 1))
    elif caso == "dref-externo":
        _com_clipe(raiz, conteudo=_MP4.replace(b"url \x00\x00\x00\x01", b"url \x00\x00\x00\x00", 1))
    elif caso == "ftyp-depois":
        _com_clipe(raiz, conteudo=_MOOV + _FTYP + _MDAT)
    elif caso == "moov-duplo":
        _com_clipe(raiz, conteudo=_MP4 + _caixa(b"moov", b""))
    elif caso == "sem-mdat":
        _com_clipe(raiz, conteudo=_FTYP + _MOOV)
    elif caso == "rdrf":
        _com_clipe(raiz, conteudo=_MP4.replace(b"dinf", b"rdrf", 1))
    elif caso == "alis":
        _com_clipe(raiz, conteudo=_MP4.replace(b"dinf", b"alis", 1))
    elif caso == "sobra":
        _com_clipe(raiz, conteudo=_MP4 + bytes(4))
    elif caso == "truncado":
        _com_clipe(raiz, conteudo=_MP4[:-5])
    elif caso == "urn-no-dref":
        _com_clipe(raiz, conteudo=_MP4.replace(b"url \x00\x00\x00\x01", b"urn \x00\x00\x00\x00", 1))
    elif caso == "javascript-dentro":
        _com_clipe(raiz, conteudo=_MP4.replace(bytes(range(256))[:11], b"JavaScript:", 1))
    elif caso == "cmov":
        import zlib
        escondido = _MOOV.replace(b"url \x00\x00\x00\x01", b"url \x00\x00\x00\x00", 1)
        cmov = _caixa(b"cmov", _caixa(b"dcom", b"zlib") + _caixa(b"cmvd", len(escondido).to_bytes(4, "big")
                                                                  + zlib.compress(escondido)))
        isca = _trak()
        _com_clipe(raiz, conteudo=_FTYP + _caixa(b"moov", cmov + isca) + _MDAT)
    elif caso == "trilha-sem-dref":
        _com_clipe(raiz, conteudo=_FTYP + _caixa(b"moov", _caixa(b"trak", _caixa(b"mdia", b""))) + _MDAT)
    elif caso == "segunda-trilha-externa":
        externa = _MOOV[8:].replace(b"url \x00\x00\x00\x01", b"url \x00\x00\x00\x00", 1)
        _com_clipe(raiz, conteudo=_FTYP + _caixa(b"moov", _MOOV[8:] + externa) + _MDAT)
    elif caso == "dref-vazio":
        _com_clipe(raiz, conteudo=_FTYP + _caixa(b"moov", _trak(_caixa(b"dref", bytes(8)))) + _MDAT)
    elif caso == "caixa-desconhecida-no-moov":
        _com_clipe(raiz, conteudo=_FTYP + _caixa(b"moov", _MOOV[8:] + _caixa(b"uuid", bytes(16))) + _MDAT)
    elif caso == "dois-moov":
        _com_clipe(raiz, conteudo=_FTYP + _MOOV + _MOOV + _MDAT)
    elif caso == "caixa-de-tamanho-zero":
        # tipo da lista branca com tamanho 0: sem a regra do tamanho mínimo, o laço não avança
        _com_clipe(raiz, conteudo=_FTYP + _caixa(b"moov", _trak() + b"\x00\x00\x00\x00udta") + _MDAT)
    elif caso == "rmra-ao-lado":
        _com_clipe(raiz, conteudo=_FTYP + _caixa(b"moov", _caixa(b"trak", _caixa(b"mdia", _caixa(
            b"minf", _caixa(b"dinf", _DREF) + _caixa(b"rmra", b""))))) + _MDAT)
    elif caso == "duas-dref-numa-trilha":
        _com_clipe(raiz, conteudo=_FTYP + _caixa(b"moov", _trak(_DREF + _DREF)) + _MDAT)
    elif caso == "filme-de-referencia-no-moov":
        _com_clipe(raiz, conteudo=_FTYP + _caixa(b"moov", _trak() + _caixa(b"rmra", _caixa(
            b"rmda", _caixa(b"rdrf", bytes(12))))) + _MDAT)
    elif caso == "marca-quicktime":
        _com_clipe(raiz, conteudo=_caixa(b"ftyp", b"qt  \x00\x00\x02\x00qt  ") + _MP4[len(_FTYP):])
    elif caso == "moov-sem-trilha":
        _com_clipe(raiz, conteudo=_FTYP + _caixa(b"moov", _caixa(b"udta", b"")) + _MDAT)
    elif caso == "audio-com-atributo-a-mais":
        _com_clipe(raiz)
        _planta(raiz, "itaperuna/sessao/VID.html", '<audio class="clipe" controls preload="none" '
                'onplay="x()" src="../clipe/VID-967080-984800.m4a"></audio>')
    elif caso == "extensao-dupla":
        _com_clipe(raiz, nome="VID-1-2.m4a.m4a")
    elif caso == "dref-contagem-enorme":
        _com_clipe(raiz, conteudo=_FTYP + _caixa(b"moov", _trak(_caixa(
            b"dref", bytes(4) + (0xFFFFFFFF).to_bytes(4, "big") + _caixa(b"url ", b"\x00\x00\x00\x01")))) + _MDAT)
    elif caso == "nome-longo":
        _planta(raiz, "itaperuna/sessao/VID.html", '<audio class="clipe" controls preload="none" '
                f'src="../clipe/{"A" * 300}-1-2.m4a"></audio>')
    elif caso == "source-solto":
        _com_clipe(raiz)
        _planta(raiz, "itaperuna/sessao/VID.html", '<source src="../clipe/VID-967080-984800.m4a">')
    elif caso == "audio-em-outra-pasta":
        _com_clipe(raiz, pagina="itaperuna/outra/p.html")
    elif caso == "audio-sem-clipe":
        _planta(raiz, "itaperuna/sessao/VID.html", '<audio class="clipe" controls preload="none" '
                'src="../clipe/VID-1-2.m4a"></audio>')
    elif caso == "audio-fora-da-sessao":
        _com_clipe(raiz)
        _planta(raiz, "index.html", '<audio class="clipe" controls preload="none" '
                'src="../clipe/VID-967080-984800.m4a"></audio>')
    elif caso == "audio-externo":
        _com_clipe(raiz)                # o clipe existe: só o formato do src pode acusar
        _planta(raiz, "itaperuna/sessao/VID.html", '<audio class="clipe" controls preload="none" '
                'src="https://exemplo.com/../clipe/VID-967080-984800.m4a"></audio>')
    elif caso == "audio-com-autoplay":
        _com_clipe(raiz)
        _planta(raiz, "itaperuna/sessao/VID.html", '<audio class="clipe" controls preload="auto" '
                'src="../clipe/VID-967080-984800.m4a"></audio>')
    assert _fora_da_regra(raiz), caso


def test_a_saida_e_servivel_por_um_servidor_burro(tmp_path, sessoes):
    """Prova de hospedagem: um servidor de arquivo devolve 200 em tudo.

    A hospedagem põe esta saída atrás do Cloudflare Pages, que é exatamente isto: um
    servidor que só sabe entregar arquivo pelo caminho. Se alguma página
    dependesse de reescrita de URL, de índice de diretório ou de execução no
    servidor, ela funcionaria em `file://` e quebraria hospedada.

    O servidor sobe em `localhost`, não sai da máquina, e serve só o `tmp_path`.
    """
    import http.server
    import socketserver
    import threading
    import urllib.request

    raiz = tmp_path / "dist"
    construir(saida=raiz, **_FONTE)

    class Silencioso(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *a):  # noqa: D102
            pass

    def handler(*args, **kwargs):
        return Silencioso(*args, directory=str(raiz), **kwargs)

    with socketserver.TCPServer(("127.0.0.1", 0), handler) as srv:
        porta = srv.server_address[1]
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            alvos = sorted(p.relative_to(raiz).as_posix()
                           for p in raiz.rglob("*") if p.is_file())
            assert len(alvos) >= 14
            for alvo in alvos:
                url = f"http://127.0.0.1:{porta}/{alvo}"
                with urllib.request.urlopen(url, timeout=5) as r:
                    assert r.status == 200, f"{alvo} devolveu {r.status}"
                    assert r.read(), f"{alvo} veio vazio"
            # A raiz tem de servir o index sem ninguém digitar o nome dele.
            with urllib.request.urlopen(
                    f"http://127.0.0.1:{porta}/", timeout=5) as r:
                assert b"<a class=\"marca\" href=\"index.html\">Legis</a>" in r.read()
        finally:
            srv.shutdown()
            t.join(timeout=5)


def test_a_saida_e_so_arquivo_estatico(tmp_path, sessoes):
    raiz = tmp_path / "dist"
    construir(saida=raiz, apenas=[SLUG], **_FONTE)
    extensoes = {p.suffix for p in raiz.rglob("*") if p.is_file()}
    # `.m4a` entrou em 2026-09-27 com o clipe de áudio. Continua sendo arquivo
    # estático servido pelo mesmo host: o ponto deste teste é que nada no site
    # exige servidor de aplicação, e áudio não exige.
    assert extensoes <= {".html", ".css", ".js", ".json", ".txt", ".m4a", ""}, \
        extensoes
    assert (raiz / "_headers").exists()
    assert (raiz / "404.html").exists()


def test_cabecalhos_pedem_noindex_para_o_que_nao_e_html(tmp_path, sessoes):
    """`indice.json` carrega o texto inteiro e não tem onde pôr meta tag."""
    raiz = tmp_path / "dist"
    construir(saida=raiz, apenas=[SLUG], **_FONTE)
    txt = (raiz / "_headers").read_text(encoding="utf-8")
    assert "X-Robots-Tag" in txt and "noindex" in txt


def test_a_CSP_permite_exatamente_o_que_o_site_carrega(tmp_path, sessoes):
    """A CSP tem de cobrir cada classe de recurso que a saída realmente pede.

    CSP errada falha dos dois lados e os dois são ruins: frouxa demais não
    protege, apertada demais quebra a busca para o leitor e ninguém descobre
    até alguém reclamar. Este teste liga uma coisa à outra: lê da saída quais
    classes de recurso existem e exige que cada uma esteja liberada.

    Eixo que este teste não cobre: se o navegador aplica a CSP como escrita.
    Isso só se vê num navegador de verdade, e é um passo do
    `docs/portal.md`, não um teste.
    """
    raiz = tmp_path / "dist"
    construir(saida=raiz, **_FONTE)
    csp = ""
    for linha in (raiz / "_headers").read_text(encoding="utf-8").splitlines():
        if linha.strip().startswith("Content-Security-Policy:"):
            csp = linha.split(":", 1)[1].strip()
    assert csp, "sem CSP no `_headers`"
    dirs = {}
    for pedaco in csp.split(";"):
        partes = pedaco.split()
        if partes:
            dirs[partes[0]] = partes[1:]
    assert dirs.get("default-src") == ["'none'"], \
        "default-src tem de ser 'none': o que não foi previsto não carrega"

    # Que classes de recurso a saída de fato pede?
    precisa = set()
    for pag in raiz.rglob("*.html"):
        texto = pag.read_text(encoding="utf-8")
        if re.search(r"<script\b", texto):
            precisa.add("script-src")
        if re.search(r'<link\b[^>]*rel="stylesheet"', texto) or "<style" in texto:
            precisa.add("style-src")
        if re.search(r"<img\b", texto):
            precisa.add("img-src")
        if re.search(r"<(?:audio|video|source)\b", texto):
            precisa.add("media-src")
        assert "<iframe" not in texto, "iframe novo: a CSP não o libera"
    if "fetch(" in (raiz / "busca.js").read_text(encoding="utf-8"):
        precisa.add("connect-src")
    assert {"script-src", "style-src", "connect-src"} <= precisa, \
        f"a varredura não achou o que já se sabe existir: {precisa}"
    for d in precisa:
        assert dirs.get(d) == ["'self'"], \
            f"a saída pede {d} e a CSP não libera: {dirs.get(d)}"

    # E as travas que não dependem do que a saída pede.
    for d in ("base-uri", "form-action", "frame-ancestors"):
        assert dirs.get(d) == ["'none'"], f"{d} deveria ser 'none'"


def _media_src_fora(cabecalhos: str) -> str | None:
    """O que impede o `<audio>` do clipe de tocar sob a CSP do `_headers`, ou None."""
    csps = [l.split(":", 1)[1] for l in cabecalhos.split("\n")
            if l.strip().lower().startswith("content-security-policy:")]
    if len(csps) != 1:
        return f"esperava uma CSP, achei {len(csps)}"
    dirs = {}
    for pedaco in csps[0].split(";"):
        partes = pedaco.split()
        if partes:
            dirs[partes[0].lower()] = partes[1:]
    if dirs.get("media-src") != ["'self'"]:
        return f"media-src é {dirs.get('media-src')}, e o default-src 'none' recusa o clipe"
    return None


def test_a_CSP_deixa_o_clipe_de_audio_tocar():
    """O gerador escreve `media-src 'self'`, sem depender de haver sessão no ambiente.

    O clipe é servido da mesma origem que a página. Sem a diretiva, o
    `default-src 'none'` vale para mídia e o navegador recusa o `<audio>` no
    site hospedado; em `file://` não há CSP e o defeito não aparece.
    """
    from legis.sitio import CABECALHOS
    assert _media_src_fora(CABECALHOS) is None, _media_src_fora(CABECALHOS)


@pytest.mark.parametrize("troca", [
    ("media-src 'self'; ", ""),
    ("media-src 'self'", "media-src 'none'"),
    ("media-src 'self'", "media-src https://exemplo.invalid"),
])
def test_controle_positivo_csp_sem_media_src_e_acusada(troca):
    from legis.sitio import CABECALHOS
    assert troca[0] in CABECALHOS
    assert _media_src_fora(CABECALHOS.replace(*troca)), troca


def test_404_nao_confunde_ausencia_de_pagina_com_ausencia_de_sessao(tmp_path,
                                                                    sessoes):
    raiz = tmp_path / "dist"
    construir(saida=raiz, apenas=[SLUG], **_FONTE)
    texto = (raiz / "404.html").read_text(encoding="utf-8")
    assert "não quer dizer que a sessão não" in texto
    assert "noindex" in texto


def test_controle_positivo_trava_de_estatistica_pega_secretario(cad):
    """"Nenhuma pessoa" inclui quem não é vereador.

    O escopo ampliado do cadastro existe porque essas pessoas são citadas em
    plenário sem poder falar. Na página de números elas também não entram.
    """
    from legis.sitio import nomes_de_pessoas, nomes_do_cadastro
    secretario = cad.config.entidades[0].nome
    assert secretario not in nomes_do_cadastro(cad)
    assert secretario in nomes_de_pessoas(cad)
    with pytest.raises(ErroSitio, match="TRAVA DE ESTAT"):
        verificar_sem_pessoa(f"<p>{secretario}</p>", [cad], "teste")


# ---------------------------------------------------------------------------
# O link de volta: todos os termos, não uma amostra
# ---------------------------------------------------------------------------

_LINHA_DE_TERMO = re.compile(
    r"<tr><td><a href=\"([^\"]+)\">([^<]+)</a></td><td class='num'>(\d+)</td></tr>")


def _links_de_termo(raiz: Path) -> list[tuple[dict, str, int, str]]:
    """(parâmetros da URL, termo, número publicado, origem) de cada linha."""
    import html as _html
    import urllib.parse

    fora = []
    for pag in sorted(raiz.rglob("numeros.html")):
        texto = pag.read_text(encoding="utf-8")
        for href, termo, n in _LINHA_DE_TERMO.findall(texto):
            query = urllib.parse.urlparse(_html.unescape(href)).query
            par = {k: v[0] for k, v in urllib.parse.parse_qs(query).items()}
            fora.append((par, termo, int(n), str(pag.relative_to(raiz))))
    return fora


def test_todo_link_de_termo_devolve_o_numero_que_a_pagina_afirma(acervo, tmp_path):
    """O defeito que reprovou a primeira versão, e a trava contra ele.

    A contagem publicada é por sessão; a busca rodava sobre o índice inteiro.
    Medido na versão anterior: 12 dos 26 links divergiam, `prefeito` dizia
    14 na página de Itaperuna e devolvia 27; `cidade` dizia 10 na de Goiânia e
    devolvia 24. Os 14 que batiam batiam por acidente, porque o termo só
    ocorria numa sessão.

    Este teste confere todos os links, não uma amostra, e refaz o caminho do
    leitor: pega os parâmetros da URL, recorta o `indice.json` por eles, aplica
    a regra de palavra inteira e exige o mesmo número.

    Ele é deliberadamente independente das funções que produziram o número: lê
    a página renderizada e o índice publicado. Uma conferência que chamasse
    `contar_trechos` de novo estaria comparando a função consigo mesma.
    """
    from legis.estatistica import tokens_do_trecho

    raiz = tmp_path / "dist"
    construir(saida=raiz)
    idx = json.loads((raiz / "indice.json").read_text(encoding="utf-8"))
    linhas = _links_de_termo(raiz)
    assert len(linhas) >= 20, \
        f"só {len(linhas)} links conferidos — a varredura não provaria nada"

    divergem = []
    for par, termo, publicado, origem in linhas:
        assert par.get("exato") == "1", f"{origem}: {termo} sem `exato=1`"
        recorte = [o for o in idx
                   if (par.get("c") in (None, o["c"]))
                   and (par.get("s") in (None, o["s"]))
                   and (par.get("m") in (None, o["m"]))]
        achados = sum(1 for o in recorte if par["q"] in tokens_do_trecho(o["x"]))
        if achados != publicado:
            divergem.append(f"{origem} {termo}: página={publicado} busca={achados}")
        # O JS corta a lista em 200, mas conta antes de cortar. Se um termo
        # publicado passar disso, o total continua certo e só a lista encurta.
        assert publicado < 10_000
    assert not divergem, f"{len(divergem)} de {len(linhas)} links divergem: {divergem}"


def test_todo_link_de_termo_carrega_o_recorte_da_contagem(acervo, tmp_path):
    """Sem `c=`/`s=`/`m=` na URL, o número da página não tem como conferir."""
    raiz = tmp_path / "dist"
    construir(saida=raiz)
    for par, termo, _, origem in _links_de_termo(raiz):
        assert par.get("c"), f"{origem}: {termo} sem recorte de cidade"
        assert par.get("s") or par.get("m"), \
            f"{origem}: {termo} sem recorte de sessão nem de modelo"


def test_controle_positivo_a_conferencia_de_link_acusa_escopo_errado(acervo, tmp_path):
    """Se o recorte sumir da URL, a conferência acima tem de reprovar.

    Sem este controle, o teste anterior poderia estar passando por comparar
    duas coisas que não se distinguem: foi exatamente assim que a conferência
    Python × JS deixou o escopo passar: ela media a quebra de palavra, que
    estava certa, e nada media o recorte.
    """
    from legis.estatistica import tokens_do_trecho

    raiz = tmp_path / "dist"
    construir(saida=raiz)
    idx = json.loads((raiz / "indice.json").read_text(encoding="utf-8"))
    divergem = 0
    for par, _termo, publicado, _origem in _links_de_termo(raiz):
        # o mesmo cálculo, sem recorte nenhum: é o que a versão reprovada fazia
        achados = sum(1 for o in idx if par["q"] in tokens_do_trecho(o["x"]))
        if achados != publicado:
            divergem += 1
    assert divergem > 0, (
        "sem recorte, nenhum link divergiu — então o teste de cima não está "
        "medindo o recorte, e sim outra coisa"
    )


def test_a_busca_aplica_e_mostra_o_recorte():
    from legis.sitio import BUSCA_JS
    assert "noRecorte" in BUSCA_JS
    assert "escopoAtual" in BUSCA_JS
    # o recorte tem de ser visível e reversível, não filtro silencioso
    assert "Busca restrita a" in BUSCA_JS
    assert "buscar em tudo" in BUSCA_JS
    # e o total é contado antes do corte de exibição
    assert "todos.length" in BUSCA_JS


def test_indice_carrega_o_modelo_de_cada_trecho(cad_s, sessoes):
    """O recorte por modelo só existe se o índice souber o modelo."""
    linhas = indice_busca([(SLUG, cad_s, sessoes)])
    assert linhas
    assert all(l["m"] for l in linhas)


# ---------------------------------------------------------------------------
# Zero latente na tendência
# ---------------------------------------------------------------------------

def test_tendencia_do_periodo_recebe_vocabulario_de_verdade(acervo, tmp_path):
    """A página de período chamava `tendencia(numeros, {})`.

    Enquanto o acervo falhava nas outras condições, `possivel` era False por
    outro motivo e ninguém via. No dia em que passasse, a função devolveria
    `possivel=True` com `subiram` vazio e a página publicaria uma tabela em
    branco sob "Temas que cresceram".
    """
    from legis.cadastro import Cadastro as _C
    from legis.sitio import vocabularios_de

    raiz = tmp_path / "dist"
    r = construir(saida=raiz)
    total = 0
    for slug in r["cidades"]:
        c = _C.carregar(RAIZ / "dados" / "cidades" / f"{slug}.yaml")
        total += len(vocabularios_de(c, carregar_sessoes(c, slug,
                                                         raiz=RAIZ / "dados")))
    assert total >= 1, "sem vocabulário nenhum este teste não prova nada"


def test_controle_positivo_zero_de_tendencia_sai_por_extenso_e_nao_em_tabela():
    """Tabela vazia sob "Temas que cresceram" é a pior forma de publicar zero.

    Parece resultado e não diz o que mediu. Quando a comparação é possível e
    nada subiu, isso é uma frase, e uma frase que distingue medição de falta
    de dado.
    """
    from legis.estatistica import Tendencia
    from legis.sitio import bloco_tendencia

    html_ = bloco_tendencia(Tendencia(True, (), ("2026-05", "2026-06"), ()))
    assert "Nenhum tema cresceu" in html_
    assert "<tbody></tbody>" not in html_
    assert "aqui isto é medição" in html_.lower()


def test_tendencia_com_resultado_ainda_sai_em_tabela():
    """O conserto acima não pode ter apagado o caminho de sucesso."""
    from legis.estatistica import Tendencia
    from legis.sitio import bloco_tendencia

    html_ = bloco_tendencia(
        Tendencia(True, (), ("2026-05", "2026-06"), (("enchente", 2.0, 8.0),)))
    assert "enchente" in html_ and "<table" in html_


def test_denominador_da_tendencia_bate_com_a_tabela_de_sessoes(acervo, tmp_path):
    """A página dizia "1 de 1 sessões" abaixo de uma tabela com 2 linhas.

    A tendência da cidade filtrava pelo modelo de referência e a tabela não. O
    leitor via a contradição sem ter como saber de onde vinha.
    """
    raiz = tmp_path / "dist"
    r = construir(saida=raiz)
    for slug in r["cidades"]:
        texto = (raiz / slug / "numeros.html").read_text(encoding="utf-8")
        cad = Cadastro.carregar(RAIZ / "dados" / "cidades" / f"{slug}.yaml")
        n = len(carregar_sessoes(cad, slug, raiz=RAIZ / "dados"))
        for m in re.finditer(r"de (\d+) sessões", texto):
            assert int(m.group(1)) == n, (
                f"{slug}: falta de tendência fala em {m.group(1)} sessões, "
                f"a tabela lista {n}")


# ---------------------------------------------------------------------------
# Lacunas conhecidas, escritas como teste
# ---------------------------------------------------------------------------
# Estes testes afirmam o comportamento atual, que é a lacuna. Se alguém fechar
# uma delas, o teste quebra e obriga a trocá-lo por um que exija o bloqueio, em
# vez de a lacuna ficar descrita num texto que ninguém relê.


def test_lacuna_nome_so_em_comeco_de_frase_atravessa_o_gate(cad):
    """`_varrer` pula o índice 0 de cada frase, não só do trecho.

    Um nome que só aparece abrindo frase nunca é visto capitalizado "no meio",
    então `cap == 0` e ele passa por palavra comum. O ASR capitaliza o começo
    de cada segmento por padrão, o que torna o caminho largo.

    Não consertado: não pular o começo de frase derrubaria quase todo termo,
    porque toda palavra comum já começou uma frase.
    """
    textos = ["Quirelda pediu asfalto.", "Quirelda voltou ao assunto.",
              "Quirelda encerrou."]
    voc, d = vocabulario(cad, textos, minimo=2)
    assert "quirelda" not in d.por_maiuscula
    assert any(t.chave == "quirelda" for t in voc.termos), \
        "a lacuna foi fechada: troque este teste por um que exija o bloqueio"


def test_lacuna_trava_do_build_nao_dobra_acento(cad):
    """A trava casa a grafia do cadastro, e o ASR varia justamente nisso."""
    import unicodedata
    tira = lambda x: "".join(c for c in unicodedata.normalize("NFD", x) if not unicodedata.combining(c))  # noqa: E731
    alvo = next((v.nome_parlamentar for v in cad.vereadores
                 if any(c in v.nome_parlamentar for c in "áéíóúâêôãõç") and tira(v.nome_parlamentar) not in v.variacoes),
                None)
    if alvo is None:
        pytest.skip("cadastro sem nome acentuado cuja grafia sem acento falte nas variações")
    sem = tira(alvo)
    with pytest.raises(ErroSitio):
        verificar_sem_pessoa(f"<p>{alvo}</p>", [cad], "teste")
    verificar_sem_pessoa(f"<p>{sem}</p>", [cad], "teste")  # passa: é a lacuna


def test_nome_de_outra_cidade_e_bloqueado(cad):
    """Era o quarto caminho, e foi o único que valeu a pena fechar agora.

    A camada 1 era só do cadastro local, e um nome de parlamentar de outra Casa
    escrito em minúscula atravessava as três. O custo de fechar foi medido antes
    de ser aceito: ver `test_custo_do_bloqueio_cruzado`.

    O controle está no par: sem `outros` o termo passa, com `outros` ele cai. Se
    só o segundo caso fosse testado, o teste passaria mesmo que o parâmetro não
    fizesse nada.
    """
    goiania = Cadastro.carregar(RAIZ / "tests" / "cadastros" / "vila-exemplo.yaml")
    alvo = None
    for v in goiania.vereadores:
        toks = v.nome_parlamentar.lower().split()
        if len(toks) >= 2 and all(len(x) >= 4 for x in toks):
            alvo = toks[0]
            break
    assert alvo, "cadastro de Goiânia sem nome de dois tokens"
    textos = [f"o {alvo} disse isso" for _ in range(3)]

    voc_sem, _ = vocabulario(cad, textos, minimo=2)
    assert any(x.chave == alvo for x in voc_sem.termos), \
        "sem os outros cadastros o nome tinha de passar — senão o par não mede nada"

    voc_com, d = vocabulario(cad, textos, outros=[goiania], minimo=2)
    assert alvo in d.por_cadastro
    assert all(x.chave != alvo for x in voc_com.termos)


def test_o_build_passa_os_cadastros_das_outras_cidades(acervo, tmp_path):
    """Fechar a função não fecha nada se o gerador não usar o parâmetro."""
    from legis.cadastro import Cadastro as _C
    from legis.sitio import vocabularios_de

    raiz = tmp_path / "dist"
    r = construir(saida=raiz)
    if len(r["cidades"]) < 2:
        pytest.skip("build com uma cidade só não exercita o cruzamento")
    cads = {s: _C.carregar(RAIZ / "dados" / "cidades" / f"{s}.yaml") for s in r["cidades"]}
    for slug, c in cads.items():
        outros = [o for s, o in cads.items() if s != slug]
        alheios = set()
        for o in outros:
            alheios |= tokens_de_nomes(o)
        texto = (raiz / slug / "numeros.html").read_text(encoding="utf-8")
        for _, termo, _, _ in [x for x in _links_de_termo(raiz)
                               if x[3].startswith(slug)]:
            assert dobrar(termo) not in alheios, \
                f"{slug}: termo {termo!r} é nome de parlamentar de outra Casa"
        assert texto


def test_custo_do_bloqueio_cruzado(acervo, tmp_path):
    """Quanto o bloqueio cruzado custa em termo publicado. Hoje: zero.

    Não é decoração: uma lista maior derruba mais palavra comum, e com vinte
    cidades a união pode engolir o vocabulário. Este teste mede o custo a cada
    execução para que um aumento apareça: se algum dia derrubar termo, ele
    falha e a decisão é tomada com o número na mão, não por inércia.
    """
    from legis.cadastro import Cadastro as _C

    cads = {s: _C.carregar(RAIZ / "dados" / "cidades" / f"{s}.yaml")
            for s in ("itaperuna", "goiania")}
    perdidos = {}
    for slug, c in cads.items():
        ss = [s for s in carregar_sessoes(c, slug, raiz=RAIZ / "dados")
              if s.modelo == MODELO_PUBLICAVEL]
        if not ss:
            continue
        textos = [t for s in ss for t in textos_de(s)]
        sozinho, _ = vocabulario(c, textos)
        outros = [o for s, o in cads.items() if s != slug]
        alheios = set()
        for o in outros:
            alheios |= tokens_de_nomes(o)
        perdidos[slug] = sorted({x.chave for x in sozinho.termos} & alheios)
    assert perdidos, "sem cidade nenhuma o custo não foi medido"
    assert all(not v for v in perdidos.values()), \
        f"o bloqueio cruzado passou a custar termo publicado: {perdidos}"


def test_a_pagina_avisa_que_o_filtro_nao_alcanca_tudo(tmp_path, sessoes):
    """O leitor não pode ser levado a achar que o filtro cobre tudo."""
    raiz = tmp_path / "dist"
    construir(saida=raiz, apenas=[SLUG], **_FONTE)
    texto = (raiz / SLUG / "numeros.html").read_text(encoding="utf-8")
    assert "três caminhos conhecidos continuam abertos" in texto
    assert "contato.html" in texto


# --- clipe de áudio: evidência embaixo do trecho que ela prova --------------
#
# O clipe entra em bloco publicável e só nele. Os testes abaixo cobrem os dois
# lados: que ele aparece onde há nome, e que a trava de atribuição continua
# reprovando bloco fraco, porque um elemento novo dentro de `article.fala` é
# exatamente o tipo de mudança que já quebrou a varredura uma vez
# (ver o comentário de `_BLOCO_FALA`).

from types import SimpleNamespace  # noqa: E402

from legis.clipes import Clipe as _Clipe  # noqa: E402
from legis.procedencia import Atribuicao  # noqa: E402
from legis.sitio import bloco_evidencia, bloco_turno  # noqa: E402


def _clipe(tmp_path: Path, inicio=967.08, fim=984.8, anuncio=True) -> _Clipe:
    p = tmp_path / "VID-967080-984800.m4a"
    p.write_bytes(b"\x00")          # o conteúdo não importa para o HTML
    return _Clipe(p, inicio, fim, anuncio)


def _sessao_minima():
    """`bloco_turno` só consulta `url_video`; o resto não entra no bloco."""
    return SimpleNamespace(url_video="https://youtu.be/VID")


def test_clipe_aparece_no_bloco_com_nome(cad, tmp_path):
    bloco = [Atribuicao(973.0, 984.1, "Bom dia a todos.", "ritual",
                        falante=ID, ancora_s=967.08)]
    s = _sessao_minima()
    html = bloco_turno(s, bloco, cad, 2,
                       clipe=_clipe(tmp_path), pediu_clipe=True)
    assert "<audio" in html
    assert 'src="../clipe/VID-967080-984800.m4a"' in html
    assert 'preload="none"' in html, "não baixar todos os clipes ao abrir"
    verificar_pagina(f'<section class="transcricao">{html}</section>',
                     cad, "teste")


def test_bloco_fraco_nao_recebe_clipe_nem_quando_um_e_passado(cad, tmp_path):
    """A regra não depende do chamador acertar: o bloco fraco recusa.

    Controle positivo da trava: se algum dia o `<audio>` escapar para bloco
    `propagado`, este teste quebra antes de o site publicar.
    """
    bloco = [Atribuicao(973.0, 984.1, "Bom dia a todos.", "propagado",
                        suposicao=ID)]
    s = _sessao_minima()
    html = bloco_turno(s, bloco, cad, 2,
                       clipe=_clipe(tmp_path), pediu_clipe=True)
    assert "<audio" not in html
    verificar_pagina(f'<section class="transcricao">{html}</section>',
                     cad, "teste")


def test_clipe_sem_anuncio_diz_que_nao_prova_o_nome(tmp_path):
    """Clipe que não pega o anúncio não prova nome, e a página escreve isso."""
    html = bloco_evidencia(_clipe(tmp_path, anuncio=False), True)
    assert "fora deste clipe" in html


def test_clipe_com_anuncio_diz_de_onde_comeca(tmp_path):
    html = bloco_evidencia(_clipe(tmp_path, anuncio=True), True)
    assert "começa no anúncio" in html
    assert "16:07" in html, "o segundo do anúncio, para conferir no vídeo"


def test_ausencia_de_clipe_e_dita_quando_foi_pedido(tmp_path):
    """Afirmação sem evidência aparece; não é silenciada."""
    assert "indisponível" in bloco_evidencia(None, pediu_clipe=True)


def test_clipe_desligado_nao_polui_a_pagina():
    """`clipes=False` é decisão, e não enche a página de aviso."""
    assert bloco_evidencia(None, pediu_clipe=False) == ""



# --- página de decisões: fonte documental, não atribuição de fala -----------
#
# Esta página é de outra natureza que a de sessão, e os testes aqui guardam
# justamente a diferença: ela pode nomear (é citação de ato oficial), mas não
# pode dizer menos do que o documento que cita, nem mostrar cargo como se
# fosse nome.

from legis.ordem_do_dia import Deliberacao as _Delib  # noqa: E402
from legis.sitio import (  # noqa: E402
    autor_visivel,
    carregar_decisoes,
    data_da_ata,
    pagina_decisoes,
)


def _delib(**kw) -> _Delib:
    base = dict(tipo="PROJETO DE LEI ORDINÁRIA", numero="292/2022",
                ementa="dá nome inventado a uma praça de teste", resultado="aprovado",
                autor_texto="", autor_id=None, autor_cargo="", fase=None,
                bruto="trecho da ata", autores=())
    base.update(kw)
    return _Delib(**base)


def test_cargo_sozinho_nunca_aparece_como_nome(cad_goiania):
    """"Vereadora" no lugar do nome parece um nome e engana.

    Ou se nomeia quem é, ou se diz que não se sabe.
    """
    d = _delib(autor_texto="", autor_cargo="Vereadora", autor_id=None)
    html = autor_visivel(d, cad_goiania)
    assert "autoria não identificada" in html
    assert ">Vereadora<" not in html


def test_nome_da_ata_fora_do_cadastro_e_reproduzido_e_marcado(cad_goiania):
    """Citar o documento é certo; fingir que resolvemos o nome não é."""
    d = _delib(autor_texto="DANIELA DO EXEMPLO", autor_id=None,
               autores=(("DANIELA DO EXEMPLO", None),))
    html = autor_visivel(d, cad_goiania)
    assert "DANIELA DO EXEMPLO" in html
    assert "como consta na ata" in html


def test_autor_orgao_aparece_como_orgao(cad_goiania):
    d = _delib(autor_cargo="PREFEITO", autor_texto="", autor_id=None)
    assert "PREFEITO" in autor_visivel(d, cad_goiania)


def test_data_da_ata_aceita_os_dois_formatos_do_acervo():
    assert data_da_ata("ata-da-44a-sessao-ordinaria-17-06-26.pdf") == "2026-06-17"
    assert data_da_ata("ata-da-4a-sessao-ordinaria-4-3-2026.pdf") == "2026-03-04"


def test_data_ilegivel_fica_vazia_em_vez_de_chutada():
    """Data errada num registro de decisão é pior que data ausente.

    Ninguém duvida de uma data que parece plausível.
    """
    assert data_da_ata("ata-sem-data.pdf") == ""
    assert data_da_ata("ata-da-1a-sessao-99-99-26.pdf") == ""


def test_pagina_declara_que_nao_vem_do_audio(cad_goiania):
    """O leitor precisa poder distinguir citação de documento de inferência."""
    html = pagina_decisoes(cad_goiania, "goiania", [])
    assert "não vem do áudio" in html
    assert "atas oficiais" in html


def test_pagina_de_decisoes_de_goiania_sai_com_deliberacoes(cad_goiania):
    """Fecha o caminho: PDFs do acervo -> página com itens e o trecho da ata."""
    decisoes = carregar_decisoes(cad_goiania, "goiania")
    if not decisoes:
        pytest.skip("acervo de atas não está presente")
    html = pagina_decisoes(cad_goiania, "goiania", decisoes)
    assert "o que a ata diz" in html
    assert 'class="deliberacao"' in html



# --- a semana, e o relógio do próprio registro ------------------------------
#
# O teste que importa mais aqui é o do atraso, nos dois sentidos. Em
# 29/09/2026 a ata mais recente do acervo era de 12/08, 48 dias, e nenhuma
# página dizia isso: o site construía bonito e parecia atual por omissão. Um
# aviso que nunca dispara não foi verificado, e um que dispara sempre é ruído.

import datetime as _dt  # noqa: E402

from legis.ordem_do_dia import LeituraDaAta as _Leitura  # noqa: E402
from legis.sitio import (  # noqa: E402
    SessaoDecidida,
    idade_do_registro,
    intervalo_da_semana,
    pagina_semana,
    semana_de,
)


def _sessao(data: str, quantos: int = 1) -> SessaoDecidida:
    leitura = _Leitura(arquivo=f"ata-{data}.pdf")
    for i in range(quantos):
        leitura.deliberacoes.append(_delib(numero=f"{i+1}/2026"))
    return SessaoDecidida(arquivo=f"ata-{data}.pdf", data=data,
                          numero=str(10 + quantos), leitura=leitura)


def test_semana_de_recusa_data_ruim_em_vez_de_chutar():
    assert semana_de("2026-08-12") == (2026, 33)
    assert semana_de("") is None
    assert semana_de("12/08/2026") is None
    assert semana_de("2026-99-99") is None


def test_intervalo_da_semana_fecha_segunda_a_domingo():
    ini, fim = intervalo_da_semana(2026, 33)
    assert ini.isoweekday() == 1 and fim.isoweekday() == 7
    assert (fim - ini).days == 6


def test_idade_do_registro_mede_da_ata_mais_recente():
    r = idade_do_registro(["2026-06-17", "2026-08-12", "2026-07-01"],
                          hoje=_dt.date(2026, 9, 29))
    assert r == ("2026-08-12", 48)


def test_idade_ignora_data_inutilizavel_mas_nao_inventa():
    assert idade_do_registro(["", "lixo"], hoje=_dt.date(2026, 9, 29)) is None


def test_controle_positivo_pagina_avisa_quando_o_registro_esta_atrasado(cad_goiania):
    """O aviso que faltava. 48 dias de defasagem tem de aparecer em destaque."""
    cidades = [("goiania", cad_goiania, [_sessao("2026-08-12", 2)])]
    html = _achatado(pagina_semana(cidades, hoje=_dt.date(2026, 9, 29)))
    assert "Registro atrasado" in html
    assert "48 dias" in html
    assert "não significa que nada foi decidido" in html


def test_controle_negativo_registro_em_dia_nao_avisa(cad_goiania):
    """Aviso que dispara sempre é ruído, e ruído a gente aprende a ignorar."""
    cidades = [("goiania", cad_goiania, [_sessao("2026-09-27", 2)])]
    html = pagina_semana(cidades, hoje=_dt.date(2026, 9, 29))
    assert "Registro atrasado" not in html
    assert "Ata mais recente" in html


def _achatado(html: str) -> str:
    """HTML com espaço em branco achatado.

    Asserção sobre frase não pode depender de onde a linha quebra no código
    fonte: foi assim que este teste falhou por um \\n no meio de "aprovada
    na sessão seguinte". O teste estava frágil, não a página.
    """
    import re
    return re.sub(r"\s+", " ", html)


def test_ausencia_de_ata_nunca_e_dita_como_ausencia_de_decisao(cad_goiania):
    """A ata é aprovada na sessão seguinte: semana vazia é procedimento."""
    html = _achatado(pagina_semana([("goiania", cad_goiania, [])],
                                   hoje=_dt.date(2026, 9, 29)))
    assert "ausência de <em>registro publicado</em>, não de atividade" in html
    assert "aprovada na sessão seguinte" in html
    assert "por procedimento" in html


def test_ata_sem_data_e_contada_e_dita_em_vez_de_sumir(cad_goiania):
    """Sumir com o item faria a página mentir por omissão."""
    cidades = [("goiania", cad_goiania, [_sessao("", 1), _sessao("2026-09-27", 1)])]
    html = _achatado(pagina_semana(cidades, hoje=_dt.date(2026, 9, 29)))
    assert "não revela a data" in html


def test_a_semana_nao_mostra_mais_do_que_cabe(cad_goiania):
    """Vinte semanas no acervo, oito na página, e o corte é pelas recentes."""
    sessoes = [_sessao(f"2026-{m:02d}-{d:02d}", 1)
               for m, d in [(5, 4), (5, 11), (5, 18), (5, 25), (6, 1), (6, 8),
                            (6, 15), (6, 22), (6, 29), (7, 6), (7, 13), (7, 20)]]
    html = pagina_semana([("goiania", cad_goiania, sessoes)],
                         hoje=_dt.date(2026, 7, 21))
    import re
    assert len(re.findall(r'<section class="semana"', html)) == 8
    assert "20/07" in html, "a semana mais recente tem de estar na página"
    assert "04/05" not in html, "as mais antigas saem, não as novas"
