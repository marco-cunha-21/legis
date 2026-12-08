"""Testes do clipe de áudio: evidência só onde há afirmação, e corte exato.

O clipe existe para auditar nome. Por isso dois invariantes têm teste próprio:
ele não é cortado para trecho sem nome (não há o que auditar, e o
armazenamento escalaria com o acervo em vez de com as afirmações), e ele
começa no anúncio, porque a evidência do nome está lá e não na fala.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from legis.clipes import (
    EXTENSAO,
    FOLGA_FIM_S,
    Clipe,
    ErroClipe,
    clipes_de_sessao,
    cortar,
    ffmpeg_disponivel,
    janela_do_turno,
    nome_do_arquivo,
)
from legis.procedencia import Atribuicao

precisa_ffmpeg = pytest.mark.skipif(
    not ffmpeg_disponivel(), reason="ffmpeg ausente neste ambiente")


def at(inicio: float, fim: float, proc: str = "ritual",
       falante: str | None = "tebapen-lomi",
       ancora: float | None = None) -> Atribuicao:
    return Atribuicao(inicio, fim, "texto qualquer", proc,
                      falante=falante, ancora_s=ancora)


# --- janela -----------------------------------------------------------------

def test_janela_comeca_na_ancora_porque_a_evidencia_do_nome_esta_la():
    """O anúncio é a prova; a fala do orador não prova nada sobre o nome."""
    bloco = [at(973.0, 978.0, ancora=967.08), at(978.0, 984.1)]
    ini, fim, pega = janela_do_turno(bloco)
    assert ini == pytest.approx(967.08)
    assert fim == pytest.approx(984.1 + FOLGA_FIM_S)
    assert pega is True


def test_sem_ancora_o_clipe_avisa_que_nao_carrega_a_evidencia():
    """Não inventa contexto: diz que a prova do nome ficou fora do arquivo."""
    bloco = [at(973.0, 984.1, ancora=None)]
    ini, fim, pega = janela_do_turno(bloco)
    assert ini == pytest.approx(973.0)
    assert pega is False


def test_ancora_depois_da_fala_nao_e_usada():
    """Âncora posterior à fala não pode puxar o início para frente."""
    bloco = [at(973.0, 984.1, ancora=980.0)]
    ini, _, pega = janela_do_turno(bloco)
    assert ini == pytest.approx(973.0)
    assert pega is False


def test_turno_longo_tem_teto_e_o_resto_fica_no_video():
    bloco = [at(100.0, 1000.0, ancora=95.0)]
    ini, fim, _ = janela_do_turno(bloco, max_s=180.0)
    assert ini == pytest.approx(95.0)
    assert fim - ini == pytest.approx(180.0)


def test_nome_do_arquivo_e_deterministico():
    """Reconstruir o site não pode re-cortar o que já existe."""
    a = nome_do_arquivo("AbC1xYz9Q0k", 967.08, 984.8)
    b = nome_do_arquivo("AbC1xYz9Q0k", 967.08, 984.8)
    assert a == b == f"AbC1xYz9Q0k-967080-984800{EXTENSAO}"


# --- corte ------------------------------------------------------------------

@pytest.fixture
def fonte(tmp_path: Path) -> Path:
    """30 s de tom gerados aqui, não depende de nenhum dado do repositório."""
    if not ffmpeg_disponivel():
        pytest.skip("ffmpeg ausente")
    p = tmp_path / "fonte.m4a"
    subprocess.run(
        ["ffmpeg", "-nostdin", "-v", "error", "-y", "-f", "lavfi",
         "-i", "sine=frequency=440:duration=30", "-ac", "1",
         "-c:a", "aac", str(p)],
        check=True, capture_output=True)
    return p


def duracao(p: Path) -> float:
    r = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=nw=1:nk=1", str(p)],
        capture_output=True, text=True, check=True)
    return float(r.stdout.strip())


@precisa_ffmpeg
def test_corte_tem_a_duracao_pedida(fonte: Path, tmp_path: Path):
    """Exatidão do corte é requisito, não detalhe: o arquivo é evidência.

    Controle positivo de `-accurate_seek`: sem ele o corte cai no keyframe
    anterior e a duração não bate.
    """
    saida = cortar(fonte, 10.0, 15.0, tmp_path / "c.m4a")
    assert saida.exists()
    assert duracao(saida) == pytest.approx(5.0, abs=0.25)


@precisa_ffmpeg
def test_corte_nao_refaz_o_que_existe(fonte: Path, tmp_path: Path):
    destino = tmp_path / "c.m4a"
    cortar(fonte, 10.0, 15.0, destino)
    antes = destino.stat().st_mtime_ns
    cortar(fonte, 10.0, 15.0, destino)
    assert destino.stat().st_mtime_ns == antes


@precisa_ffmpeg
def test_corte_nao_deixa_arquivo_pela_metade(fonte: Path, tmp_path: Path):
    """Meio-arquivo num diretório servido toca errado; ausência aparece."""
    destino = tmp_path / "c.m4a"
    cortar(fonte, 10.0, 15.0, destino)
    assert list(tmp_path.glob("*.parcial*")) == []


@precisa_ffmpeg
def test_corte_nao_leva_o_metadado_da_origem(tmp_path: Path):
    """O clipe é publicado: a descrição do vídeo de origem não pode ir junto.

    Controle positivo: a origem tem `comment` e `title`, e o ffprobe os lê nela.
    """
    fonte = tmp_path / "fonte.m4a"
    subprocess.run(
        ["ffmpeg", "-nostdin", "-v", "error", "-y", "-f", "lavfi",
         "-i", "sine=frequency=440:duration=30", "-ac", "1", "-c:a", "aac",
         "-metadata", "comment=https://exemplo.invalid/descricao",
         "-metadata", "title=titulo da origem", str(fonte)],
        check=True, capture_output=True)

    def tags(p: Path) -> str:
        return subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format_tags", "-of", "json", str(p)],
            capture_output=True, text=True, check=True).stdout

    assert "exemplo.invalid" in tags(fonte) and "titulo da origem" in tags(fonte)
    saida = cortar(fonte, 10.0, 15.0, tmp_path / "c.m4a")
    assert "exemplo.invalid" not in tags(saida)
    assert "titulo da origem" not in tags(saida)
    assert b"exemplo.invalid" not in saida.read_bytes()


@precisa_ffmpeg
def test_origem_ausente_e_erro_nao_resultado(tmp_path: Path):
    """Ferramenta ou insumo ausente é erro, não resultado negativo."""
    with pytest.raises(ErroClipe, match="original ausente"):
        cortar(tmp_path / "nao-existe.webm", 0.0, 5.0, tmp_path / "c.m4a")


@precisa_ffmpeg
def test_janela_invertida_e_erro(tmp_path: Path):
    with pytest.raises(ErroClipe, match="invertida|vazia"):
        cortar(tmp_path / "x.webm", 10.0, 10.0, tmp_path / "c.m4a")


# --- a regra de produto -----------------------------------------------------

@precisa_ffmpeg
def test_so_ha_clipe_onde_o_site_afirma_um_nome(fonte: Path, tmp_path: Path):
    """A regra central, e a razão de o custo escalar com afirmação.

    Controle positivo: o turno com nome produz clipe no mesmo teste em que os
    sem nome não produzem. Um teste que só visse os casos negativos passaria
    com uma função que nunca corta nada.
    """
    blocos = [
        [at(1.0, 3.0, "ritual", "tebapen-lomi", ancora=0.5)],
        [at(5.0, 8.0, "propagado", None)],
        [at(10.0, 13.0, "desconhecido", None)],
    ]
    saida = clipes_de_sessao(blocos, "VID", fonte, tmp_path / "clipes")

    assert list(saida) == [1], "só o turno com nome vira clipe"
    assert saida[1].comeca_no_anuncio is True
    assert saida[1].caminho.exists()
    assert len(list((tmp_path / "clipes").glob(f"*{EXTENSAO}"))) == 1


@precisa_ffmpeg
def test_chave_do_clipe_casa_com_a_ancora_do_html(fonte: Path, tmp_path: Path):
    """`bloco_turno` usa `id="t<int(inicio)>"`; o clipe usa a mesma chave."""
    blocos = [[at(12.7, 15.0, ancora=11.0)]]
    saida = clipes_de_sessao(blocos, "VID", fonte, tmp_path / "clipes")
    assert list(saida) == [12]
