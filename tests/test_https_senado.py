"""Página e foto dos senadores em https no federal.json (portal/gerador/https_senado.py)."""
import json, subprocess, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "portal" / "gerador"))
import https_senado as H  # noqa: E402


def test_troca_so_hosts_do_senado():
    fed = {"senadores": [
        {"id": "990882", "u": "http://www25.senado.leg.br/web/senadores/senador/-/perfil/990882",
         "f": "http://www.senado.leg.br/senadores/img/fotos-oficiais/senador990882.jpg"},
        {"id": "1", "u": "https://www25.senado.leg.br/web/senadores/senador/-/perfil/1", "f": None},
        {"id": "2", "u": "http://exemplo.com.br/senado.leg.br/x", "f": "http://senado.leg.br.exemplo.com/f.jpg"}],
        "deputados": [{"id": 9, "u": "http://www.camara.leg.br/x"}]}
    assert H.normalizar(fed) == 2
    s = fed["senadores"]
    assert s[0]["u"] == "https://www25.senado.leg.br/web/senadores/senador/-/perfil/990882"
    assert s[0]["f"] == "https://www.senado.leg.br/senadores/img/fotos-oficiais/senador990882.jpg"
    assert s[1]["u"].startswith("https://") and s[1]["f"] is None
    # outro host, mesmo com "senado.leg.br" no caminho ou no meio do nome, não é tocado
    assert s[2]["u"] == "http://exemplo.com.br/senado.leg.br/x" and s[2]["f"] == "http://senado.leg.br.exemplo.com/f.jpg"
    assert fed["deputados"][0]["u"] == "http://www.camara.leg.br/x"
    assert H.normalizar(fed) == 0   # idempotente


def test_linha_de_comando_regrava_o_arquivo(tmp_path):
    arq = tmp_path / "federal.json"
    arq.write_text(json.dumps({"senadores": [{"id": "990582", "u": "http://www25.senado.leg.br/web/senadores/senador/-/perfil/990582"}], "deputados": []}))
    r = subprocess.run([sys.executable, str(Path(H.__file__)), str(arq)], check=True, capture_output=True, text=True)
    assert r.stdout.startswith("1 ")
    assert json.loads(arq.read_text())["senadores"][0]["u"].startswith("https://www25.senado.leg.br/")
