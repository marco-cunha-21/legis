"""O id do deputado estadual calculado em Python é o mesmo que o portal calcula em JavaScript."""
import importlib.util, json, shutil, subprocess
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("cadastro_estadual", RAIZ / "coleta" / "indices" / "cadastro_estadual.py")
C = importlib.util.module_from_spec(spec); spec.loader.exec_module(C)

# Formas escritas para exercitar o slug (abreviatura com ponto, cedilha e acento, caixa alta acentuada, espaço duplo e
# hífen, parêntese, apóstrofo); nenhuma é nome de parlamentar.
NOMES = ["Exa. Pumarel", "Úrbix Çolema Quentas", "Exemplo Estadual Bovar Quezzum", "ÉVORAX QUELIM", "Zé  do Pão-de-Teste",
         "Excelência Pumarel", "Teste Quivo (PX)", "Ozimar d'Ervalo"]


def test_exemplos():
    assert C.id_portal("MA", "Exa. Pumarel") == "ma-exa-pumarel"
    assert C.id_portal("SP", "Zé  do Pão-de-Teste") == "sp-ze-do-pao-de-teste"
    assert C.id_oficial("https://www.alerj.rj.gov.br/Deputados/PerfilDeputado/990599?Legislatura=20") == "990599"  # a consulta não entra
    assert C.id_oficial("https://www.al.mt.gov.br/parlamento/deputados/990597/perfil") == "990597"
    assert C.id_oficial("https://dadosabertos.almg.gov.br/api/v2/deputados/990880?formato=json") == "990880"
    assert C.id_oficial("https://www.alesc.sc.gov.br/deputados/quelvio-tarmuz") == "quelvio-tarmuz"
    assert C.id_oficial("https://aleselegis.al.se.leg.br/spl/parlamentar.aspx?id=990582") == "990582"


def test_repetido_nao_liga():
    m = C.mapa({"deputados": [{"uf": "MT", "n": "A", "u": "https://x/d/9/perfil"}, {"uf": "MT", "n": "B", "u": "https://y/d/9/perfil"},
                              {"uf": "MT", "n": "C", "u": "https://z/7"}, {"uf": "MT", "n": "D"}]})["MT"]
    assert m["oficial"] == {"7": "mt-c"} and m["repetidos"] == ["9"] and m["sem_link"] == ["mt-d"]


@pytest.mark.skipif(not shutil.which("node"), reason="sem node")
def test_igual_ao_portal():
    js = ('const norm = (s) => String(s || "").normalize("NFD").replace(/[\\u0300-\\u036f]/g, "").toLowerCase()'
          '.replace(/[^a-z0-9]+/g, " ").trim(); const slug = (s) => norm(s).replace(/ /g, "-");'
          f'console.log(JSON.stringify({json.dumps(NOMES)}.map(n => "xx-" + slug(n))));')
    saida = json.loads(subprocess.run(["node", "-e", js], capture_output=True, text=True, check=True).stdout)
    assert saida == [C.id_portal("XX", n) for n in NOMES]
