"""Teste de fumaça da ingestão, que exige rede e FAZ REQUISIÇÕES AO YOUTUBE (pelo yt-dlp).

Só roda com LEGIS_TESTE_YOUTUBE=1 e `pytest -m rede`; sem a variável, pula, mesmo com o addopts anulado.

Três descobertas empíricas sustentam a ingestão, e todas são sobre um alvo
que muda sem aviso:

1. as sessões estão em `/streams`, não em `/videos`;
2. o título vem traduzido se o idioma não for fixado;
3. o cliente que consegue baixar muda: em 2026-08-17, `tv` funcionou de
   manhã e à tarde só `mweb` passava pela verificação de robô.

Quando isto quebrar, a mensagem tem de dizer qual das três caiu. Descobrir
isso de novo do zero, daqui a três meses, sobre código que ninguém lembra por
que está escrito assim, é a tarde perdida que este arquivo existe para evitar.

Fica fora da suíte padrão (`addopts = -m 'not rede'`): a suíte não pode
depender do alvo que ela vigia.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess

import pytest

from legis.armazenamento import _exigir
from legis.cadastro import Cadastro
from legis.ingestao import diagnostico

if os.environ.get("LEGIS_TESTE_YOUTUBE") != "1":
    pytest.skip("faz requisição ao YouTube: rode com LEGIS_TESTE_YOUTUBE=1", allow_module_level=True)

pytestmark = [
    pytest.mark.rede,
    pytest.mark.skipif(not shutil.which("yt-dlp"), reason="yt-dlp não instalado"),
]

CIDADE = "goiania"
# Vídeo estável do canal: sessão plenária já encerrada, não é transmissão ao
# vivo e não sai do ar por reorganização de playlist.
VIDEO = "QwE_7rTy0Ui"
TITULO_ESPERADO = "Sessão Plenária"


@pytest.fixture(scope="module")
def cfg():
    return Cadastro.carregar(f"dados/cidades/{CIDADE}.yaml").config.ingestao


def _tentar(cliente: str, idioma: str, url: str, extra: list[str]) -> tuple[bool, str]:
    r = subprocess.run(
        [_exigir("yt-dlp"), "--no-progress", "--socket-timeout", "30",
         "--extractor-args", f"youtube:lang={idioma};youtube:player_client={cliente}",
         *extra, url],
        capture_output=True, text=True)
    return r.returncode == 0, (r.stdout if r.returncode == 0 else r.stderr)


def test_hipotese_1_as_sessoes_estao_em_streams(cfg):
    """`/videos` do canal não tem uma sessão sequer: são transmissões."""
    assert "streams" in cfg.abas_canal, "o cadastro parou de varrer /streams"
    base = Cadastro.carregar(f"dados/cidades/{CIDADE}.yaml").config.canal_youtube.rstrip("/")
    erros = []
    for cliente in cfg.clientes:
        ok, saida = _tentar(cliente, cfg.idioma, f"{base}/streams",
                            ["--flat-playlist", "--dump-json", "--playlist-end", "5"])
        if ok:
            itens = [json.loads(l) for l in saida.splitlines() if l.startswith("{")]
            assert itens, (
                "HIPÓTESE 1 QUEBROU: /streams respondeu mas veio vazio. "
                "As sessões podem ter migrado de aba — confira o canal e "
                "ajuste `ingestao.abas_canal` no YAML da cidade."
            )
            return
        erros.append(f"{cliente}: {diagnostico(saida)}")
    pytest.fail(
        "HIPÓTESE 1/3 QUEBROU: nenhum cliente listou /streams.\n" + "\n".join(erros)
        + "\nSe o diagnóstico for 'verificação de robô', é a hipótese 3 "
          "(cliente); reordene `ingestao.clientes`. Se for 'aba inexistente', "
          "é a hipótese 1."
    )


def test_hipotese_2_o_titulo_volta_em_portugues(cfg):
    """Sem fixar o idioma, a mesma sessão aparece como 'Plenary Session'."""
    url = f"https://www.youtube.com/watch?v={VIDEO}"
    for cliente in cfg.clientes:
        ok, saida = _tentar(cliente, cfg.idioma, url,
                            ["--skip-download", "--print", "%(title)s"])
        if not ok:
            continue
        titulo = saida.strip()
        assert TITULO_ESPERADO in titulo, (
            f"HIPÓTESE 2 QUEBROU: título voltou {titulo!r}, esperava conter "
            f"{TITULO_ESPERADO!r}. O YouTube localiza o título pelo "
            f"Accept-Language; confira `ingestao.idioma` (hoje {cfg.idioma!r}; "
            "o código aceito é 'pt', não 'pt-BR')."
        )
        return
    pytest.skip("nenhum cliente respondeu; ver o teste da hipótese 3")


def test_hipotese_3_algum_cliente_consegue_baixar(cfg, tmp_path):
    """Baixa 10 s de áudio de verdade. Listar formato não prova que baixa:
    o cliente `web` listava e devolvia 403 na hora de puxar os bytes."""
    _exigir("ffmpeg")   # --download-sections precisa dele
    url = f"https://www.youtube.com/watch?v={VIDEO}"
    erros = []
    for cliente in cfg.clientes:
        ok, saida = _tentar(cliente, cfg.idioma, url, [
            "-f", "bestaudio", "--no-playlist",
            "--download-sections", "*0-10",
            "-o", str(tmp_path / "amostra.%(ext)s"),
        ])
        if ok and any(tmp_path.iterdir()):
            if cliente != cfg.clientes[0]:
                pytest.fail(
                    f"HIPÓTESE 3 MUDOU: o primeiro cliente ({cfg.clientes[0]!r}) "
                    f"não baixa mais; {cliente!r} baixa. Reordene "
                    f"`ingestao.clientes` no YAML da cidade para começar por "
                    f"{cliente!r} — sem isso toda ingestão paga a tentativa perdida."
                )
            return
        erros.append(f"{cliente}: {diagnostico(saida)}")
    pytest.fail(
        "HIPÓTESE 3 QUEBROU: nenhum cliente de "
        f"{cfg.clientes} baixou.\n" + "\n".join(erros)
        + "\nSe todos disserem 'verificação de robô', pode ser limite de taxa "
          "deste IP (esperar) ou mudança do YouTube (atualizar yt-dlp e testar "
          "clientes novos)."
    )


def test_diagnostico_reconhece_os_sintomas_conhecidos():
    """Não precisa de rede: garante que a mensagem de erro sabe nomear o que
    já aconteceu pelo menos uma vez."""
    assert "robô" in diagnostico("ERROR: Faça login para confirmar que você não é um bot")
    assert "barrado" in diagnostico("ERROR: unable to download: HTTP Error 403: Forbidden")
    assert "idioma" in diagnostico("Unsupported language code: pt-BR")
    assert diagnostico("algo totalmente novo") == "causa não reconhecida"
