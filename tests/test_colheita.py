"""Testes da colheita de atas: modo corrente, e teto que não mente.

O caminho de download não tinha teste porque dependia de rede. Aqui a rede é
falsa e o que se testa é a política: teto por execução, o que sobra contado, e
desafio anti-robô parando tudo em vez de insistir.

Por que isto importa: foi rajada que derrubou o acesso ao portal, 56
requisições seguidas fizeram ele servir reCAPTCHA no lugar do índice, e 49
arquivos de 4,7 KB entraram no disco parecendo dado. O teto é o conserto dessa
causa, e um teto sem teste é uma intenção.
"""

from __future__ import annotations

import io
from pathlib import Path

import pytest

from legis.gabarito import BloqueioDeCaptcha, baixar_atas

RAIZ = Path(__file__).resolve().parents[1]

def _pdf_de_uma_pagina() -> bytes:
    """PDF válido de verdade, gerado pelo pypdf.

    A primeira versão deste teste trazia um PDF escrito à mão, com assinatura
    certa e sem tabela xref. `_pdf_valido` o recusou: Corretamente, porque ele
    exige que o pypdf consiga abrir e contar páginas, e não só que os quatro
    primeiros bytes estejam certos. O teste acusou o teste.
    """
    from pypdf import PdfWriter

    w = PdfWriter()
    w.add_blank_page(width=200, height=200)
    buf = io.BytesIO()
    w.write(buf)
    return buf.getvalue()


PDF_MINIMO = _pdf_de_uma_pagina()

PAGINA_DE_DESAFIO = b"<html><head><title>reCAPTCHA</title></head></html>"

INDICE = b"""<html><body>
<a href="ata-da-90a-sessao-ordinaria-1-9-2026.pdf">90</a>
<a href="ata-da-91a-sessao-ordinaria-2-9-2026.pdf">91</a>
<a href="ata-da-92a-sessao-ordinaria-3-9-2026.pdf">92</a>
<a href="ata-da-93a-sessao-ordinaria-4-9-2026.pdf">93</a>
<a href="ata-da-94a-sessao-ordinaria-5-9-2026.pdf">94</a>
</body></html>"""


class _Resposta(io.BytesIO):
    """O mínimo que `urlopen` devolve e `baixar_atas` usa."""

    def __init__(self, corpo: bytes):
        super().__init__(corpo)
        self.headers = {}

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()
        return False


@pytest.fixture
def rede(monkeypatch, tmp_path):
    """Rede falsa + acervo em `tmp_path`. Devolve a lista de URLs pedidas."""
    import urllib.request

    from legis import armazenamento, gabarito

    pedidos: list[str] = []
    corpo_pdf = {"valor": PDF_MINIMO}

    def falso_urlopen(req, timeout=None):
        url = req.full_url if hasattr(req, "full_url") else str(req)
        pedidos.append(url)
        if url.endswith(".pdf"):
            return _Resposta(corpo_pdf["valor"])
        return _Resposta(INDICE)

    monkeypatch.setattr(urllib.request, "urlopen", falso_urlopen)
    # Sem espera: o teste mede política, não paciência.
    monkeypatch.setattr("time.sleep", lambda *_: None)
    # `Armazem.__init__` fixa a raiz no momento da chamada, e o default foi
    # avaliado na importação, então trocar `RAIZ_DADOS` depois não muda nada.
    # Trocar a classe que `baixar_atas` usa é o ponto de injeção que funciona.
    monkeypatch.setattr(
        gabarito, "Armazem",
        lambda cidade: armazenamento.Armazem(cidade, tmp_path))
    return pedidos, corpo_pdf


def test_teto_por_execucao_e_respeitado(rede):
    """Modo corrente: nunca rajada. Cinco atas no índice, teto de 2."""
    pedidos, _ = rede
    c = baixar_atas("goiania", 2026, pausa=0, limite=2)

    assert c["baixadas"] == 2
    assert c["restantes"] == 3, "o que sobrou tem de ser CONTADO"
    pdfs = [u for u in pedidos if u.endswith(".pdf")]
    assert len(pdfs) == 2, "o teto tem de cortar o PEDIDO, não só a contagem"


def test_o_que_sobra_nao_se_confunde_com_fim_da_fila(rede):
    """`restantes` existe para "parou no teto" não parecer "não havia mais"."""
    _, _ = rede
    c = baixar_atas("goiania", 2026, pausa=0, limite=5)
    assert c["baixadas"] == 5
    assert c["restantes"] == 0


def test_sem_teto_baixa_tudo(rede):
    c = baixar_atas("goiania", 2026, pausa=0, limite=None)
    assert c["baixadas"] == 5 and c["restantes"] == 0


def test_segunda_volta_nao_rebaixa_o_que_ja_existe(rede):
    """A fila drena entre noites; o que chegou não é pedido de novo."""
    pedidos, _ = rede
    baixar_atas("goiania", 2026, pausa=0, limite=2)
    n1 = len([u for u in pedidos if u.endswith(".pdf")])
    c2 = baixar_atas("goiania", 2026, pausa=0, limite=2)
    n2 = len([u for u in pedidos if u.endswith(".pdf")])

    assert c2["ja_tinha"] == 2
    assert c2["baixadas"] == 2
    assert n2 - n1 == 2, "não pode repetir pedido do que já está no disco"


def test_desafio_anti_robo_para_tudo_e_nao_insiste(rede):
    """Controle positivo: o desafio interrompe, não vira tentativa em loop.

    Insistir é o que derrubou o acesso. E contornar está fora de questão:
    o projeto fiscaliza órgão público e não burla o controle de acesso dele.
    """
    pedidos, corpo = rede
    corpo["valor"] = PAGINA_DE_DESAFIO

    with pytest.raises(BloqueioDeCaptcha, match="Não contorne"):
        baixar_atas("goiania", 2026, pausa=0, limite=4)

    pdfs = [u for u in pedidos if u.endswith(".pdf")]
    assert len(pdfs) == 1, \
        "parou no primeiro desafio; pedir o segundo seria insistir"


def test_pagina_de_desafio_nao_fica_no_disco_como_pdf(rede, tmp_path):
    """49 arquivos de 4,7 KB já entraram no acervo parecendo dado uma vez."""
    _, corpo = rede
    corpo["valor"] = PAGINA_DE_DESAFIO
    with pytest.raises(BloqueioDeCaptcha):
        baixar_atas("goiania", 2026, pausa=0, limite=4)

    achados = list((tmp_path / "goiania" / "atas").glob("*"))
    assert achados == [], f"lixo deixado no acervo: {achados}"
