"""Testes da contagem de termos: o número, e a garantia de que nenhuma pessoa é citada.

Metade destes testes são controles positivos. Nenhum zero vale sem um caso em
que o filtro tenha de disparar: sem ele, "nenhum nome vazou" e "o filtro não
consegue ver nome" dão a mesma saída.

Por isso há dois níveis de controle para cada camada:

- sintético, que roda em qualquer máquina e constrói a violação à mão;
- contra o corpus real, que exige ver a camada derrubando um nome que existe
  de verdade nas transcrições. Esses ficam no repositório de trabalho, onde as
  transcrições estão; aqui ficam só os sintéticos.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from legis.cadastro import Cadastro
from legis.estatistica import (
    MODELO_PUBLICAVEL,
    NumerosSessao,
    Vocabulario,
    contar_trechos,
    dobrar,
    periodo,
    tendencia,
    tokens_de_nomes,
    vocabulario,
)

RAIZ = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def cad() -> Cadastro:
    return Cadastro.carregar(RAIZ / "tests" / "cadastros" / "porto-exemplo.yaml")


# ---------------------------------------------------------------------------
# A contagem, e por que ela é por palavra inteira
# ---------------------------------------------------------------------------

def test_dobrar_tira_acento_e_caixa():
    assert dobrar("Licitação") == "licitacao"
    assert dobrar("SAÚDE") == "saude"


def test_contagem_e_por_palavra_inteira_nao_por_pedaco():
    """`pedi` dentro de `pedido` não é uma ocorrência de `pedi`.

    Contando subcadeia, o corpus real devolvia `pedi` em 19 trechos e `alta`
    em 8 (de "falta"): dois assuntos que ninguém falou.
    """
    textos = ["Fiz um pedido ao prefeito.", "Estou pedindo de novo.",
              "Eu pedi isso ontem."]
    assert contar_trechos(textos, "pedi") == 1
    assert contar_trechos(textos, "pedido") == 1


def test_contagem_e_por_trecho_e_nao_por_ocorrencia():
    textos = ["asfalto, asfalto e mais asfalto", "nada aqui"]
    assert contar_trechos(textos, "asfalto") == 1


# ---------------------------------------------------------------------------
# Camada 1: lista fechada do cadastro. Controles positivos.
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# Camada 2: gate de maiúscula. Pega quem não está no cadastro.
# ---------------------------------------------------------------------------

def test_camada_maiuscula_derruba_pessoa_fora_do_cadastro(cad):
    """Morador, autoridade, homenageado de rua: ninguém deles está em lista.

    É a população maior e a única sem lista fechada, e por isso o gate existe.
    """
    textos = ["A dona Quirelda pediu asfalto.",
              "Conversei com Quirelda ontem.",
              "O caso da Quirelda continua."]
    voc, d = vocabulario(cad, textos, minimo=2)
    assert "quirelda" in d.por_maiuscula
    assert all(t.chave != "quirelda" for t in voc.termos)


def test_gate_nao_pune_palavra_comum_por_inicio_de_frase(cad):
    """Início de frase capitaliza tudo e não diz nada sobre nome próprio.

    Sem esta exceção o gate derrubaria qualquer palavra que já tenha começado
    uma frase, e não sobraria termo nenhum.
    """
    textos = ["Asfalto é o assunto.", "Falta asfalto no bairro.",
              "Pediram asfalto de novo."]
    voc, d = vocabulario(cad, textos, minimo=2)
    assert "asfalto" not in d.por_maiuscula
    assert any(t.chave == "asfalto" for t in voc.termos)


def test_uma_unica_maiuscula_no_meio_da_frase_ja_derruba(cad):
    """Assimetria deliberada: uma ocorrência capitalizada elimina o termo.

    Trocar cobertura por silêncio é o negócio que o projeto já declarou bom.
    """
    textos = ["falta asfalto aqui", "o asfalto do bairro",
              "pedimos asfalto", "a rua Asfalto Velho"]
    voc, d = vocabulario(cad, textos, minimo=2)
    assert "asfalto" in d.por_maiuscula
    assert all(t.chave != "asfalto" for t in voc.termos)


# ---------------------------------------------------------------------------
# Números de sessão
# ---------------------------------------------------------------------------

def _sessao(video_id: str, data: str, *, palavras: int = 1000,
            duracao: float = 3600, transcrito: float = 3600,
            modelo: str = MODELO_PUBLICAVEL, vies: str = "hotwords",
            cidade: str = "itaperuna",
            transcrito_real: float | None = None) -> NumerosSessao:
    return NumerosSessao(
        cidade=cidade, cidade_nome="Itaperuna", uf="RJ", video_id=video_id,
        titulo="Sessão", data=data, url_video="https://y/x",
        duracao_s=duracao, trecho_inicio_s=0.0, trecho_duracao_s=transcrito,
        transcrito_real_s=(transcrito if transcrito_real is None
                           else transcrito_real),
        modelo=modelo, vies=vies, segmentos=100, palavras=palavras,
    )


def test_cobertura_e_a_fracao_transcrita():
    n = _sessao("a", "2026-05-01", duracao=2000, transcrito=1000)
    assert n.cobertura == 0.5


def test_cobertura_zero_quando_a_duracao_e_desconhecida():
    """Sem duração não há denominador, e inventar 100% seria mentir para cima."""
    assert _sessao("a", "2026-05-01", duracao=0).cobertura == 0.0


def test_periodo_soma_e_guarda_as_configuracoes():
    p = periodo([_sessao("a", "2026-05-01"),
                 _sessao("b", "2026-06-01", modelo="tiny", vies="semprompt")])
    assert p.sessoes == 2 and p.palavras == 2000
    assert p.modelos == ("large-v3", "tiny")


# ---------------------------------------------------------------------------
# Tendência: o "sem evidência" precisa de um controle que mostre o sim
# ---------------------------------------------------------------------------

def test_tendencia_recusa_com_poucas_sessoes():
    t = tendencia([_sessao("a", "2026-05-01"), _sessao("b", "2026-08-01")], {})
    assert not t.possivel
    assert any("2 meses" in f for f in t.faltas)


def test_tendencia_recusa_quando_a_cobertura_e_baixa():
    ss = [_sessao(f"{m}{i}", f"2026-0{m}-0{i+1}", transcrito=360)
          for m in (5, 6) for i in range(4)]
    t = tendencia(ss, {})
    assert not t.possivel
    assert any("transcrito" in f for f in t.faltas)


def test_tendencia_recusa_quando_o_asr_mudou_no_meio():
    """Comparar meses com modelos diferentes compara os modelos."""
    ss = [_sessao(f"5{i}", f"2026-05-0{i+1}") for i in range(4)]
    ss += [_sessao(f"6{i}", f"2026-06-0{i+1}", modelo="tiny") for i in range(4)]
    t = tendencia(ss, {})
    assert not t.possivel
    assert any("configurações diferentes" in f for f in t.faltas)


def test_tendencia_recusa_misturando_cidades():
    ss = [_sessao(f"5{i}", f"2026-05-0{i+1}") for i in range(4)]
    ss += [_sessao(f"6{i}", f"2026-06-0{i+1}", cidade="goiania")
           for i in range(4)]
    t = tendencia(ss, {})
    assert not t.possivel
    assert any("mesma Casa" in f for f in t.faltas)


def test_controle_positivo_tendencia_dispara_quando_o_material_permite():
    """Sem este teste, "sem evidência" seria indistinguível de função inerte.

    Material que atende às três condições declaradas: dois meses, quatro
    sessões cada, cobertura cheia, mesma configuração de ASR.
    """
    from legis.estatistica import Termo

    ss, vocs = [], {}
    for mes in (5, 6):
        for i in range(4):
            vid = f"{mes}{i}"
            ss.append(_sessao(vid, f"2026-0{mes}-0{i+1}", palavras=1000))
            n = 2 if mes == 5 else 8
            vocs[vid] = Vocabulario(
                termos=[Termo("enchente", "enchente", n)],
                candidatos=1, bloqueados_cadastro=0,
                bloqueados_cadastro_minusculos=0, bloqueados_maiuscula=0,
                minimo_trechos=3, total_trechos=100)
    t = tendencia(ss, vocs)
    assert t.possivel, t.faltas
    assert t.periodos == ("2026-05", "2026-06")
    assert t.subiram and t.subiram[0][0] == "enchente"
    assert t.subiram[0][2] > t.subiram[0][1]


def test_tendencia_recusa_quando_nao_ha_vocabulario():
    """Zero latente: mapa vazio quer dizer falta de entrada, e não "nenhum tema subiu".

    A página de período chamava `tendencia(numeros, {})`. Enquanto o acervo
    falhava nas outras condições, `possivel` vinha False por outro motivo e o
    defeito ficava invisível. Com as condições satisfeitas, a função devolveria
    `possivel=True` e `subiram=()`, e a página publicaria uma tabela em branco
    sob o título "Temas que cresceram".
    """
    ss = [_sessao(f"{m}{i}", f"2026-0{m}-0{i+1}") for m in (5, 6) for i in range(4)]
    t = tendencia(ss, {})
    assert not t.possivel
    assert any("contagem de termo" in f for f in t.faltas)


def test_tendencia_recusa_se_apenas_parte_tem_vocabulario():
    """Meia entrada compararia meio período contra o outro inteiro."""
    from legis.estatistica import Termo

    ss = [_sessao(f"{m}{i}", f"2026-0{m}-0{i+1}") for m in (5, 6) for i in range(4)]
    vocs = {n.video_id: Vocabulario(
        termos=[Termo("enchente", "enchente", 3)], candidatos=1,
        bloqueados_cadastro=0, bloqueados_cadastro_minusculos=0,
        bloqueados_maiuscula=0, minimo_trechos=3, total_trechos=10)
        for n in ss[:-1]}
    t = tendencia(ss, vocs)
    assert not t.possivel
    assert any("1 de 8" in f for f in t.faltas)


# ---------------------------------------------------------------------------
# Cobertura mede o que voltou, não o que se pediu
# ---------------------------------------------------------------------------

def test_controle_positivo_cobertura_acusa_janela_que_nao_produziu_texto():
    """O caso real que a métrica antiga escondia.

    `sDG9Po0Jjxw_tiny_0-3600` declara 60 min de janela e seu primeiro segmento
    começa aos 27. A métrica antiga dividia a janela entregue pela duração do
    vídeo e publicava aquilo como cobertura: afirmando que 27 minutos de
    sessão estão no registro quando não há uma palavra deles. Era omissão
    silenciosa escondida pela métrica que existia para expô-la.
    """
    n = _sessao("x", "2026-05-01", duracao=3600.0, transcrito=3600.0,
                transcrito_real=1963.0)
    assert round(n.cobertura, 3) == 0.545, "cobertura tem de medir o que voltou"
    assert round(n.rendimento, 3) == 0.545
    # Controle do outro lado: janela que produziu tudo tem rendimento 1.
    cheio = _sessao("y", "2026-05-01", duracao=3600.0, transcrito=1800.0)
    assert cheio.rendimento == 1.0
    assert round(cheio.cobertura, 3) == 0.5


def test_janela_que_produziu_zero_nao_conta_como_cobertura():
    """Dois arquivos do acervo têm zero segmentos declarando 10 min cada."""
    n = _sessao("x", "2026-05-01", duracao=3600.0, transcrito=600.0,
                transcrito_real=0.0)
    assert n.cobertura == 0.0
    assert n.rendimento == 0.0


def test_rendimento_e_None_sem_janela_declarada():
    """Sem denominador não há fração, e 0 seria alarme inventado."""
    n = _sessao("x", "2026-05-01", duracao=3600.0, transcrito=0.0)
    assert n.rendimento is None
