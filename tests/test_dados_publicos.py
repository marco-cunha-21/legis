"""dados/ no repositório público: o manifesto confere com os arquivos da
amostra, e o dicionário está em dia com o empacotador, que é a fonte dele."""
from __future__ import annotations

import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]


def test_manifesto_confere_com_a_amostra():
    m = json.loads((RAIZ / "dados" / "manifesto.json").read_text(encoding="utf-8"))
    listados = {a["arquivo"] for a in m["no_repositorio"]}
    presentes = {f"amostra/{p.name}" for p in (RAIZ / "dados" / "amostra").iterdir() if p.is_file()}
    assert listados == presentes
    for a in m["no_repositorio"]:
        b = (RAIZ / "dados" / a["arquivo"]).read_bytes()
        assert len(b) == a["bytes"], a["arquivo"]
        assert hashlib.sha256(b).hexdigest() == a["sha256"], a["arquivo"]


def test_readme_de_dados_lista_os_arquivos_da_amostra():
    leia = (RAIZ / "dados" / "README.md").read_text(encoding="utf-8")
    linha = next(l for l in leia.splitlines() if l.startswith("| `amostra/` |"))
    presentes = sorted(p.name for p in (RAIZ / "dados" / "amostra").iterdir() if p.is_file())
    extenso = {2: "dois", 3: "três", 4: "quatro", 5: "cinco", 6: "seis"}
    assert f"{extenso[len(presentes)]} arquivos agregados" in linha
    assert all(f"`{n}`" in linha for n in presentes)


def test_dicionario_em_dia_com_o_empacotador():
    r = subprocess.run([sys.executable, str(RAIZ / "scripts" / "gerar_dicionario.py"), "--conferir"],
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


def _tabela_do_readme() -> dict[str, str]:
    """A tabela de docs/numeros.md, medida -> valor."""
    leia = (RAIZ / "docs" / "numeros.md").read_text(encoding="utf-8")
    secao = leia.split("## Contagens", 1)[1].split("\n## ", 1)[0]
    linhas = [l for l in secao.splitlines() if l.startswith("| ") and not l.startswith("| medida") and "---" not in l]
    return {l.split("|")[1].strip(): l.split("|")[2].strip() for l in linhas}


def test_numeros_do_readme_saem_da_amostra():
    """Cada número da tabela de docs/numeros.md é o do arquivo da amostra citado na linha."""
    t = _tabela_do_readme()
    fmt = lambda n: f"{n:,}".replace(",", ".")
    amostra = lambda nome: json.loads((RAIZ / "dados" / "amostra" / nome).read_text(encoding="utf-8"))
    r = amostra("votos-municipais-resumo.json")
    assert t["votações nominais municipais com voto individual"] == fmt(r["votacoes"])
    assert t["registros de voto nessas votações"] == f"{fmt(r['registros_de_voto'])}, dos quais {fmt(r['votos'])} votos"
    assert t["votações em que os votos não somam o placar"].startswith(f"{r['placar_diverge']} (")
    v = amostra("vereadores-resumo.json")
    assert t["vereadores em exercício"] == fmt(v["vereadores"])
    assert t["câmaras com vereador na ficha"] == fmt(v["camaras"])
    ct = amostra("votos-municipais-indice-meta.json")["contagens"]
    assert t["câmaras consultadas para votação"] == fmt(ct["camaras"])
    assert t["câmaras com votação nominal"] == fmt(ct["camaras_com_nominal"])
    p = {f["nome"]: f for f in amostra("painel.json")["frentes"]}
    m = p["Câmaras municipais"]
    assert t["municípios sondados"] == fmt(m["fonte_identificada"]["de"])
    assert t["câmaras com SAPL achado"] == fmt(m["fonte_identificada"]["n"])
    assert t["câmaras com acervo baixado"] == fmt(m["coleta"]["n"])
    assert t["vereadores em exercício nas câmaras com acervo"] == fmt(m["indexacao"]["n"])
    c, s = p["Câmara dos Deputados"], p["Senado Federal"]
    assert t["Câmara dos Deputados"] == f"{fmt(c['coleta']['n'])} votações e {fmt(c['organizacao']['n'])} registros de voto individual"
    assert t["Senado"] == f"{fmt(s['coleta']['n'])} votações nominais, {fmt(s['organizacao']['n'])} discursos"


def test_definicoes_do_readme_batem_com_a_amostra():
    """As ressalvas da tabela (registros que não são voto, o total antigo da Câmara, a sincronização do Senado) vêm
    dos mesmos arquivos que os números."""
    leia = (RAIZ / "docs" / "numeros.md").read_text(encoding="utf-8")
    linha = lambda inicio: next(l for l in leia.splitlines() if l.startswith(f"| {inicio} |"))
    fmt = lambda n: f"{n:,}".replace(",", ".")
    amostra = lambda nome: json.loads((RAIZ / "dados" / "amostra" / nome).read_text(encoding="utf-8"))
    r = amostra("votos-municipais-resumo.json")
    assert f"os outros {fmt(r['registros_de_voto'] - r['votos'])} registros são Não Votou ou Ausente" in linha("registros de voto nessas votações")
    nominais = linha("votações nominais municipais com voto individual")
    assert f"ficam fora {r['votacoes_simbolicas_com_voto']} marcadas como simbólica e {r['votacoes_leitura_com_voto']} como leitura, " \
           f"e {r['votacoes_secretas_sem_voto']} marcadas como secretas" in nominais
    p = {f["nome"]: f for f in amostra("painel.json")["frentes"]}
    c = p["Câmara dos Deputados"]
    camara = linha("Câmara dos Deputados")
    assert f"dos quais {fmt(c['indexacao']['n'])} são votos válidos de plenário" in camara
    assert c["organizacao"]["n"] > c["indexacao"]["n"]
    antigo = c["organizacao"]["unidade"].rsplit(" ", 1)[1]
    assert f"o total era {antigo} |" in camara
    assert "sincronizando" in p["Senado Federal"]["coleta"]["unidade"] and "sincronização em curso" in linha("Senado")
    # a regra dos 1.574 é a que o painel define, não a das 5 sessões
    regra = re.search(r"\((presença em sessão desde \d\d/\d\d/\d{4})\)", p["Câmaras municipais"]["indexacao"]["unidade"]).group(1)
    acervo = linha("vereadores em exercício nas câmaras com acervo")
    assert regra in acervo and "não pela regra das 5 sessões" in acervo and "a mesma regra" not in acervo
    assert "a mesma regra da linha acima" not in linha("câmaras consultadas para votação")
    assert '"câmaras com vereador na ficha"' in linha("câmaras consultadas para votação")
    # conferido_em do painel e a data de leitura das contagens da Câmara estão explicados em docs/numeros.md
    assert p["Câmara dos Deputados"]["coleta"]["unidade"].endswith("lidos em 15/11/2026)")
    assert f"traz `conferido_em` {'/'.join(reversed(amostra('painel.json')['conferido_em'].split('-')))}" in leia


def test_camaras_sem_votacao_nominal_somam_as_consultadas():
    """As câmaras consultadas sem votação nominal, como a linha de docs/numeros.md as divide, são as do arquivo, e a divisão
    fecha com o total consultado (uma câmara com status ok só tem voto em votação de tipo não nominal)."""
    leia = (RAIZ / "docs" / "numeros.md").read_text(encoding="utf-8")
    linha = next(l for l in leia.splitlines() if l.startswith("| câmaras com votação nominal |"))
    ct = json.loads((RAIZ / "dados" / "amostra" / "votos-municipais-indice-meta.json").read_text(encoding="utf-8"))["contagens"]
    st = ct["por_status"]
    assert (f"das outras, {st['so_simbolicas']} só têm votação simbólica, {ct['camaras_so_com_tipo_nao_nominal']} tem voto por "
            f"vereador só em votação marcada com outro tipo (simbólica, leitura ou secreta), {st['sem_votacao_registrada']} não "
            f"registram votação e {st['inacessivel']} estavam inacessíveis") in linha
    assert st["ok"] == ct["camaras_com_nominal"] + ct["camaras_so_com_tipo_nao_nominal"]
    assert ct["camaras_com_nominal"] + ct["camaras_so_com_tipo_nao_nominal"] + st["so_simbolicas"] \
        + st["sem_votacao_registrada"] + st["inacessivel"] == ct["camaras"]


def test_verificacoes_usa_o_total_do_readme_e_explica_o_antigo():
    fmt = lambda n: f"{n:,}".replace(",", ".")
    r = json.loads((RAIZ / "dados" / "amostra" / "votos-municipais-resumo.json").read_text(encoding="utf-8"))
    doc = (RAIZ / "docs" / "verificacoes.md").read_text(encoding="utf-8")
    antigo = r["votacoes"] + r["votacoes_simbolicas_com_voto"] + r["votacoes_leitura_com_voto"] + r["votacoes_secretas_sem_voto"]
    assert f"são {fmt(r['votacoes'])} votações nominais com voto individual, e em {r['placar_diverge']} " in doc
    assert (f"({fmt(r['votacoes'])} + {r['votacoes_simbolicas_com_voto']} + {r['votacoes_leitura_com_voto']} + "
            f"{r['votacoes_secretas_sem_voto']} = {fmt(antigo)})") in doc
    assert r["verificacao"]["placar_conferido"] == r["votacoes"] and r["verificacao"]["placar_diverge"] == r["placar_diverge"]


def test_pacote_de_dados_declara_a_licenca_dos_dados():
    src = (RAIZ / "coleta" / "dados_abertos" / "empacotar.py").read_text(encoding="utf-8")
    assert '"licenca": "CC-BY-4.0"' in src
    assert "CC BY 4.0" in (RAIZ / "CITATION.cff").read_text(encoding="utf-8")


def test_numeros_do_readme_tem_origem_conferida():
    """O README só cita número que está num texto conferido: docs/numeros.md e pesquisa/RESULTADOS.md (que
    pesquisa/reproduzir.py confere contra os arquivos) ou docs/fontes.md (esperas e códigos dos coletores). Bloco de
    código, link e selo ficam de fora."""
    leia = (RAIZ / "README.md").read_text(encoding="utf-8")
    leia = re.sub(r"```.*?```", "", leia, flags=re.S)
    leia = re.sub(r"\]\([^)]*\)|https?://\S+|`[^`]*`", "", leia)
    origem = "".join((RAIZ / a).read_text(encoding="utf-8")
                     for a in ("docs/numeros.md", "pesquisa/RESULTADOS.md", "docs/fontes.md"))
    numeros = set(re.findall(r"\d{1,3}(?:\.\d{3})+|\d+,\d+|\b\d{2,}\b", leia))
    assert numeros, "o README deveria citar números"
    faltam = sorted(n for n in numeros if not re.search(rf"(?<![\d.,]){re.escape(n)}(?![\d]|[.,]\d)", origem))
    assert not faltam, faltam
