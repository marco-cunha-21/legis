"""Cliente do SAPL configurado para a coleta de votações nominais: pasta de cache, lista branca de campos e leitura
do cache da coleta de vereadores. O cliente em si (robots.txt, espera, cache, limpeza) está em coleta/_http.py."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from coleta._http import HostBlocked, HostSapl  # noqa: E402,F401  (os coletores importam HostBlocked daqui)

# pasta de trabalho (cache, resultados, saídas), fora do código para não versionar o cache
BASE = os.environ.get("VOTOS_MUNICIPAIS_DIR", os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "dados", "votos-municipais"))
CACHE = os.path.join(BASE, "cache")
# cache da coleta de vereadores: só leitura (robots.txt e respostas já obtidas não são pedidos de novo)
OLD_CACHE = os.path.join(os.path.dirname(BASE), "vereadores", "cache")

# Lista branca por endpoint. Tudo o que não está aqui é descartado antes de gravar.
MANTER = {
    "parlamentar": {"id", "nome_parlamentar", "fotografia", "partido"},
    "sessao": {"id", "data_inicio", "data_fim", "hora_inicio", "tipo", "numero",
               "legislatura", "sessao_legislativa", "finalizada", "iniciada", "__str__",
               "upload_ata", "upload_pauta", "url_video", "url_audio"},
    "presenca": {"id", "sessao_plenaria", "parlamentar"},
    "legislatura": {"id", "numero", "data_inicio", "data_fim", "data_eleicao", "__str__"},
    "tipo": {"id", "nome", "__str__"},
    "filiacao": {"id", "parlamentar", "partido", "data", "data_desfiliacao", "__str__"},
    "partido": {"id", "sigla", "nome", "__str__"},
    # votações
    "registro": {"id", "tipo_votacao", "numero_votos_sim", "numero_votos_nao", "numero_abstencoes",
                 "tipo_resultado_votacao", "materia", "ordem", "expediente", "data_hora", "__str__"},
    "sessaoid": {"id", "data_inicio", "tipo", "numero", "__str__"},
    "voto": {"id", "votacao", "parlamentar", "voto", "ordem", "expediente", "data_hora"},
    "materia": {"id", "tipo", "numero", "ano", "ementa", "__str__"},
    "tipomateria": {"id", "sigla", "descricao", "__str__"},
    "ordem": {"id", "sessao_plenaria", "materia", "tipo_votacao", "resultado", "votacao_aberta", "__str__"},
    "expediente": {"id", "sessao_plenaria", "materia", "tipo_votacao", "resultado", "votacao_aberta", "__str__"},
    "tiporesultado": {"id", "nome", "natureza", "__str__"},
}


class Host(HostSapl):
    def __init__(self, host, log=None):
        super().__init__(host, CACHE, MANTER, log=log, cache_antigo=OLD_CACHE, refazer_404_de_lista=True)
