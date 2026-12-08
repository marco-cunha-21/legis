"""Testes da diarização aberta que valem sem nenhum modelo baixado.

O codificador entra por protocolo, então aqui ele é falso e determinístico.
Estes testes perguntam se o encanamento preserva as regras da Fase 4. Saber se
o Resemblyzer é bom é medição, e fica em `pesquisa/scripts/medir_diarizacao_aberta.py`.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from tests import cadastro_gerado as G
from legis.cadastro import Cadastro
from legis.diarizacao import TurnoDeVoz, nomear_clusters, atribuir_por_voz
from legis.diarizacao_aberta import (
    TAXA,
    ErroDiarizacao,
    agrupar,
    calibrar_limiar_eer,
    carregar_audio,
    diarizar_aberto,
    turnos,
    vetores_por_segmento,
)

RAIZ = Path(__file__).resolve().parents[1]
DATA = "2026-05-28"
_PORTO = G.carregar("porto-exemplo")
_U = G.unicos(_PORTO)
(NOME, ID), (NOME2, ID2), (NOME3, _), (NOME4, _), (NOME5, ID5) = [(v.nome_parlamentar, v.id) for v in _U[:5]]


@pytest.fixture(scope="module")
def cad() -> Cadastro:
    return Cadastro.carregar(RAIZ / "tests" / "cadastros" / "porto-exemplo.yaml")


def segs(*textos, passo: float = 5.0):
    return [{"inicio": i * passo, "fim": (i + 1) * passo, "texto": t}
            for i, t in enumerate(textos)]


class CodificadorPorTom:
    """Vetor = direção determinada pela frequência dominante do trecho.

    Dois trechos com o mesmo tom saem com o mesmo vetor; tons diferentes,
    vetores ortogonais. É uma "voz" de mentira com a única propriedade que o
    encanamento precisa: mesma fonte, mesmo vetor.
    """

    def __init__(self, tons):
        self.tons = list(tons)

    def embed_utterance(self, wav):
        espectro = np.abs(np.fft.rfft(wav))
        f = np.argmax(espectro) * TAXA / len(wav)
        k = int(np.argmin([abs(f - t) for t in self.tons]))
        v = np.zeros(len(self.tons))
        v[k] = 1.0
        return v


def tom(freq, dur):
    t = np.arange(int(dur * TAXA)) / TAXA
    return (0.1 * np.sin(2 * np.pi * freq * t)).astype(np.float32)


# ---------------------------------------------------------------------------
# fusão: o detalhe que decide se a regra 1 sobrevive
# ---------------------------------------------------------------------------

def test_segmentos_consecutivos_da_mesma_voz_viram_um_turno():
    s = segs("a", "b", "c", "d")
    t = turnos(s, ["VOZ_00", "VOZ_00", "VOZ_01", "VOZ_01"])
    assert [(x.inicio, x.fim, x.cluster) for x in t] == [
        (0.0, 10.0, "VOZ_00"), (10.0, 20.0, "VOZ_01")]


def test_turno_cobre_a_pausa_ate_o_proximo_turno():
    s = [{"inicio": 0, "fim": 4, "texto": "a"},
         {"inicio": 7, "fim": 9, "texto": "b"}]
    t = turnos(s, ["VOZ_00", "VOZ_01"])
    assert t[0].fim == 7.0, "pausa entre turnos pertence ao turno anterior"


def test_regra_1_sobrevive_a_diarizacao_aberta(cad):
    """Leitor recita o ritual e continua: não pode nomear ninguém."""
    s = segs(f"Concedeu a palavra ao vereador {NOME}.",
             "E em seguida passou-se à ordem do dia.",
             "Fim da cena de teste.")
    vozes = turnos(s, ["VOZ_00"] * 3)
    nom, nao_ev = nomear_clusters(cad, vozes, s, DATA)
    assert nom == {}
    assert len(nao_ev) == 1


def test_mutacao_sem_fusao_a_regra_1_quebra(cad):
    """Prova de que a fusão é o que sustenta a regra 1.

    Um turno por segmento, mesmo rótulo: o segmento seguinte ao ritual
    "começa" dentro da janela e é tomado como troca de voz. O leitor é
    batizado com o nome que ele apenas recitou: tipo 1. Se este teste
    deixar de falhar do jeito esperado, a fusão deixou de ser necessária e o
    cabeçalho do módulo precisa ser revisto.
    """
    s = segs(f"Concedeu a palavra ao vereador {NOME}.",
             "E em seguida passou-se à ordem do dia.")
    sem_fusao = [TurnoDeVoz(0, 5, "VOZ_00"), TurnoDeVoz(5, 10, "VOZ_00")]
    nom, _ = nomear_clusters(cad, sem_fusao, s, DATA)
    assert "VOZ_00" in nom, "sem fusão o leitor É nomeado — o defeito existe"
    a = atribuir_por_voz(cad, sem_fusao, s, DATA)
    assert a[0].falante == ID, (
        "o próprio anúncio sai com o nome de quem foi apenas citado")


def test_controle_troca_real_de_voz_ainda_nomeia(cad):
    s = segs(f"Com a palavra o vereador {NOME}.",
             "Bom dia a todos.", "Mais um ponto, e termino.")
    vozes = turnos(s, ["VOZ_00", "VOZ_01", "VOZ_01"])
    a = atribuir_por_voz(cad, vozes, s, DATA)
    assert a[0].procedencia == "desconhecido"
    assert a[1].falante == a[2].falante == ID


# ---------------------------------------------------------------------------
# segmentos curtos
# ---------------------------------------------------------------------------

def test_curtos_ganham_rotulo_proprio_e_unico():
    vs = [np.array([1.0, 0.0]), None, None, np.array([1.0, 0.0])]
    r = agrupar(vs, limiar=0.3)
    assert r[0] == r[3]
    assert r[1].startswith("CURTO_") and r[2].startswith("CURTO_")
    assert r[1] != r[2], "dois curtos nunca dividem agrupamento"


def test_curto_nunca_e_nomeado_por_anuncio_alheio(cad):
    """Um curto logo depois do anúncio é troca de voz, mas o rótulo é
    único, então o nome não se espalha para nenhum outro trecho."""
    s = [{"inicio": 0, "fim": 5, "texto": f"Com a palavra o vereador {NOME}."},
         {"inicio": 5, "fim": 5.5, "texto": "Obrigado."},
         {"inicio": 5.5, "fim": 15, "texto": "Sigo."}]
    vozes = turnos(s, ["VOZ_00", "CURTO_000", "VOZ_01"])
    a = atribuir_por_voz(cad, vozes, s, DATA)
    assert a[2].procedencia == "desconhecido", (
        "o trecho longo depois do curto não herda o nome")


# ---------------------------------------------------------------------------
# agrupar e calibrar
# ---------------------------------------------------------------------------

def test_agrupar_separa_vozes_distantes_e_junta_iguais():
    a, b = np.array([1.0, 0.0]), np.array([0.0, 1.0])
    r = agrupar([a, a, b, a, b], limiar=0.5)
    assert r[0] == r[1] == r[3] and r[2] == r[4] and r[0] != r[2]


def test_limiar_menor_e_mais_conservador():
    v = [np.array([1.0, 0.0]), np.array([0.9, 0.436]), np.array([0.0, 1.0])]
    v = [x / np.linalg.norm(x) for x in v]
    assert len(set(agrupar(v, 0.5))) < len(set(agrupar(v, 0.01)))


def test_calibracao_separavel_usa_ponto_medio():
    a, b = np.array([1.0, 0.0]), np.array([0.0, 1.0])
    c = calibrar_limiar_eer([a, a, b, b], ["x", "x", "y", "y"])
    assert c.taxa_erro_igual == 0.0
    assert c.faixa_sem_erro == (0.0, 1.0)
    assert c.limiar == pytest.approx(0.5)


def test_calibracao_exige_duas_vozes():
    with pytest.raises(ErroDiarizacao):
        calibrar_limiar_eer([np.array([1.0, 0.0])] * 3, ["x"] * 3)


def test_calibracao_ignora_segmento_sem_rotulo_ou_sem_vetor():
    a, b = np.array([1.0, 0.0]), np.array([0.0, 1.0])
    c = calibrar_limiar_eer([a, None, b, a, b], ["x", "x", "y", None, "y"])
    assert c.pares_mesma_voz == 1 and c.pares_vozes_diferentes == 2


# ---------------------------------------------------------------------------
# falha é falha, nunca lista vazia
# ---------------------------------------------------------------------------

def test_audio_ausente_levanta(tmp_path):
    with pytest.raises(ErroDiarizacao):
        carregar_audio(tmp_path / "nao-existe.webm")


def test_segmento_fora_do_audio_levanta_em_vez_de_virar_curto():
    wav = tom(200, 3.0)
    s = [{"inicio": 0, "fim": 2, "texto": "a"},
         {"inicio": 10, "fim": 14, "texto": "b"}]
    with pytest.raises(ErroDiarizacao, match="relógio"):
        vetores_por_segmento(wav, s, CodificadorPorTom([200]))


def test_tudo_curto_levanta_em_vez_de_dizer_que_ninguem_falou():
    wav = tom(200, 3.0)
    s = [{"inicio": 0, "fim": 0.5, "texto": "a"},
         {"inicio": 1, "fim": 1.4, "texto": "b"}]
    with pytest.raises(ErroDiarizacao, match="ninguém falou"):
        diarizar_aberto(wav, s, CodificadorPorTom([200]), limiar=0.5)


def test_ponta_a_ponta_com_vozes_sinteticas(cad):
    """Duas 'vozes' (tons) no áudio; o anúncio executado nomeia a segunda."""
    wav = np.concatenate([tom(200, 5), tom(800, 5), tom(800, 5), tom(200, 5)])
    s = segs(f"Com a palavra o vereador {NOME}.",
             "Bom dia a todos.", "Mais um ponto, e termino.",
             "Obrigado, vereador.")
    vozes = diarizar_aberto(wav, s, CodificadorPorTom([200, 800]), limiar=0.5)
    assert [v.cluster for v in vozes] == ["VOZ_00", "VOZ_01", "VOZ_00"]
    a = atribuir_por_voz(cad, vozes, s, DATA)
    assert [x.falante for x in a] == [None, ID,
                                      ID, None]


# ---------------------------------------------------------------------------
# critério `ultima_fala`: ordem em vez de relógio
# ---------------------------------------------------------------------------

def _cena_r1(gap):
    """O caso real da R1: anúncio, `gap` s de silêncio, o orador fala."""
    s = [{"inicio": 0.0, "fim": 2.0, "texto": "Quem mais se inscreveu hoje no teste?"},
         {"inicio": 2.0, "fim": 3.4, "texto": f"Vereador {NOME}."},
         {"inicio": 3.4 + gap, "fim": 6.0 + gap, "texto": "Começo agradecendo a todos."},
         {"inicio": 6.0 + gap, "fim": 9.0 + gap, "texto": "Esse é o meu registro."}]
    return s, turnos(s, ["VOZ_00", "VOZ_00", "VOZ_01", "VOZ_01"])


def test_controle_janela_de_5s_perde_o_orador_que_anda_10s(cad):
    """Documenta o defeito que a R1 (desenvolvimento) mostrou: os dois
    anúncios executados dela foram seguidos de 10,0 s e 5,1 s."""
    s, v = _cena_r1(10.0)
    nom, nao_ev = nomear_clusters(cad, v, s, DATA, criterio="janela")
    assert nom == {} and len(nao_ev) == 1


def test_ultima_fala_nomeia_o_orador_que_anda_10s(cad):
    s, v = _cena_r1(10.0)
    a = atribuir_por_voz(cad, v, s, DATA, criterio="ultima_fala")
    assert [x.falante for x in a] == [None, None, ID,
                                      ID]


def test_ultima_fala_preserva_a_regra_1(cad):
    """Recitado: a mesma voz segue depois do ritual. Não nomeia, com ou sem
    pausa no meio da leitura."""
    s = [{"inicio": 0, "fim": 5, "texto": f"Concedeu a palavra ao vereador {NOME}."},
         {"inicio": 12, "fim": 17, "texto": "E em seguida passou-se à ordem do dia."},
         {"inicio": 17, "fim": 22, "texto": f"Com a palavra o vereador {NOME}."},
         {"inicio": 22, "fim": 27, "texto": "Nada mais havendo."}]
    v = turnos(s, ["VOZ_00"] * 4)
    nom, nao_ev = nomear_clusters(cad, v, s, DATA, criterio="ultima_fala")
    assert nom == {} and len(nao_ev) == 2


def test_ultima_fala_respeita_o_teto_de_silencio(cad):
    s, v = _cena_r1(45.0)
    nom, _ = nomear_clusters(cad, v, s, DATA, criterio="ultima_fala")
    assert nom == {}, "45 s de silêncio não é chegar ao microfone"


def test_ultima_fala_curto_e_transparente(cad):
    """'Obrigado' curto entre anúncio e discurso: o nome atravessa até o
    discurso, e o curto não é nomeado."""
    s = [{"inicio": 0, "fim": 3, "texto": f"Com a palavra o vereador {NOME}."},
         {"inicio": 4, "fim": 4.6, "texto": "Obrigado."},
         {"inicio": 5, "fim": 15, "texto": "Bom dia a todos."}]
    v = turnos(s, ["VOZ_00", "CURTO_000", "VOZ_01"])
    a = atribuir_por_voz(cad, v, s, DATA, criterio="ultima_fala")
    assert a[1].procedencia == "desconhecido"
    assert a[2].falante == ID


def test_ultima_fala_curto_do_proprio_anunciante_nao_engana(cad):
    """Curto, e depois o mesmo anunciante segue: recitado, não-evento."""
    s = [{"inicio": 0, "fim": 3, "texto": f"Com a palavra o vereador {NOME}."},
         {"inicio": 3.5, "fim": 4.0, "texto": "Bem."},
         {"inicio": 4.5, "fim": 9, "texto": "Antes disso, um aviso."}]
    v = turnos(s, ["VOZ_00", "CURTO_000", "VOZ_00"])
    nom, _ = nomear_clusters(cad, v, s, DATA, criterio="ultima_fala")
    assert nom == {}


def test_criterio_desconhecido_levanta(cad):
    s, v = _cena_r1(1.0)
    with pytest.raises(ValueError):
        nomear_clusters(cad, v, s, DATA, criterio="chute")


# ---------------------------------------------------------------------------
# contraexemplos da auditoria de 07/10/2026
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("criterio", ["janela", "ultima_fala"])
def test_anuncio_em_segmento_curto_nao_batiza_o_leitor(cad, criterio):
    """O leitor recita o nome num segmento de 0,9 s e continua lendo. O
    segmento curto ganha rótulo próprio; sem a trava, ele virava a 'voz
    corrente' e o leitor, ao continuar, era tomado como troca de voz."""
    s = [{"inicio": 0, "fim": 20, "texto": "Lendo a ata da sessão anterior."},
         {"inicio": 20, "fim": 20.9, "texto": f"Vereador {NOME}."},
         {"inicio": 20.9, "fim": 40, "texto": "E em seguida passou-se à ordem do dia."}]
    v = turnos(s, ["VOZ_L", "CURTO_000", "VOZ_L"])
    nom, nao_ev = nomear_clusters(cad, v, s, DATA, criterio=criterio)
    assert nom == {}
    assert "curto" in nao_ev[0]["motivo"]


def _sessao_com_fusao(ordem_presidencia_depois=False):
    """Miniatura: VOZ_P (quem preside) anuncia duas pessoas;
    o diarizador fundiu quem preside com uma terceira em VOZ_P; um
    terceiro anúncio, dito numa voz isolada (VOZ_X), aponta VOZ_P como a
    próxima voz."""
    blocos = [
        (f"Com a palavra a vereadora {NOME2}.", "VOZ_P"),
        ("Primeira fala, sobre a pauta.", "VOZ_C"),
        (f"Com a palavra o vereador {NOME}.", "VOZ_P"),
        ("Cumprimento a todos nesta manhã.", "VOZ_K"),
        (f"Com a palavra o vereador {NOME3}.", "VOZ_X"),
        ("Terceira fala, curta.", "VOZ_P"),  # é a terceira pessoa
        ("Resultado anunciado. Encerro.", "VOZ_P"),       # é quem preside
    ]
    if ordem_presidencia_depois:
        blocos = blocos[4:6] + blocos[:4] + blocos[6:]
    s = [{"inicio": i * 10.0, "fim": i * 10.0 + 9.0, "texto": t}
         for i, (t, _) in enumerate(blocos)]
    return s, turnos(s, [r for _, r in blocos])


@pytest.mark.parametrize("criterio", ["janela", "ultima_fala"])
def test_trava_voz_que_preside_nao_recebe_nome_por_anuncio(cad, criterio):
    s, v = _sessao_com_fusao()
    nom, nao_ev = nomear_clusters(cad, v, s, DATA, criterio=criterio)
    assert "VOZ_P" not in nom, "o nome da terceira pessoa valeria para a fala de quem preside"
    assert any("quem preside nunca é anunciado" in e["motivo"] for e in nao_ev)
    assert nom["VOZ_C"].vereador_id == ID2
    assert nom["VOZ_K"].vereador_id == ID


@pytest.mark.parametrize("criterio", ["janela", "ultima_fala"])
def test_trava_conta_a_sessao_inteira_antes_de_nomear(cad, criterio):
    """O anúncio que nomearia VOZ_P vem antes dos anúncios que mostram que
    VOZ_P preside. Contagem no laço único deixaria passar."""
    s, v = _sessao_com_fusao(ordem_presidencia_depois=True)
    nom, _ = nomear_clusters(cad, v, s, DATA, criterio=criterio)
    assert "VOZ_P" not in nom


def test_trava_vereador_que_anuncia_uma_vez_continua_nomeavel(cad):
    """Um vereador anuncia outro. Quem anuncia nem sempre preside, e um
    anúncio só não faz de ninguém a presidência."""
    s = [{"inicio": 0, "fim": 9, "texto": f"Com a palavra o vereador {NOME4}."},
         {"inicio": 10, "fim": 19, "texto": "Sobre os quebra-molas do bairro."},
         {"inicio": 20, "fim": 29, "texto": f"Com a palavra o vereador {NOME5}."},
         {"inicio": 30, "fim": 39, "texto": "Bom dia a todos."}]
    v = turnos(s, ["VOZ_B", "VOZ_A", "VOZ_P", "VOZ_B"])
    nom, _ = nomear_clusters(cad, v, s, DATA, criterio="ultima_fala")
    assert nom["VOZ_B"].vereador_id == ID5


def test_ffmpeg_ausente_e_erro_de_ambiente_nao_traceback(tmp_path, monkeypatch):
    """Num agendador o PATH pode não ter o `ffmpeg`. A falha tem de ser
    ErroDiarizacao com diagnóstico, e não FileNotFoundError."""
    audio = tmp_path / "a.webm"
    audio.write_bytes(b"x")
    monkeypatch.setenv("FFMPEG", str(tmp_path / "nao-existe"))
    with pytest.raises(ErroDiarizacao, match="ffmpeg ausente"):
        carregar_audio(audio)
    monkeypatch.delenv("FFMPEG")
    monkeypatch.setenv("PATH", str(tmp_path))
    with pytest.raises(ErroDiarizacao, match="ffmpeg ausente"):
        carregar_audio(audio)


# ---------------------------------------------------------------------------
# WeSpeaker (com pyannote falso) e pureza
# ---------------------------------------------------------------------------

def _pyannote_falso(monkeypatch, modelo=object()):
    import sys, types
    import torch  # noqa: F401  (existe no ambiente de teste)
    chamadas = {}

    class Inference:
        def __init__(self, m, window="sliding"):
            chamadas["window"] = window
        def to(self, d):
            chamadas["device"] = str(d)
        def __call__(self, arquivo):
            chamadas["shape"] = tuple(arquivo["waveform"].shape)
            chamadas["sr"] = arquivo["sample_rate"]
            return np.ones(256, dtype=np.float32)

    class Model:
        @staticmethod
        def from_pretrained(repo, **kw):
            chamadas["repo"] = repo
            return modelo

    pa = types.ModuleType("pyannote.audio")
    pa.Inference, pa.Model = Inference, Model
    monkeypatch.setitem(sys.modules, "pyannote", types.ModuleType("pyannote"))
    monkeypatch.setitem(sys.modules, "pyannote.audio", pa)
    return chamadas


def test_wespeaker_usa_a_api_conferida_no_pyannote_instalado(monkeypatch):
    pytest.importorskip("torch")
    from legis.diarizacao_aberta import CodificadorWeSpeaker
    ch = _pyannote_falso(monkeypatch)
    v = CodificadorWeSpeaker().embed_utterance(tom(200, 2.0))
    assert v.shape == (256,)
    assert ch["window"] == "whole" and ch["sr"] == TAXA
    assert ch["shape"] == (1, 2 * TAXA), "(canal, tempo)"
    assert ch["repo"] == "pyannote/wespeaker-voxceleb-resnet34-LM"


def test_wespeaker_none_do_pyannote_levanta(monkeypatch):
    pytest.importorskip("torch")
    from legis.diarizacao_aberta import CodificadorWeSpeaker
    _pyannote_falso(monkeypatch, modelo=None)
    with pytest.raises(ErroDiarizacao, match="None"):
        CodificadorWeSpeaker()


def test_codificador_desconhecido_levanta():
    from legis.diarizacao_aberta import criar_codificador
    with pytest.raises(ErroDiarizacao):
        criar_codificador("chute")


def test_pureza_mede_a_fusao_sem_depender_de_anuncio():
    from legis.diarizacao_aberta import pureza
    s = [{"texto": "a b c d e"}, {"texto": "f g"}, {"texto": "h i j"},
         {"texto": "k"}]
    rot = ["VOZ_00", "VOZ_00", "VOZ_01", "CURTO_000"]
    fal = ["presidente", "jeferson", "cristiane", "cristiane"]
    p = pureza(s, rot, fal)
    assert p["palavras_fora_da_maioria"] == 2      # as 2 do jeferson em VOZ_00
    assert p["agrupamentos"] == 2                  # Curto não conta
    assert p["agrupamentos_impuros"][0]["agrupamento"] == "VOZ_00"
