"""coleta/cadastros/portal_mandatos.py: os mandatos vigentes de cada câmara contam uma vez a pessoa que a câmara cadastrou
com dois códigos (o caso que motivou: uma câmara com mais mandatos vigentes que vereadores com presença, e a página
dizendo "o cadastro pode estar atrasado"). A regra de "mesma pessoa" é a de portal/gerador/mandato_vereadores.py
(campo mesma_pessoa de vereadores-mandato.json); o script não cria regra nova.

Dados inventados, montados no próprio teste."""
import importlib.util, json
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("portal_mandatos", RAIZ / "coleta/cadastros/portal_mandatos.py")
PM = importlib.util.module_from_spec(spec); spec.loader.exec_module(PM)


