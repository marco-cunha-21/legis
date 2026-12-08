"""Testes do lote e do regime histórico da ingestão.

O que se testa aqui é o que só apareceria depois de horas rodando, ou pior,
depois de derrubar o acesso: a cadeia de clientes insistindo contra um servidor
que pediu silêncio, a pausa zerada por um reinício, e o lote confundindo
"nenhum par confirmado" com "nada a fazer".

Nada aqui toca a rede nem carrega modelo.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from legis import ingestao, lote
from legis.armazenamento import ErroArmazenamento
from legis.gabarito import Pareamento
from legis.ingestao import BloqueioDeRede, e_bloqueio


# ---------------------------------------------------------------------------
# Classificação de falha: trocar de cliente vs. parar
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("stderr,esperado", [
    ("ERROR: HTTP Error 429: Too Many Requests", True),
    ("Sign in to confirm your age", True),
    ("solve the CAPTCHA to continue", True),
    ("Please sign in to view this video", True),
    ("ERROR: HTTP Error 403: Forbidden", False),
    ("Unable to recognize tab", False),
    ("", False),
])
def test_e_bloqueio_separa_parar_de_tentar_outro_cliente(stderr, esperado):
    assert bool(e_bloqueio(stderr)) is esperado


class _Resultado:
    def __init__(self, returncode: int, stdout: str = "", stderr: str = ""):
        self.returncode, self.stdout, self.stderr = returncode, stdout, stderr


def test_bloqueio_duro_aborta_a_cadeia_no_primeiro_cliente(monkeypatch):
    """429 no primeiro cliente não deve virar mais cinco requisições.

    A cadeia de clientes existe porque o cliente do yt-dlp que consegue baixar
    muda sem aviso, e por isso cliente é configuração. Ela não existe para
    insistir depois que o servidor pediu para parar: isso seria rajada.
    """
    chamadas = []

    def falso_run(cmd, **kw):
        chamadas.append(cmd)
        return _Resultado(1, stderr="ERROR: HTTP Error 429: Too Many Requests")

    monkeypatch.setattr(subprocess, "run", falso_run)
    monkeypatch.setattr(ingestao, "_exigir", lambda _: "yt-dlp")

    with pytest.raises(BloqueioDeRede, match="limite de taxa"):
        ingestao._yt_dlp(["--dump-json", "http://x"])
    assert len(chamadas) == 1, "tentou outro cliente depois de um 429"


def test_verificacao_de_robo_tenta_os_outros_clientes_e_depois_para(monkeypatch):
    """Robô num cliente é rotina; robô em todos é bloqueio."""
    chamadas = []

    def falso_run(cmd, **kw):
        chamadas.append(cmd)
        return _Resultado(1, stderr="Sign in to confirm you're not a bot")

    monkeypatch.setattr(subprocess, "run", falso_run)
    monkeypatch.setattr(ingestao, "_exigir", lambda _: "yt-dlp")

    with pytest.raises(BloqueioDeRede, match="verificação de robô"):
        ingestao._yt_dlp(["--dump-json", "http://x"])
    assert len(chamadas) > 1, "deveria ter tentado a cadeia inteira antes de parar"


def test_falha_comum_nao_vira_bloqueio(monkeypatch):
    monkeypatch.setattr(subprocess, "run",
                        lambda cmd, **kw: _Resultado(1, stderr="Unable to recognize tab"))
    monkeypatch.setattr(ingestao, "_exigir", lambda _: "yt-dlp")
    with pytest.raises(ErroArmazenamento) as ei:
        ingestao._yt_dlp(["--dump-json", "http://x"])
    assert not isinstance(ei.value, BloqueioDeRede)


# ---------------------------------------------------------------------------
# Ritmo: a pausa vive em disco para sobreviver a reinício
# ---------------------------------------------------------------------------

def test_pausa_sobrevive_a_reinicio_do_processo(tmp_path, monkeypatch):
    """Marca em disco, não em memória: matar o lote e recomeçar não pode
    zerar o relógio e virar rajada."""
    monkeypatch.chdir(tmp_path)
    (tmp_path / "dados" / "cidades").mkdir(parents=True)
    (tmp_path / "dados" / "cidades" / "x.yaml").write_text(
        Path(__file__).resolve().parents[1].joinpath(
            "dados", "cidades", "goiania.yaml").read_text(encoding="utf-8"),
        encoding="utf-8")

    dormiu = []
    monkeypatch.setattr(ingestao.time, "sleep", lambda s: dormiu.append(s))
    # Relógio parado. Com o relógio real, o tempo que passa entre as duas
    # chamadas entra na conta: no ciclo de 15/10/2026 passaram 23,6 s ali
    # (dormiu 96,4 s em vez de ~120): máquina parada, não defeito do código:
    # e a suíte vermelha derrubou a volta inteira.
    monkeypatch.setattr(ingestao.time, "time", lambda: 1_000_000.0)

    ingestao.marcar_download("x")
    assert ingestao.caminho_ritmo("x").exists()

    ingestao.esperar_a_vez("x", pausa_s=120.0)
    assert dormiu == [120.0], (
        "deveria dormir quase a pausa inteira logo após um download")


def test_pausa_nao_dorme_quando_ja_passou_tempo(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "dados" / "cidades").mkdir(parents=True)
    (tmp_path / "dados" / "cidades" / "x.yaml").write_text(
        Path(__file__).resolve().parents[1].joinpath(
            "dados", "cidades", "goiania.yaml").read_text(encoding="utf-8"),
        encoding="utf-8")
    caminho = ingestao.caminho_ritmo("x")
    caminho.parent.mkdir(parents=True, exist_ok=True)
    caminho.write_text(json.dumps({"monotonic_wall": 0.0, "em": "antigo"}))

    dormiu = []
    monkeypatch.setattr(ingestao.time, "sleep", lambda s: dormiu.append(s))
    assert ingestao.esperar_a_vez("x", pausa_s=10.0) == 0.0
    assert not dormiu


# ---------------------------------------------------------------------------
# Seleção de alvos
# ---------------------------------------------------------------------------

def _par(numero: int, vid: str, confirmado: bool = False,
         suspeito: bool = False) -> Pareamento:
    return Pareamento(numero=numero, data_ata="2026-05-20",
                      arquivo=f"atas/ata-{numero}.pdf", lida_em=vid,
                      data_video="2026-05-21", dias_ate_leitura=1,
                      suspeito=suspeito, confirmado=confirmado)


def test_alvos_ignora_par_sem_video(monkeypatch):
    monkeypatch.setattr(lote, "carregar_pareamento", lambda c: [
        _par(1, "A"), Pareamento(numero=2, data_ata="2026-05-21",
                                 arquivo="atas/ata-2.pdf", lida_em=None),
    ])
    assert [p.numero for p in lote.alvos("x")] == [1]


def test_alvos_so_confirmados_hoje_devolve_vazio(monkeypatch):
    """Nenhum par de Goiânia está `confirmado: true`. Ligar o filtro produz
    lote vazio, e isso precisa ser dito, não tratado como 'nada a fazer'."""
    monkeypatch.setattr(lote, "carregar_pareamento", lambda c: [
        _par(1, "A"), _par(2, "B")])
    assert lote.alvos("x", so_confirmados=True) == []
    assert len(lote.alvos("x", so_confirmados=False)) == 2


def test_alvos_pode_excluir_suspeitos(monkeypatch):
    monkeypatch.setattr(lote, "carregar_pareamento", lambda c: [
        _par(1, "A"), _par(2, "B", suspeito=True)])
    assert [p.numero for p in lote.alvos("x", incluir_suspeitos=False)] == [1]


def test_lote_com_fila_vazia_avisa_em_vez_de_fingir_sucesso(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "dados" / "x").mkdir(parents=True)
    monkeypatch.setattr(lote, "alvos", lambda *a, **k: [])
    estado = lote.rodar_lote("x", so_confirmados=True)
    assert "confirmado: true" in estado["ultimo_aviso"]


# ---------------------------------------------------------------------------
# Retomabilidade: o que já existe não é refeito
# ---------------------------------------------------------------------------

def test_falta_fazer_lista_o_que_falta(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    d = tmp_path / "dados" / "x" / "transcricoes"
    d.mkdir(parents=True)
    monkeypatch.setattr(lote, "ja_baixado", lambda c, v: True)

    par = _par(7, "VID")
    assert lote.falta_fazer("x", par, ["hotwords", "semprompt"], 2700.0,
                            "large-v3") == ["asr:hotwords", "asr:semprompt"]

    (d / "VID_large-v3_0-2700_hotwords.json").write_text("{}")
    assert lote.falta_fazer("x", par, ["hotwords", "semprompt"], 2700.0,
                            "large-v3") == ["asr:semprompt"]

    (d / "VID_large-v3_0-2700_semprompt.json").write_text("{}")
    assert lote.falta_fazer("x", par, ["hotwords", "semprompt"], 2700.0,
                            "large-v3") == []


def test_falta_fazer_inclui_download_quando_falta_audio(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "dados" / "x" / "transcricoes").mkdir(parents=True)
    monkeypatch.setattr(lote, "ja_baixado", lambda c, v: False)
    falta = lote.falta_fazer("x", _par(7, "VID"), ["hotwords"], 2700.0,
                             "large-v3")
    assert falta[0] == "baixar"


# ---------------------------------------------------------------------------
# A guarda que faltava: sem ata legível não há o que colher
# ---------------------------------------------------------------------------

def _cidade_com_ata(tmp_path, conteudo: bytes) -> None:
    raiz = tmp_path / "dados" / "x" / "atas"
    raiz.mkdir(parents=True, exist_ok=True)
    (raiz / "ata-1.pdf").write_bytes(conteudo)


def test_ata_ilegivel_e_recusada_antes_do_asr(tmp_path, monkeypatch):
    """O oráculo do lote é a ata. Sem PDF que abra, transcrever a sessão gasta
    horas de CPU para colher zero, e o resultado é um relatório que não anda,
    sem erro nenhum. Em 2026-08-17, 36 dos 44 arquivos em `atas/` eram páginas de
    desafio anti-robô com extensão `.pdf`, versionadas como se fossem dado.
    """
    monkeypatch.chdir(tmp_path)
    _cidade_com_ata(tmp_path, b"<html>\n<script>function SHA1(msg){}</script>")
    par = Pareamento(numero=1, data_ata="2026-05-20", arquivo="atas/ata-1.pdf",
                     lida_em="V1", data_video="2026-05-21")
    assert lote.ata_legivel("x", par) is False


def test_ata_ausente_e_recusada(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "dados" / "x" / "atas").mkdir(parents=True)
    par = Pareamento(numero=1, data_ata="2026-05-20",
                     arquivo="atas/nao-existe.pdf", lida_em="V1")
    assert lote.ata_legivel("x", par) is False


def test_lote_para_quando_nenhuma_ata_abre(tmp_path, monkeypatch):
    """Recusar precisa ser explícito: 'fila vazia' e 'oráculo inexistente' são
    estados diferentes e pedem ações diferentes."""
    monkeypatch.chdir(tmp_path)
    (tmp_path / "dados" / "x").mkdir(parents=True)
    (tmp_path / "dados" / "cidades").mkdir(parents=True)
    (tmp_path / "dados" / "cidades" / "x.yaml").write_text(
        Path(__file__).resolve().parents[1].joinpath(
            "dados", "cidades", "goiania.yaml").read_text(encoding="utf-8"),
        encoding="utf-8")
    monkeypatch.setattr(lote, "alvos", lambda *a, **k: [_par(1, "V1")])
    monkeypatch.setattr(lote, "ata_legivel", lambda c, p: False)

    estado = lote.rodar_lote("x")
    assert "oráculo" in estado["ultimo_aviso"]
    assert estado["sem_ata_legivel"] == [1]


def test_estado_final_diz_falhou_quando_nada_foi_processado(tmp_path, monkeypatch,
                                                            capsys):
    """A última linha do log tem de ser veredito, não "terminou".

    O lote de 2026-08-20 tentou 21 sessões, falhou nas 21 por bloqueio do
    YouTube, imprimiu o acumulado de 1 sessão e encerrou. Quem leu entendeu que
    tinha dado certo. Um lote que falha em tudo também termina.
    """
    monkeypatch.chdir(tmp_path)
    (tmp_path / "dados" / "x").mkdir(parents=True)
    (tmp_path / "dados" / "cidades").mkdir(parents=True)
    (tmp_path / "dados" / "cidades" / "x.yaml").write_text(
        Path(__file__).resolve().parents[1].joinpath(
            "dados", "cidades", "goiania.yaml").read_text(encoding="utf-8"),
        encoding="utf-8")
    monkeypatch.setattr(lote, "alvos", lambda *a, **k: [_par(1, "V1")])
    monkeypatch.setattr(lote, "ata_legivel", lambda c, p: True)
    monkeypatch.setattr(lote, "falta_fazer", lambda *a, **k: ["baixar"])
    monkeypatch.setattr(lote, "relatar", lambda *a, **k: None)

    def explode(*a, **k):
        raise ErroArmazenamento("HTTP Error 403: Forbidden")
    monkeypatch.setattr(lote, "processar", explode)

    estado = lote.rodar_lote("x")
    saida = capsys.readouterr().out
    assert estado["resultado"] == "FALHOU"
    assert "FALHOU" in saida
    assert "403" in saida, "o motivo tem de aparecer, não só o veredito"
    assert "NÃO inclui" in saida


# ---------------------------------------------------------------------------
# 403 na mídia: o bloqueio que o detector não reconheceu
# ---------------------------------------------------------------------------

# Saída real do yt-dlp em 2026-08-20, copiada de lote.log. Não é string
# sintética: é o que o alvo respondeu no dia em que o lote tentou 21 sessões e
# falhou nas 21 sem nunca levantar BloqueioDeRede.
STDERR_403_REAL = (
    'WARNING: [youtube] Preferring "pt" translated fields. Note that some '
    'metadata extraction may fail or be incorrect.\n'
    'ERROR: unable to download video data: HTTP Error 403: Forbidden\n'
)


def test_reconhece_o_403_real_daquele_dia():
    """Caso positivo do detector, com a saída que o alvo produziu de verdade."""
    assert ingestao.e_403_apos_listagem(STDERR_403_REAL) is True
    # 403 em outro estágio não é a mesma coisa: aqui a listagem não funcionou
    assert ingestao.e_403_apos_listagem("ERROR: HTTP Error 403: Forbidden") is False
    assert ingestao.e_403_apos_listagem("Unable to recognize tab") is False


def test_403_em_todos_os_clientes_e_bloqueio(monkeypatch):
    """O que o lote de 20/08/2026 deveria ter feito e não fez.

    Todos os seis clientes listaram os formatos e foram barrados na mídia. Isso
    caía em sintomas como falha comum, então o lote seguia para o próximo vídeo
    21 vezes, pedindo a mesma coisa a quem já tinha recusado seis vezes.
    """
    chamadas = []

    def falso_run(cmd, **kw):
        chamadas.append(cmd)
        return _Resultado(1, stderr=STDERR_403_REAL)

    monkeypatch.setattr(subprocess, "run", falso_run)
    monkeypatch.setattr(ingestao, "_exigir", lambda _: "yt-dlp")

    with pytest.raises(BloqueioDeRede, match="acesso à mídia fechado"):
        ingestao._yt_dlp(["-f", "bestaudio", "http://x"],
                         cfg=type("C", (), {"clientes": ["mweb", "tv", "ios"],
                                            "idioma": "pt"})())
    assert len(chamadas) == 3, "a cadeia inteira deve ser tentada antes de concluir"


def test_403_em_um_cliente_nao_e_bloqueio_se_outro_funciona(monkeypatch):
    """O contra-exemplo, também real: em 20/08/2026 o `mweb` deu este mesmo 403
    e o `tv` baixou o vídeo inteiro em seguida.

    Por isso a decisão fica no fim da cadeia. Abortar na primeira ocorrência
    quebraria um caminho que funciona, e a troca de cliente tem este caso
    positivo real.
    """
    saidas = [_Resultado(1, stderr=STDERR_403_REAL), _Resultado(0, stdout="ok")]

    def falso_run(cmd, **kw):
        return saidas.pop(0)

    monkeypatch.setattr(subprocess, "run", falso_run)
    monkeypatch.setattr(ingestao, "_exigir", lambda _: "yt-dlp")

    assert ingestao._yt_dlp(["-f", "bestaudio", "http://x"],
                            cfg=type("C", (), {"clientes": ["mweb", "tv"],
                                               "idioma": "pt"})()) == "ok"


def test_403_parcial_sem_sucesso_nao_vira_bloqueio(monkeypatch):
    """Um cliente com 403 e outro com falha diferente: não é o padrão do
    bloqueio, e chamar de bloqueio esconderia a causa real."""
    saidas = [_Resultado(1, stderr=STDERR_403_REAL),
              _Resultado(1, stderr="ERROR: Unable to recognize tab")]

    monkeypatch.setattr(subprocess, "run", lambda cmd, **kw: saidas.pop(0))
    monkeypatch.setattr(ingestao, "_exigir", lambda _: "yt-dlp")

    with pytest.raises(ErroArmazenamento) as ei:
        ingestao._yt_dlp(["http://x"],
                         cfg=type("C", (), {"clientes": ["mweb", "tv"],
                                            "idioma": "pt"})())
    assert not isinstance(ei.value, BloqueioDeRede)
