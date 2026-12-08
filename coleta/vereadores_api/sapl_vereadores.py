"""Cliente do SAPL configurado para a lista de vereadores em exercício: pasta de cache e lista branca de campos. O
cliente em si (robots.txt, espera, cache, limpeza) está em coleta/_http.py."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from coleta._http import HostBlocked, HostSapl  # noqa: E402,F401  (os coletores importam HostBlocked daqui)

# pasta de trabalho (cache, resultados, saídas), fora do código para não versionar o cache
BASE = os.environ.get("VEREADORES_DIR", os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "dados", "vereadores-api"))
CACHE = os.path.join(BASE, "cache")

# Lista branca por endpoint. Tudo o que não está aqui é descartado antes de gravar.
MANTER = {
    "parlamentar": {"id", "nome_parlamentar", "fotografia", "partido"},
    "sessao": {"id", "data_inicio", "data_fim", "hora_inicio", "tipo", "numero",
               "legislatura", "sessao_legislativa", "finalizada", "iniciada", "__str__"},
    "presenca": {"id", "sessao_plenaria", "parlamentar"},
    "legislatura": {"id", "numero", "data_inicio", "data_fim", "data_eleicao", "__str__"},
    "tipo": {"id", "nome", "__str__"},
    "filiacao": {"id", "parlamentar", "partido", "data", "data_desfiliacao", "__str__"},
    "partido": {"id", "sigla", "nome", "__str__"},
}


class Host(HostSapl):
    def __init__(self, host, log=None):
        super().__init__(host, CACHE, MANTER, log=log)
