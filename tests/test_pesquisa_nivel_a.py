"""Conferência de consistência dos resultados congelados (pesquisa/README.md):
os números publicados batem com as contagens gravadas em pesquisa/resultados/,
os da tabela de pesquisa/RESULTADOS.md são os desses arquivos, cada conferência
falha quando o arquivo ou o RESULTADOS.md é alterado, e o detector de divergência do
registro alinhado dispara no caso em que tem de disparar.

Roda em CPU, sem rede e sem modelo. É o que a CI roda em cada commit.
"""
from __future__ import annotations

import importlib.util
import random
from pathlib import Path

import pytest

from legis import registro_alinhado as ra
from legis.suite import mcnemar_exato

RAIZ = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("reproduzir", RAIZ / "pesquisa" / "reproduzir.py")
R = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(R)


def test_sha256_dos_resultados_confere():
    linhas = R.conferir_sha256()
    assert linhas, "SHA256SUMS vazio"
    assert all(x["bate"] for x in linhas), [x["arquivo"] for x in linhas if not x["bate"]]


@pytest.mark.parametrize("bloco", [b.__name__ for b in R.BLOCOS])
def test_numero_recalculado_bate_com_o_gravado(bloco):
    for x in getattr(R, bloco)():
        assert x["bate"], x["numero"]


def _resultados_alterados(tmp_path, monkeypatch, rel, mudar):
    """Cópia de pesquisa/resultados/ com um arquivo alterado por `mudar`, e R lendo dela."""
    import json
    import shutil
    dst = tmp_path / "resultados"
    shutil.copytree(R.RES, dst)
    d = json.loads((dst / rel).read_text(encoding="utf-8"))
    mudar(d)
    (dst / rel).write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(R, "RES", dst)


def test_controle_positivo_pareado_congelado_alterado_falha(tmp_path, monkeypatch):
    """O teste do sinal por sessão é comparado com o arquivo congelado, e não com ele mesmo."""
    def mudar(d):
        d["por_sessao"]["hotwords_pior"] += 1
    _resultados_alterados(tmp_path, monkeypatch, "senado/benchmark-pareado.json", mudar)
    falhas = [l["numero"] for l in R.benchmark_senado() if not l["bate"]]
    assert len(falhas) == 1 and "por sessão" in falhas[0]


def test_controle_positivo_benchmark_alterado_quebra_o_pareado(tmp_path, monkeypatch):
    """Uma inserção a mais num quarto do conjunto pareado muda o WER e o arquivo congelado deixa de bater."""
    def mudar(d):
        q = next(q for q in R.quartos_mesma_referencia(d))
        q["hotwords"]["insercoes"] += 1
    _resultados_alterados(tmp_path, monkeypatch, "senado/benchmark.json", mudar)
    falhas = [l["numero"] for l in R.benchmark_senado() if not l["bate"]]
    assert any("mesma referência, hotwords" in f for f in falhas)


def _readme_alterado(tmp_path, monkeypatch, antes, depois):
    """Cópia do texto conferido (pesquisa/RESULTADOS.md ou, para a tabela do acervo, docs/numeros.md) com um trecho
    trocado, e R lendo dela."""
    atributo = "README" if antes in R.README.read_text(encoding="utf-8") else "NUMEROS"
    original = getattr(R, atributo)
    texto = original.read_text(encoding="utf-8")
    assert antes in texto, antes
    novo = tmp_path / original.name
    novo.write_text(texto.replace(antes, depois, 1), encoding="utf-8")
    monkeypatch.setattr(R, atributo, novo)


def test_tabela_de_pesquisa_do_readme_tem_as_linhas_conferidas():
    t = R.tabela_pesquisa_readme()
    for chave in ("Benchmark do", "Registro taquigráfico", "Diarização sem", "Alinhamento forçado"):
        assert chave in t, sorted(t)
    numeros = R.readme()
    assert len(numeros) >= 9 and all(x["bate"] for x in numeros), [x["numero"] for x in numeros if not x["bate"]]


@pytest.mark.parametrize("antes,depois,trecho", [
    ("(11,17% contra 8,09%)", "(11,17% contra 8,10%)", "contra 8,09%"),
    ("piora 16 das 19 sessões", "piora 17 das 19 sessões", "piora 16 das 19"),
    ("31 de 31 remoções", "30 de 31 remoções", "31 de 31 remoções"),
    ("de 2.116 para 1.859", "de 2.116 para 1.869", "para 1.859"),
    ("32 de 11.163 palavras", "33 de 11.163 palavras", "32 de 11.163"),
    ("acerta 54% das", "acerta 55% das", "acerta 54%"),
    ("remoções vão de 448 para 1.070", "remoções vão de 448 para 1.007", "para 1.070"),
    ("nome trocado 0,63)", "nome trocado 0,93)", "nome trocado 0,63"),
    ("custo do alinhamento é 0,17", "custo do alinhamento é 0,71", "é 0,17"),
])
def test_controle_positivo_readme_alterado_falha(tmp_path, monkeypatch, antes, depois, trecho):
    """Um número do README que deixa de ser o do arquivo congelado faz a linha falhar, e só ela."""
    _readme_alterado(tmp_path, monkeypatch, antes, depois)
    falhas = [x["numero"] for x in R.readme() if not x["bate"]]
    assert len(falhas) == 1 and trecho in falhas[0], falhas


def test_controle_positivo_p_de_goiania_alterado_no_readme_falha(tmp_path, monkeypatch):
    _readme_alterado(tmp_path, monkeypatch, "p = 0,01182", "p = 0,01183")
    falhas = [x["numero"] for x in R.mcnemar_goiania() if not x["bate"]]
    assert len(falhas) == 1 and "2 sessões" in falhas[0]


def test_benchmark_compara_na_mesma_referencia():
    d = R._ler("senado/benchmark.json")
    qs = R.quartos_mesma_referencia(d)
    assert 0 < len(qs) < len(d["quartos"])
    assert all(q["semprompt"]["palavras_referencia"] == q["hotwords"]["palavras_referencia"] for q in qs)


def test_mcnemar_exato_valores_conhecidos():
    assert round(mcnemar_exato(4, 16), 5) == 0.01182
    assert round(mcnemar_exato(4, 10), 3) == 0.180
    assert mcnemar_exato(0, 0) == 1.0
    assert mcnemar_exato(3, 3) == 1.0


# Texto inventado, sem nome de pessoa: só serve de régua para o alinhamento.
_VOCAB = ("projeto lei sessao votacao comissao relatorio parecer emenda plenario materia pauta ordem dia "
          "requerimento urgencia aprovado rejeitado turno discussao encerrada orcamento receita despesa "
          "municipio estado uniao saude educacao transporte agua energia escola hospital estrada ponte").split()


def _texto(n: int, semente: int) -> list[str]:
    rng = random.Random(semente)
    return [rng.choice(_VOCAB) + str(rng.randrange(50)) for _ in range(n)]


def _ouvidas(palavras: list[str]) -> list[tuple[str, float, float]]:
    return [(w, i * 0.4, i * 0.4 + 0.35) for i, w in enumerate(palavras)]


def test_controle_negativo_registro_igual_a_fala_nao_diverge():
    fala = _texto(400, 1)
    r = ra.alinhar(fala, _ouvidas(fala), L=10)
    assert r["divergencias"] == []
    assert r["palavras_com_tempo"] == r["palavras_no_trecho"] == 400


def test_controle_positivo_insercao_no_registro_vira_escrito_nao_ouvido():
    fala = _texto(400, 2)
    inserida = _texto(25, 99)
    registro = fala[:200] + inserida + fala[200:]
    r = ra.alinhar(registro, _ouvidas(fala), L=10)
    tipos = [(d["tipo"], d["registro"]) for d in r["divergencias"]]
    assert ("escrito_nao_ouvido", (200, 225)) in tipos


def test_controle_positivo_remocao_do_registro_vira_falado_nao_registrado():
    fala = _texto(400, 3)
    registro = fala[:150] + fala[180:]
    r = ra.alinhar(registro, _ouvidas(fala), L=10)
    tipos = [(d["tipo"], d["fala"]) for d in r["divergencias"]]
    assert ("falado_nao_registrado", (150, 180)) in tipos


def test_edicao_menor_que_L_nao_dispara():
    """O limite do critério, escrito no protocolo: edição curta não é
    detectada com L = 10. Este teste fixa o limite em vez de escondê-lo."""
    fala = _texto(400, 4)
    registro = fala[:200] + _texto(5, 77) + fala[200:]
    r = ra.alinhar(registro, _ouvidas(fala), L=10)
    assert r["divergencias"] == []


def test_cada_linha_da_tabela_de_pesquisa_diz_de_que_arquivo_sai():
    """A última coluna é um arquivo congelado de pesquisa/resultados/ (com sha256) ou o rótulo do que não tem arquivo."""
    congelados = {l.split(maxsplit=1)[1].lstrip("*") for l in (R.RES / "SHA256SUMS").read_text(encoding="utf-8").splitlines() if l.strip()}
    t = R.tabela_pesquisa_readme()
    sem_arquivo = []
    for chave, linha in t.items():
        arquivo = linha.rstrip().rstrip("|").rsplit("|", 1)[1].strip()
        if arquivo == "texto do registro, sem arquivo":
            sem_arquivo.append(chave)
            continue
        assert arquivo.startswith("`pesquisa/resultados/") and arquivo.endswith("`"), (chave, arquivo)
        assert arquivo.strip("`").removeprefix("pesquisa/resultados/") in congelados, arquivo
    assert sem_arquivo == ["Correção de"]


# Experimento 1: as curvas são refeitas das pontuações por janela; cada controle muda um número e a linha falha.

def _falhas_exp1() -> list[str]:
    return [x["numero"] for x in R.experimento1() if not x["bate"]]


def test_experimento1_refeito_das_janelas_bate():
    linhas = R.experimento1()
    assert len(linhas) == 16 and all(x["bate"] for x in linhas), [x["numero"] for x in linhas if not x["bate"]]


def test_controle_positivo_experimento1_pontuacao_de_janela_alterada_falha(tmp_path, monkeypatch):
    """Uma janela intacta do teste com pontuação mais alta muda a AUC refeita, e o resultado gravado deixa de bater."""
    def mudar(d):
        j = next(j for q in d["quartos"] for j in q["intacto"]["janelas"] if not j["borda"] and j["pontuacao"] is not None)
        j["pontuacao"] = 0.0
    _resultados_alterados(tmp_path, monkeypatch, "senado/experimento1-teste.json", mudar)
    falhas = _falhas_exp1()
    assert falhas and all("teste" in f for f in falhas)
    assert any("teste, todas: AUC" in f for f in falhas)


def test_controle_positivo_experimento1_auc_gravada_alterada_falha(tmp_path, monkeypatch):
    def mudar(d):
        d["resultado"]["curva"]["nome_trocado"]["auc"] = 0.91
    _resultados_alterados(tmp_path, monkeypatch, "senado/experimento1-teste.json", mudar)
    falhas = _falhas_exp1()
    assert len(falhas) == 1 and "teste, nome_trocado" in falhas[0]


def test_controle_positivo_experimento1_veredito_gravado_alterado_falha(tmp_path, monkeypatch):
    def mudar(d):
        d["veredito"] = "sobrevive"
    _resultados_alterados(tmp_path, monkeypatch, "senado/experimento1-teste.json", mudar)
    falhas = _falhas_exp1()
    assert len(falhas) == 1 and "teste: veredito" in falhas[0]


def test_controle_positivo_experimento1_limiar_do_teste_diferente_do_desenvolvimento_falha(tmp_path, monkeypatch):
    def mudar(d):
        d["resultado"]["roteamento"]["limiar"] += 0.01
    _resultados_alterados(tmp_path, monkeypatch, "senado/experimento1-dev.json", mudar)
    falhas = _falhas_exp1()
    assert any("teste: limiar reusado" in f for f in falhas)
    assert any("desenvolvimento: limiar" in f for f in falhas)


def test_derivacao_do_experimento1_tira_texto_do_registro_e_caminho_de_maquina():
    """Com dado inventado: as chaves de texto saem da edição, o estado de energia sai do topo, o caminho vira
    relativo, e nenhum número muda."""
    import importlib.util as iu
    spec = iu.spec_from_file_location("derivar", RAIZ / "pesquisa" / "scripts" / "derivar_experimento1.py")
    D = iu.module_from_spec(spec)
    spec.loader.exec_module(D)
    casa = "/" + "Users" + "/fulano/"
    orig = {
        "energia_pmset_informativo": "sleep prevented by algum-processo",
        "procedencia": {"x": {"caminho": casa + "trabalho/repo/scripts/a.py", "sha256": "ab" * 32}},
        "ambiente": {"modelo_caminho": casa + ".cache/modelo"},
        "quartos": [{"quarto": "q1", "edicoes": [{
            "tipo": "frase_apagada", "id": "q1:frase_apagada:0", "a": 3, "b": 20, "tempo": [1.5, 9.0],
            "original": "texto inventado do registro", "texto_novo": "", "novas": ["palavra"],
            "janelas_editadas": [0], "pontuacoes": [{"k": 0, "borda": False, "pontuacao": -0.5}]}]}],
    }
    d = D.derivar(orig)
    e = d["quartos"][0]["edicoes"][0]
    assert not {"original", "texto_novo", "novas"} & set(e)
    assert (e["a"], e["b"], e["tempo"], e["pontuacoes"]) == (3, 20, [1.5, 9.0], [{"k": 0, "borda": False, "pontuacao": -0.5}])
    assert "energia_pmset_informativo" not in d
    assert d["procedencia"]["x"] == {"caminho": "scripts/a.py", "sha256": "ab" * 32}
    assert d["ambiente"]["modelo_caminho"] == "~/.cache/modelo"
    assert "original" in orig["quartos"][0]["edicoes"][0], "o original não pode ser alterado"


def test_cada_linha_da_tabela_de_pesquisa_tem_rotulo_de_forca():
    """A coluna "força" começa por um dos três rótulos; o que não tem arquivo nunca é rotulado acima de "sem arquivo"."""
    for chave, linha in R.tabela_pesquisa_readme().items():
        celulas = [c.strip() for c in linha.strip().strip("|").split("|")]
        forca, arquivo = celulas[2], celulas[-1]
        assert forca.split(" ", 1)[0].rstrip(":") in ("pré-registrado", "exploratório", "sem"), (chave, forca)
        if arquivo == "texto do registro, sem arquivo":
            assert forca.startswith("sem arquivo"), (chave, forca)


def test_controle_positivo_nomes_por_sessao_no_readme_alterado_falha(tmp_path, monkeypatch):
    """O teste pareado dos nomes é refeito de benchmark.json; o README com outro p faz a linha falhar."""
    _readme_alterado(tmp_path, monkeypatch, "teste do sinal p = 0,0020", "teste do sinal p = 0,0200")
    falhas = [l["numero"] for l in R.benchmark_senado() if not l["bate"]]
    assert len(falhas) == 1 and "nomes por sessão" in falhas[0]


def test_controle_positivo_16_a_4_alterado_no_readme_falha(tmp_path, monkeypatch):
    _readme_alterado(tmp_path, monkeypatch, "16 a 4 nas 20", "15 a 4 nas 20")
    falhas = [x["numero"] for x in R.mcnemar_goiania() if not x["bate"]]
    assert len(falhas) == 1 and "16 a 4" in falhas[0]


@pytest.mark.parametrize("antes,depois,chave", [
    ("| morreu | exploratório:", "| morreu | pré-registrado:", "Alinhamento forçado"),
    ("| medido | exploratório |", "| medido | pré-registrado |", "Benchmark do"),
    ("Sem arquivo, à parte", "Exploratório, à parte", "Goiânia"),
])
def test_controle_positivo_rotulo_de_forca_trocado_falha(tmp_path, monkeypatch, antes, depois, chave):
    _readme_alterado(tmp_path, monkeypatch, antes, depois)
    falhas = [x["numero"] for x in R.forca_readme() if not x["bate"]]
    assert len(falhas) == 1 and chave in falhas[0], falhas


@pytest.mark.parametrize("antes,depois,trecho", [
    ("| 129.304 |", "| 129.305 |", "129.304"),
    ("| 1.190 |", "| 1.191 |", "1.190"),
    ("decodificar) morreu:", "decodificar) passou:", "morreu"),
    ("os outros 106.074 registros", "os outros 106.075 registros", "106.074"),
    ("o total era 1.604.982", "o total era 1.604.983", "1.604.982"),
    ("44 não registram votação", "45 não registram votação", "44"),
    ("e 42 como leitura", "e 43 como leitura", "42"),
    ("1 tem voto por vereador só em", "2 tem voto por vereador só em", "tem voto por vereador"),
])
def test_controle_positivo_painel_e_prosa_do_readme(tmp_path, monkeypatch, antes, depois, trecho):
    _readme_alterado(tmp_path, monkeypatch, antes, depois)
    falhas = [x["numero"] for x in R.painel_readme() if not x["bate"]]
    assert len(falhas) == 1 and trecho in falhas[0], falhas


def test_controle_positivo_limite_da_correcao_pelo_som(tmp_path, monkeypatch):
    assert all(x["bate"] for x in R.limite_da_correcao_pelo_som())
    _readme_alterado(tmp_path, monkeypatch, "contra o limite de 5%", "contra o limite de 10%")
    assert not any(x["bate"] for x in R.limite_da_correcao_pelo_som())


@pytest.mark.parametrize("ficha,antes,depois", [
    ("vies-no-decodificador", "229 regiões de 6 sessões", "229 regiões de 8 sessões"),
    ("correcao-pelo-som", "31 quartos novos de 7 sessões", "31 quartos novos de 9 sessões"),
])
def test_controle_positivo_sessoes_nas_fichas(tmp_path, monkeypatch, ficha, antes, depois):
    assert len(R.sessoes_nas_fichas()) == 2 and all(x["bate"] for x in R.sessoes_nas_fichas())
    for nome in ("vies-no-decodificador", "correcao-pelo-som"):
        (tmp_path / nome).mkdir()
        texto = (R.FICHAS / nome / "README.md").read_text(encoding="utf-8")
        if nome == ficha:
            assert antes in texto, antes
            texto = texto.replace(antes, depois, 1)
        (tmp_path / nome / "README.md").write_text(texto, encoding="utf-8")
    monkeypatch.setattr(R, "FICHAS", tmp_path)
    falhas = [x["numero"] for x in R.sessoes_nas_fichas() if not x["bate"]]
    assert len(falhas) == 1, falhas


@pytest.mark.parametrize("antes,depois,chave", [
    ("| morreu | sem arquivo", "| medido | sem arquivo", "estado de \"Correção de\""),
    ("| 07/10/2026 |", "| 08/10/2026 |", "data de \"Diarização sem\""),
    ("| 22/11/2026 |", "| 23/11/2026 |", "data de \"Benchmark do\""),
    ("| 30/11/2026 |", "| 01/12/2026 |", "data de \"Recuperação de\""),
    ("| passou | pré-registrado", "| sobreviveu | pré-registrado", "estado de \"Recuperação de\""),
])
def test_controle_positivo_estado_e_data_trocados_falham(tmp_path, monkeypatch, antes, depois, chave):
    assert all(x["bate"] for x in R.estado_e_data_readme())
    _readme_alterado(tmp_path, monkeypatch, antes, depois)
    falhas = [x["numero"] for x in R.estado_e_data_readme() if not x["bate"]]
    assert len(falhas) == 1 and chave in falhas[0], falhas


def test_derivacao_dos_oradores_troca_convidado_e_mantem_parlamentar():
    """Com nomes inventados: quem não é parlamentar vira CONVIDADO n por quarto; parlamentar e presidência ficam."""
    import importlib.util as iu
    spec = iu.spec_from_file_location("derivar_oradores", RAIZ / "pesquisa" / "scripts" / "derivar_oradores.py")
    D = iu.module_from_spec(spec)
    spec.loader.exec_module(D)
    nomes = {"SENADORA EXEMPLO", "SENADOR MODELO"}
    d = {"quartos": [{"quarto": "q1", "oradores": ["SENADORA EXEMPLO", "FULANO PRIVADO", "BELTRANA PRIVADA",
                                                   "PRESIDENTE: Senador Modelo"], "wer": 0.1}]}
    out = D.derivar(d, nomes)["quartos"][0]
    assert out["oradores"] == ["SENADORA EXEMPLO", "CONVIDADO 1", "CONVIDADO 2", "PRESIDENTE: Senador Modelo"]
    assert out["wer"] == 0.1


def test_benchmark_publicado_so_tem_parlamentar_ou_convidado():
    """Todo orador do arquivo publicado é parlamentar do cadastro (ou da lista declarada) ou CONVIDADO n."""
    import importlib.util as iu
    spec = iu.spec_from_file_location("derivar_oradores", RAIZ / "pesquisa" / "scripts" / "derivar_oradores.py")
    D = iu.module_from_spec(spec)
    spec.loader.exec_module(D)
    nomes = D.parlamentares(RAIZ / "dados" / "cidades" / "senado.yaml")
    for q in R._ler("senado/benchmark.json")["quartos"]:
        for o in q.get("oradores", []):
            nome = o.split(":", 1)[1] if o.startswith("PRESIDENTE:") else o
            assert D.normalizar(nome) in nomes or nome.strip().startswith("CONVIDADO "), o


@pytest.mark.parametrize("arquivo,antes,depois,trecho", [
    ("pesquisa/README.md", "AUC 0,66 (frase apagada)", "AUC 0,67 (frase apagada)", "0,66"),
    ("pesquisa/README.md", "WER 8,09% sem a lista", "WER 8,19% sem a lista", "8,09%"),
    ("pesquisa/experimentos/vies-no-decodificador/README.md", "(23 contra 7)", "(22 contra 8)", "23 contra 7"),
    ("pesquisa/experimentos/diarizacao-aberta/README.md", "GE2E 222, WeSpeaker 229", "GE2E 223, WeSpeaker 229", "222"),
])
def test_controle_positivo_textos_da_pesquisa(tmp_path, monkeypatch, arquivo, antes, depois, trecho):
    import shutil
    dst = tmp_path / "pesquisa"
    shutil.copytree(R.PESQ, dst, ignore=shutil.ignore_patterns("resultados", "__pycache__"))
    p = tmp_path / arquivo
    texto = p.read_text(encoding="utf-8")
    assert antes in texto
    p.write_text(texto.replace(antes, depois, 1), encoding="utf-8")
    monkeypatch.setattr(R, "PESQ", dst)
    falhas = [x["numero"] for x in R.textos_da_pesquisa() if not x["bate"]]
    assert len(falhas) == 1 and trecho in falhas[0], falhas


@pytest.mark.parametrize("antes,depois,trecho", [
    ("| 652 |", "| 653 |", "652"),
    ("| 511 | ao menos", "| 512 | ao menos", "511"),
    ("195.121 votações", "195.122 votações", "195.121"),
    ("| 3.656 votações", "| 3.657 votações", "3.656"),
])
def test_controle_positivo_demais_linhas_do_painel(tmp_path, monkeypatch, antes, depois, trecho):
    _readme_alterado(tmp_path, monkeypatch, antes, depois)
    falhas = [x["numero"] for x in R.painel_readme() if not x["bate"]]
    assert len(falhas) == 1 and trecho in falhas[0], falhas


# Recuperação de nomes: a decisão é refeita das linhas por sessão; cada controle muda um número e a linha falha.

def _falhas_nomes() -> list[str]:
    return [x["numero"] for x in R.nomes() if not x["bate"]]


def test_nomes_refeito_das_linhas_por_sessao_bate():
    assert not _falhas_nomes()


def test_controle_positivo_nomes_contagem_de_uma_sessao_alterada_falha(tmp_path, monkeypatch):
    """Um nome certo a menos no controle de uma sessão sem troca: a linha da sessão fica incoerente, e o p e o ganho
    refeitos deixam de bater com a decisão gravada."""
    def mudar(d):
        s = next(x for x in d["principal"]["por_sessao"] if x["sessao"] == "448189")
        s["controle"]["nomes_certos"] -= 1
    _resultados_alterados(tmp_path, monkeypatch, "senado/nomes-teste-resultado.json", mudar)
    falhas = _falhas_nomes()
    assert any("principal: 15 linhas por sessão" in f for f in falhas), falhas
    assert any("principal: p unilateral" in f for f in falhas), falhas
    assert any("principal: ganho agregado" in f for f in falhas), falhas


def test_controle_positivo_nomes_p_gravado_alterado_falha(tmp_path, monkeypatch):
    """A decisão gravada com outro p, coerente com o resto do arquivo, faz só a linha do p falhar."""
    def mudar(d):
        d["principal"]["decisao"]["p_unilateral"] = 0.0156
    _resultados_alterados(tmp_path, monkeypatch, "senado/nomes-teste-resultado.json", mudar)
    falhas = _falhas_nomes()
    assert len(falhas) == 1 and "principal: p unilateral" in falhas[0], falhas


def test_controle_positivo_nomes_remocao_a_mais_no_metodo_falha(tmp_path, monkeypatch):
    """Uma remoção a mais no método de uma sessão: a linha fica incoerente e o ΔWER refeito deixa de bater."""
    def mudar(d):
        d["principal"]["por_sessao"][0]["metodo"]["D"] += 1
    _resultados_alterados(tmp_path, monkeypatch, "senado/nomes-teste-resultado.json", mudar)
    falhas = _falhas_nomes()
    assert any("principal: ΔWER agregado" in f for f in falhas), falhas
    assert any("principal: soma de S" in f for f in falhas), falhas


def test_controle_positivo_nomes_marcador_com_outro_y_falha(tmp_path, monkeypatch):
    def mudar(d):
        d["y_pp"] = 0.2
    _resultados_alterados(tmp_path, monkeypatch, "senado/nomes-teste-aberto.json", mudar)
    falhas = _falhas_nomes()
    assert len(falhas) == 1 and "iguais no resultado e no marcador" in falhas[0], falhas


@pytest.mark.parametrize("antes,depois", [
    ("p = 0,0078); ΔWER", "p = 0,0079); ΔWER"),
    ("de 151 para 166 de 181 (83,4%", "de 151 para 167 de 181 (83,4%"),
    ("(menor p possível de 0,125)", "(menor p possível de 0,0625)"),
    ("limite superior de 95% de 21,8%", "limite superior de 95% de 5,0%"),
])
def test_controle_positivo_nomes_no_readme_alterado_falha(tmp_path, monkeypatch, antes, depois):
    _readme_alterado(tmp_path, monkeypatch, antes, depois)
    falhas = _falhas_nomes()
    assert len(falhas) == 1 and falhas[0].startswith("pesquisa/RESULTADOS.md, nomes"), falhas


def test_controle_positivo_data_do_benchmark_no_readme(tmp_path, monkeypatch):
    _readme_alterado(tmp_path, monkeypatch, "23/11/2026 é o `calculado_em`", "22/11/2026 é o `calculado_em`")
    assert not any(x["bate"] for x in R.data_do_benchmark_readme())
