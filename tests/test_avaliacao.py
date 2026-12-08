"""Testes da medição.

Aqui não há áudio: o que se testa é se a régua mede o que diz medir. Uma régua
errada produz um número tranquilizador, que é pior do que não ter número.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from legis.avaliacao import (
    carregar_referencia,
    comparar_ab,
    normalizar_wer,
    recall_entidades,
    recall_nomes,
    texto_da_hipotese,
    wer_global,
)
from legis.cadastro import Cadastro
from tests._deps import exige
from tests import cadastro_gerado as G


RAIZ = Path(__file__).resolve().parents[1]
_U = G.unicos(G.carregar("vila-exemplo"))
A, B, C = (v.nome_parlamentar for v in _U[:3])
A_ID, B_ID, C_ID = (v.id for v in _U[:3])


@pytest.fixture(scope="module")
def cad() -> Cadastro:
    return Cadastro.carregar(RAIZ / "tests" / "cadastros" / "vila-exemplo.yaml")


def hipotese(*falas: tuple[float, str]) -> list[dict]:
    """Monta segmentos com timestamp de palavra, como o asr.py produz."""
    segs = []
    for inicio, texto in falas:
        palavras = texto.split()
        passo = 0.4
        segs.append({
            "inicio": inicio,
            "fim": inicio + passo * len(palavras),
            "texto": texto,
            "avg_logprob": -0.3,
            "no_speech_prob": 0.01,
            "suspeito": False,
            "palavras": [
                {"palavra": p, "inicio": inicio + i * passo,
                 "fim": inicio + (i + 1) * passo, "prob": 0.9}
                for i, p in enumerate(palavras)
            ],
        })
    return segs


def escrever_ref(tmp_path: Path, corpo: str) -> Path:
    p = tmp_path / "ref.txt"
    p.write_text(corpo, encoding="utf-8")
    return p


# ---------------------------------------------------------------------------
# Normalização
# ---------------------------------------------------------------------------

@exige("num2words")
def test_normalizar_wer_expande_numero():
    # senão o WER mede formatação em vez de escuta
    assert normalizar_wer("são 12 vereadores") == normalizar_wer("são doze vereadores")


def test_normalizar_wer_ignora_acento_e_pontuacao():
    assert normalizar_wer("Goiânia, sim!") == normalizar_wer("goiania sim")


# ---------------------------------------------------------------------------
# Referência
# ---------------------------------------------------------------------------

def test_carregar_referencia(tmp_path):
    r = carregar_referencia(escrever_ref(tmp_path, """
# comentário é ignorado
[55:00] Lorvaz da Feira: a obra da praça atrasou de novo
[56:04] Zumiox Teste: peço a palavra pela ordem
[01:02:10] uma fala sem falante identificado
"""))
    assert [l.inicio_s for l in r] == [3300.0, 3364.0, 3730.0]
    assert r[0].falante == "Lorvaz da Feira"
    assert r[2].falante is None


def test_referencia_malformada_falha_alto(tmp_path):
    with pytest.raises(ValueError, match="esperado"):
        carregar_referencia(escrever_ref(tmp_path, "sem timestamp nenhum\n"))


def test_referencia_vazia_falha(tmp_path):
    with pytest.raises(ValueError, match="nenhuma linha"):
        carregar_referencia(escrever_ref(tmp_path, "# só comentário\n"))


# ---------------------------------------------------------------------------
# Alinhamento
# ---------------------------------------------------------------------------

def test_texto_da_hipotese_recorta_por_palavra():
    """Recorta por timestamp de palavra, não por fronteira de segmento: o
    Whisper corta por pausa e a fronteira não tem relação com a fala."""
    segs = hipotese((100.0, "primeira parte da frase e depois outra coisa"))
    assert texto_da_hipotese(segs, 100.0, 101.0) == "primeira parte da"
    assert "outra" in texto_da_hipotese(segs, 100.0, 110.0)


# ---------------------------------------------------------------------------
# (2) Recall de entidade
# ---------------------------------------------------------------------------

def test_recall_entidades_conta_acerto_e_erro(cad, tmp_path):
    ref = carregar_referencia(escrever_ref(tmp_path, """
[55:00] a Comurex recolheu o entulho
[55:30] o projeto segue na CCJR até abril
"""))
    # primeira janela acerta; na segunda o ASR escreveu outra coisa
    hip = hipotese((3300.0, "a Comurex recolheu o entulho"),
                   (3330.0, "o projeto segue na cê cê jota erre até abril"))
    r = recall_entidades(cad, ref, hip)
    assert r["ocorrencias"] == 2
    assert r["acertos"] == 1
    assert r["recall"] == 0.5
    erro = r["erros"][0]
    assert erro["termo"] == "CCJR"
    assert erro["critico"] is True
    # a lista de erros precisa dizer o que o ASR pôs no lugar
    assert "jota" in erro["asr_escreveu"]


def test_recall_entidades_pega_a_colisao_de_verdade(cad, tmp_path):
    """O caso que motiva tudo: 'Comurex' virando 'com urex' é português
    perfeito, e nenhum casamento aproximado desfaz isso."""
    ref = carregar_referencia(escrever_ref(tmp_path, "[55:00] a Comurex vai atuar\n"))
    hip = hipotese((3300.0, "a com urex vai atuar"))
    r = recall_entidades(cad, ref, hip)
    assert r["recall_criticos"] == 0.0
    assert r["erros"][0]["colide_com"] == "com urex"


# ---------------------------------------------------------------------------
# (3) Recall de nome, dois estágios
# ---------------------------------------------------------------------------

def test_nome_certo_nos_dois_estagios(cad, tmp_path):
    ref = carregar_referencia(escrever_ref(tmp_path,
        f"[55:00] o vereador {A} levantou a mão na cena de teste\n"))
    hip = hipotese((3300.0, f"o vereador {A} levantou a mão na cena de teste"))
    r = recall_nomes(cad, ref, hip)
    assert r["recall_bruto"] == 1.0
    assert r["recall_resolvido"] == 1.0
    assert r["falsos_positivos"] == 0


def test_falso_positivo_e_contado_em_numero_absoluto(cad, tmp_path):
    """Resolver pro vereador errado é a falha que o projeto existe pra não
    cometer. Tem de aparecer como contagem, não diluída em porcentagem."""
    ref = carregar_referencia(escrever_ref(tmp_path,
        f"[55:00] o vereador {A} levantou a mão na cena de teste\n"))
    # o ASR trocou a pessoa por outra que existe no cadastro
    hip = hipotese((3300.0, f"o vereador {B} levantou a mão na cena de teste"))
    r = recall_nomes(cad, ref, hip)
    assert r["falsos_positivos"] == 1
    assert r["recall_resolvido"] == 0.0
    # o id errado aparece como entrada própria, não colado na linha do nome
    # esperado: são dois fatos distintos (A não foi reconhecido; B foi
    # inventado) e somá-los numa linha só escondia um deles.
    ids = [d["resolvido_id"] for d in r["detalhe"]]
    assert B_ID in ids
    pa = next(d for d in r["detalhe"] if d["vereador_id"] == A_ID)
    assert pa["resolvido_id"] is None


def test_nome_irrecuperavel_nao_vira_falso_positivo(cad, tmp_path):
    """Não reconhecer é aceitável; reconhecer errado não é. Os dois casos
    precisam ficar distinguíveis no relatório."""
    ref = carregar_referencia(escrever_ref(tmp_path,
        f"[55:00] o vereador {C} falou\n"))
    hip = hipotese((3300.0, "o vereador zzzzzz qqqqqq falou"))
    r = recall_nomes(cad, ref, hip)
    assert r["recall_resolvido"] == 0.0
    assert r["falsos_positivos"] == 0


# ---------------------------------------------------------------------------
# (1) WER
# ---------------------------------------------------------------------------

@exige("jiwer", "num2words")
def test_wer_zero_quando_identico(cad, tmp_path):
    ref = carregar_referencia(escrever_ref(tmp_path,
        "[55:00] a reunião começa depois do almoço\n"))
    hip = hipotese((3300.0, "a reunião começa depois do almoço"))
    assert wer_global(ref, hip)["wer"] == 0.0


@exige("jiwer", "num2words")
def test_wer_conta_substituicao(cad, tmp_path):
    ref = carregar_referencia(escrever_ref(tmp_path, "[55:00] o contrato está errado\n"))
    hip = hipotese((3300.0, "o contrato está correto"))
    r = wer_global(ref, hip)
    assert r["substituicoes"] == 1
    assert r["wer"] == 0.25


# ---------------------------------------------------------------------------
# A/B: a parte que não depende de referência humana
# ---------------------------------------------------------------------------

def _transcricao(segs, com_prompt, prompt=""):
    return {"video_id": "x", "segmentos": segs,
            "execucao": {"com_prompt": com_prompt, "initial_prompt": prompt}}


def test_ab_mostra_o_efeito_do_prompt(cad):
    com = _transcricao(hipotese((0.0, "a Comurex vai limpar e a CCJR aprovou")),
                       True, "Comurex, CCJR")
    sem = _transcricao(hipotese((0.0, "a com urex vai limpar e a cê cê jota erre aprovou")),
                       False)
    r = comparar_ab(cad, com, sem)
    por_termo = {l["termo"]: l for l in r["termos"]}
    assert por_termo["Comurex"]["delta"] == 1
    assert por_termo["Comurex"]["colisao_sem_prompt"] == 1
    assert por_termo["Comurex"]["colisao_com_prompt"] == 0
    assert r["delta_termos_criticos"] >= 2


def test_ab_nao_precisa_de_referencia(cad):
    """Contrato explícito: comparar duas hipóteses entre si não exige humano."""
    com = _transcricao(hipotese((0.0, "Sedemix")), True, "Sedemix")
    sem = _transcricao(hipotese((0.0, "se demix")), False)
    assert comparar_ab(cad, com, sem)["delta_termos_criticos"] == 1


def test_chamada_de_presenca_nao_gera_falso_positivo_em_cascata(cad, tmp_path):
    """Vários nomes numa janela só: cada um é perguntado por si.

    A versão anterior pegava o melhor n-grama da janela e comparava os N
    esperados contra esse único id, então N-1 viravam falso positivo. Numa
    chamada de presença, que é onde a ata é mais útil, isso produzia dezenas
    de falsos positivos inexistentes. Em Itaperuna foram 15, e pelo critério do
    projeto 15 falsos positivos mandam parar tudo.
    """
    ref = carregar_referencia(escrever_ref(tmp_path,
        f"[55:00] cumprimento os vereadores {A}, {C} e {B}\n"))
    hip = hipotese((3300.0,
        f"cumprimento os vereadores {A}, {C} e {B}"))
    r = recall_nomes(cad, ref, hip)
    assert r["ocorrencias"] == 3
    assert r["recall_resolvido"] == 1.0
    assert r["falsos_positivos"] == 0, "nome dito na janela não é falso positivo"


def test_nome_dito_mas_ausente_da_referencia_conta_como_falso_positivo(cad, tmp_path):
    """O contrário também: id resolvido que não está na referência é falso
    positivo de verdade, e continua sendo contado em número absoluto."""
    ref = carregar_referencia(escrever_ref(tmp_path,
        f"[55:00] o vereador {A} levantou a mão na cena de teste\n"))
    hip = hipotese((3300.0,
        f"o vereador {A} e o vereador {B} pediram questão"))
    r = recall_nomes(cad, ref, hip)
    assert r["recall_resolvido"] == 1.0      # A foi achado
    assert r["falsos_positivos"] == 1        # Bruno não estava na referência
