"""Causa de afastamento ligada à saúde ou à família da pessoa não é publicada por pessoa (docs/privacidade.md).

Uma regra só para os três caminhos: o municipal (portal/gerador/mandato_vereadores.py), o Senado (cadastro de
cadeiras, carreira, votos nominais) e o pacote de dados. O afastamento continua visível, com data; o que sai é o tipo.

No Senado as licenças formam uma lista fechada (saúde, particular, gestante, paternidade ou adoção). Se só as de
saúde e de família virassem "Licença", a particular, mantida, deixaria o leitor deduzir por exclusão o tipo das
outras. Por isso, no Senado, toda licença vira o mesmo rótulo; missão e representação, que são atividade do mandato,
ficam como estão.
"""
from __future__ import annotations

import re

# Tipo de afastamento que é dado de saúde ou de família da pessoa.
RE_CAUSA_PESSOAL = re.compile(r"sa[uú]de|m[eé]dic|doen[cç]|atestado|hospital|enferm|maternidade|paternidade|gestant|"
                              r"gravidez|parto\b|ado[cç][aã]o|adotante", re.I)
RE_LICENCA_PARTICULAR = re.compile(r"licen[cç]a\s+particular", re.I)
RE_LICENCA = re.compile(r"licen[cç]a", re.I)

ROTULO_LICENCA = "Licença"
ROTULO_AFASTAMENTO = "Afastamento"

# Códigos de voto do Senado que dizem o tipo de licença. No voto individual viram LIC, do mesmo grupo
# (ausência justificada): a presença e as contas por grupo não mudam.
CODIGOS_VOTO_LICENCA = frozenset({"LS", "LP", "LG", "LAP"})
CODIGO_VOTO_LICENCA = "LIC"


def eh_pessoal(causa) -> bool:
    """A causa é de saúde ou de família (a regra do municipal)."""
    return bool(causa) and isinstance(causa, str) and bool(RE_CAUSA_PESSOAL.search(causa))


def causa_publica(causa):
    """A causa de saída ou de afastamento como pode sair por pessoa no caminho do Senado.

    Saúde, gestante, maternidade, paternidade, adoção e licença particular viram "Licença" quando a causa é uma
    licença (ou um código de licença) e "Afastamento" quando não é. Qualquer outra causa (renúncia, falecimento,
    cargo no Executivo, missão) volta igual. None e texto vazio voltam iguais."""
    if not causa or not isinstance(causa, str):
        return causa
    if causa.strip().upper() in CODIGOS_VOTO_LICENCA:
        return ROTULO_LICENCA
    if eh_pessoal(causa) or RE_LICENCA_PARTICULAR.search(causa):
        return ROTULO_LICENCA if RE_LICENCA.search(causa) else ROTULO_AFASTAMENTO
    return causa


def licenca_publica(tipo, sigla=None):
    """(tipo, sigla) de uma licença de /senador/{codigo}/licencas como pode sair por pessoa.

    A descrição nem sempre diz o tipo: o Senado publica "Licença (até a 120 dias)" com a sigla
    LICENCA_SAUDE_ATE_120D. Por isso a sigla também é lida. Licença de saúde, de família ou particular volta como
    ("Licença", None); missão e as outras voltam iguais."""
    s = sigla.replace("_", " ") if isinstance(sigla, str) else ""
    if causa_publica(tipo) == tipo and not eh_pessoal(s) and not re.search(r"particular", s, re.I):
        return tipo, sigla
    if RE_LICENCA.search(tipo or "") or RE_LICENCA.search(s):
        return ROTULO_LICENCA, None
    return ROTULO_AFASTAMENTO, None


def codigo_voto_publico(codigo):
    """Código de voto do Senado como sai por senador: LS, LP, LG e LAP viram LIC; os outros voltam iguais."""
    return CODIGO_VOTO_LICENCA if codigo in CODIGOS_VOTO_LICENCA else codigo
