#!/usr/bin/env python3
"""Escala única de etapas (docs/portal.md) e o mapa de cada fonte para ela.

Câmara dos Deputados: tabela codTipoTramitacao -> etapa, escrita lendo só a lista oficial de 235 códigos
(/api/v2/referencias/proposicoes/codTipoTramitacao), antes de ver qualquer tramitação coletada.
Códigos não listados aqui caem em "em_analise" e são contados à parte (nunca viram mudança por acaso).
"""
from __future__ import annotations

ETAPAS = ["apresentada", "em_analise", "parecer_comissao", "aprovada_casa", "rejeitada", "enviada_outra_casa",
          "aprovada_outra_casa", "enviada_sancao", "vetada", "veto_derrubado", "veto_mantido", "norma_publicada",
          "encerrada_sem_norma"]
MUDANCA = {"norma_publicada", "vetada", "veto_derrubado", "veto_mantido", "aprovada_casa", "aprovada_outra_casa",
           "rejeitada", "encerrada_sem_norma"}
# Ordem para "até onde chegou" (encerramentos ficam fora da ordem: são fim de linha)
ORDEM = {e: i for i, e in enumerate(["apresentada", "em_analise", "parecer_comissao", "aprovada_casa",
                                     "enviada_outra_casa", "aprovada_outra_casa", "enviada_sancao", "vetada",
                                     "veto_mantido", "veto_derrubado", "norma_publicada"])}

_C = {
    "apresentada": [100],
    "parecer_comissao": [336, 338, 1027, 1028, 1029, 1030],
    "aprovada_casa": [237, 238, 239, 244, 1235],
    "rejeitada": [197, 1236],
    "enviada_outra_casa": [128, 1041],
    "aprovada_outra_casa": [1518, 1519],
    "enviada_sancao": [126, 127, 137, 608, 609],
    "vetada": [1013],
    "norma_publicada": [251, 1012],
    "encerrada_sem_norma": [115, 133, 134, 198, 200, 201, 435, 469, 502, 620, 1024, 1025],
}
CAMARA = {c: e for e, cs in _C.items() for c in cs}
# Sentido do parecer quando o código diz (contrário quanto ao mérito, inadequação, inconstitucionalidade)
PARECER_CONTRARIO = {1028, 1029, 1030}
# 1012 = norma com veto parcial: além de norma_publicada, registra vetada (parcial)
VETO_PARCIAL = {1012}


def etapa_camara(cod) -> str:
    try:
        return CAMARA.get(int(cod), "em_analise")
    except (TypeError, ValueError):
        return "em_analise"


# Objeto da votação. Os códigos de aprovação e rejeição em plenário
# ("Aprovação/Rejeição de Proposição (Plenário)") são registrados para cada votação da sessão, e o despacho diz o que
# foi votado: o requerimento de adiamento, a emenda, o destaque, a preferência ou o próprio texto. Só o texto da
# proposição muda o destino dela; o resto é andamento da votação.
import re as _re  # noqa: E402

# Votação acessória: requerimento, emenda, destaque, preferência, recurso, ou parte do substitutivo da outra Casa
_ACESSORIO = _re.compile(
    r"^\s*(aprovad|rejeitad)[oa]s?\s+(o|a|os|as)\s+(requerimento|emenda|destaque|prefer[eê]ncia|recurso|"
    r"parte\b|subemenda(?!\s+substitutiva)|quest[aã]o\s+de\s+ordem)", _re.I)
# Apreciação preliminar de medida provisória: admissibilidade (relevância, urgência, adequação), não aprovação
_PRELIMINAR = _re.compile(r"apreciaç[aã]o\s+preliminar|pressupostos\s+constitucionais", _re.I)
# Rejeição do próprio texto: o despacho nomeia a proposição (projeto, proposta, medida provisória, matéria)
_REJ_TEXTO = _re.compile(
    r"^\s*rejeitad[oa]s?(,\s*em\s+(primeiro|segundo|turno)[^,]*,)?\s+(o|a)\s+(projeto|proposta|medida\s+provis|"
    r"mat[eé]ria|proposiç[aã]o|mensagem|indicaç[aã]o)", _re.I)
# Códigos de plenário cujo despacho decide o objeto (os outros códigos de aprovação já nomeiam o texto: 239, Redação
# Final; 237 e 238, aprovação em comissão)
COM_OBJETO = {197, 244, 1235, 1236}


def etapa_camara_evento(cod, despacho) -> str:
    """Etapa de UM evento: o código decide a família; em aprovação ou rejeição de plenário, o despacho decide se o
    que foi votado é o texto da proposição. Despacho vazio fica com o código (rejeição sem texto ainda passa pela
    regra do mesmo dia em mudancas_camara.py)."""
    et = etapa_camara(cod)
    try:
        c = int(cod)
    except (TypeError, ValueError):
        return et
    if et not in ("aprovada_casa", "rejeitada") or c not in COM_OBJETO:
        return et
    d = _re.sub(r"\s+", " ", despacho or "").strip()
    if not d:
        return et
    if _PRELIMINAR.search(d):
        return "em_analise"
    # A Câmara aprovando o substitutivo (ou as emendas) do Senado é a deliberação final da Casa sobre o texto, que segue
    # para a sanção; rejeitar uma parte dele só mantém o texto da Câmara nessa parte
    if et == "aprovada_casa" and _re.search(r"^\s*aprovad[oa]s?\s+(o|a|os|as)\s+(parte\s+do\s+)?(substitutivo|emendas?)\s+do\s+senado", d, _re.I):
        return "aprovada_casa"
    if _ACESSORIO.search(d):
        return "em_analise"
    if et == "rejeitada":
        return "rejeitada" if _REJ_TEXTO.search(d) else "em_analise"
    # aprovação: "Aprovad..." que não é acessória nomeia o texto (projeto, substitutivo, redação final, MP, PEC em
    # turno); qualquer outra coisa ("Mantido o texto.", "Resultado. Sim: 182; Não: 182") não diz o que aconteceu
    return "aprovada_casa" if _re.match(r"^\s*aprovad", d, _re.I) else "em_analise"


def conhecido_camara(cod) -> bool:
    try:
        return int(cod) in CAMARA
    except (TypeError, ValueError):
        return False
