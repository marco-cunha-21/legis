"""Testes do cadastro e da resolução de nomes (Fase 1).

O que importa aqui é que nome corrompido pelo ASR
resolva pro id certo e que nome de fora do cadastro devolva None. O segundo
caso é o que impede o sistema de publicar palavra na boca de alguém.
"""

from __future__ import annotations

import datetime as dt
import textwrap
from pathlib import Path

import pytest
import yaml

from tests._deps import exige, exige_tokenizer
from tests import cadastro_gerado as G  # noqa: E402
from legis.cadastro import (
    LIMITE_PROMPT_TOKENS,
    MODELO_TOKENIZER,
    Cadastro,
    ErroCadastro,
    contar_tokens,
    normalizar,
    similaridade,
    tokens_uteis,
    truncar_como_whisper,
)

RAIZ = Path(__file__).resolve().parents[1]
VILA = RAIZ / "tests" / "cadastros" / "vila-exemplo.yaml"


@pytest.fixture(scope="module")
def cad() -> Cadastro:
    return Cadastro.carregar(VILA)


def escrever_cidade(tmp_path: Path, corpo: str) -> Path:
    p = tmp_path / "cidade.yaml"
    p.write_text(textwrap.dedent(corpo), encoding="utf-8")
    return p


BASE = """
    cidade: Testelândia
    uf: go
    canal_youtube: "https://youtube.com/@teste"
    fuso: America/Sao_Paulo
    ritual:
      anuncio: ["com a palavra,? (?:o|a) vereador(?:a)?"]
    vereadores:
      - id: fulana-exemplo
        nome_parlamentar: "Fulana Exemplo"
        nome_civil: "Fulana Exemplo de Atizici"
        partido: XPTO
        variacoes: ["Joaninha"]
        cargos:
          - cargo: "Presidente da Mesa Diretora"
            inicio: 2025-01-01
            fim: 2026-12-31
          - cargo: "Presidente da CCJ"
            inicio: 2025-01-01
      - id: beltrano-exemplo
        nome_parlamentar: "Beltrano Exemplo"
        partido: XPTO
    vocabulario_extra:
      - Sanejota
"""


# ---------------------------------------------------------------------------
# Normalização
# ---------------------------------------------------------------------------

def test_similaridade_tolera_erro_de_letra():
    assert similaridade("bacamarte", "bacamartie") >= 0.9
    assert similaridade("bacamarte", "goncalves") < 0.5


# ---------------------------------------------------------------------------
# Aceite: nomes corrompidos resolvem para o id certo
# ---------------------------------------------------------------------------

_CAD = Cadastro.carregar(VILA)


def _corrompidos():
    """(texto como o ASR provavelmente escreve, id esperado), montados das pessoas do cadastro gerado."""
    out = []
    pessoas = [G.titulado(_CAD), G.com_particula(_CAD), G.com_sufixo(_CAD), G.uma_palavra(_CAD)] + G.comuns(_CAD)[:3]
    for v in pessoas:
        n = v.nome_parlamentar
        out += [(n, v.id), (G.sem_acento(n), v.id), (n.lower(), v.id), (G.sem_acento(n).upper(), v.id),
                (f"o nobre vereador {n}", v.id)]
    t = G.titulado(_CAD)
    out.append((G.sem_titulo(t), t.id))                                   # título omitido
    out += [(x, t.id) for x in t.variacoes if x.split()[0].endswith(".")]   # título abreviado
    return out


CORROMPIDOS = _corrompidos()


@pytest.mark.parametrize("texto,esperado", CORROMPIDOS)
def test_corrompido_resolve_para_o_id_certo(cad, texto, esperado):
    r = cad.resolver_nome(texto)
    assert r is not None and r[0] == esperado, (texto, r)


# ---------------------------------------------------------------------------
# Aceite: quem não está no cadastro não existe
# ---------------------------------------------------------------------------

DE_FORA = [e.nome for e in _CAD.config.entidades] + [   # prefeito e ex-vereadores: citáveis, não falantes
    "Fulano de Tal",
    "secretário municipal",
    "senhor presidente",        # cargo, não nome
    "Excelentíssimo Senhor",    # só tratamento
    "",
    "   ",
    "...",
]


@pytest.mark.parametrize("texto", DE_FORA)
def test_nome_de_fora_devolve_none(cad, texto):
    assert cad.resolver_nome(texto) is None


_A, _B, _PRENOME = G.par_mesmo_prenome(_CAD)
AMBIGUOS = [_PRENOME, f"vereador {_PRENOME}"]          # duas pessoas com o mesmo prenome


@pytest.mark.parametrize("texto", AMBIGUOS)
def test_forma_ambigua_nao_e_desempatada_no_chute(cad, texto):
    assert cad.resolver_nome(texto) is None


def test_nunca_devolve_nome_livre(cad):
    """A saída é sempre um id do cadastro. Esta é a garantia central."""
    entradas = [t for t, _ in CORROMPIDOS] + DE_FORA + AMBIGUOS + [
        "com a palavra o nobre vereador", "aparte", "questão de ordem",
    ]
    for texto in entradas:
        r = cad.resolver_nome(texto)
        if r is not None:
            assert r[0] in cad, f"{texto!r} produziu id inexistente: {r[0]!r}"


def test_limpar_ritual(cad):
    n = G.comum(_CAD).nome_parlamentar
    assert cad.limpar_ritual(f"com a palavra o nobre vereador {n}") == n
    assert cad.limpar_ritual(n) == n


def test_frase_de_ritual_sem_nome_nao_resolve(cad):
    assert cad.resolver_nome("com a palavra o nobre vereador") is None
    assert cad.resolver_nome("Concedo a palavra ao vereador.") is None


# ---------------------------------------------------------------------------
# Cargos datados
# ---------------------------------------------------------------------------

def test_cargo_em(tmp_path):
    cad = Cadastro.carregar(escrever_cidade(tmp_path, BASE))
    assert cad.cargo_em("fulana-exemplo", "2025-06-01") == "Presidente da Mesa Diretora"
    assert cad.cargo_em("fulana-exemplo", dt.date(2024, 12, 31)) is None   # antes
    assert cad.cargo_em("fulana-exemplo", dt.date(2025, 1, 1)) is not None  # 1º dia
    assert cad.cargo_em("fulana-exemplo", dt.date(2026, 12, 31)) is not None  # último
    # depois do fim do mandato na Mesa, sobra a comissão (cargo sem fim)
    assert cad.cargo_em("fulana-exemplo", "2027-01-01") == "Presidente da CCJ"
    assert cad.cargo_em("beltrano-exemplo", "2025-06-01") is None


def test_cargos_em_acumula(tmp_path):
    cad = Cadastro.carregar(escrever_cidade(tmp_path, BASE))
    assert cad.cargos_em("fulana-exemplo", "2025-06-01") == [
        "Presidente da Mesa Diretora", "Presidente da CCJ",
    ]


def test_cargo_de_id_inexistente_falha(tmp_path):
    cad = Cadastro.carregar(escrever_cidade(tmp_path, BASE))
    with pytest.raises(ErroCadastro):
        cad.cargo_em("nao-existe", "2025-06-01")


# ---------------------------------------------------------------------------
# initial_prompt derivado do cadastro
# ---------------------------------------------------------------------------

def test_prompt_deriva_do_cadastro(tmp_path):
    cad = Cadastro.carregar(escrever_cidade(tmp_path, BASE))
    p = cad.gerar_initial_prompt()
    assert "Testelândia" in p
    assert "Fulana Exemplo" in p
    assert "Beltrano Exemplo" in p
    assert "Sanejota" in p


def test_prompt_muda_quando_o_yaml_muda(tmp_path):
    antes = Cadastro.carregar(escrever_cidade(tmp_path, BASE)).gerar_initial_prompt()
    depois = Cadastro.carregar(
        escrever_cidade(tmp_path, BASE.replace("Sanejota", "Transurbe"))
    ).gerar_initial_prompt()
    assert antes != depois
    assert "Transurbe" in depois


@exige_tokenizer(MODELO_TOKENIZER)
def test_prompt_cabe_no_orcamento_real(cad):
    """Medido com o tokenizer do modelo, não com regra de três."""
    p = cad.gerar_initial_prompt()
    assert contar_tokens(p) <= LIMITE_PROMPT_TOKENS


@exige("faster_whisper")
def test_limite_bate_com_o_faster_whisper_instalado():
    """Se uma atualização mudar max_length, o orçamento aqui fica errado calado."""
    from faster_whisper.transcribe import WhisperModel
    import inspect
    fonte = inspect.getsource(WhisperModel.get_prompt)
    # o corte que define tudo: preserva a cauda
    assert "previous_tokens[-(self.max_length // 2 - 1) :]" in fonte
    assert "self.max_length = 448" in inspect.getsource(WhisperModel.__init__)
    assert LIMITE_PROMPT_TOKENS == 448 // 2 - 1


@exige_tokenizer(MODELO_TOKENIZER)
def test_criticos_sobrevivem_a_truncagem(cad):
    """O aceite da Parte C.

    Não basta caber: tem de sobreviver ao corte pela ponta que o
    faster-whisper corta. Simula a truncagem de verdade sobre a saída.
    """
    p = cad.gerar_initial_prompt()
    cauda = truncar_como_whisper(p, LIMITE_PROMPT_TOKENS)
    criticos = [t.termo for t in cad.config.vocabulario_extra if t.critico]
    assert criticos, "o cadastro precisa declarar termos com colide_com"
    perdidos = [t for t in criticos if t not in cauda]
    assert not perdidos, f"termos críticos cortados: {perdidos}"


@exige_tokenizer(MODELO_TOKENIZER)
def test_criticos_sobrevivem_mesmo_com_orcamento_apertado(cad):
    """Sob pressão é que a ordem de montagem prova que está certa."""
    for orcamento in (40, 60, 100, 223):
        p = cad.gerar_initial_prompt(max_tokens=orcamento)
        assert contar_tokens(p) <= orcamento
        cauda = truncar_como_whisper(p, orcamento)
        criticos = [t.termo for t in cad.config.vocabulario_extra if t.critico]
        # com orçamento minúsculo alguns críticos são descartados na montagem
        # (e logados como ERROR); os que entraram têm de estar na cauda.
        presentes = [t for t in criticos if t in p]
        perdidos = [t for t in presentes if t not in cauda]
        assert not perdidos, f"orçamento {orcamento}: cortados {perdidos}"


def test_criticos_vencem_nomes_na_disputa_por_token(cad):
    """Nome é recuperável por resolver_nome(); sigla que vira português, não."""
    p = cad.gerar_initial_prompt(max_tokens=60)
    assert "Comurex" in p
    assert "Sedemix" in p
    # com 60 tokens não cabem todos os nomes; o que cai é nome, não sigla
    nomes_dentro = [v.nome_parlamentar for v in cad if v.nome_parlamentar in p]
    assert len(nomes_dentro) < len(cad)


@exige("faster_whisper")
def test_initial_prompt_so_alcanca_a_primeira_janela():
    """Trava o achado que explica por que o initial_prompt não mudou nada.

    Em `generate_segments`, com `condition_on_previous_text=False` o
    faster-whisper faz `prompt_reset_since = len(all_tokens)` depois de cada
    janela. `previous_tokens` fica vazio da segunda em diante, e o
    initial_prompt deixa de ser visto: ele condiciona só os primeiros 30 s.

    Se uma atualização mudar isso, este teste quebra e a conclusão de
    pesquisa/experimentos/vies-no-decodificador/README.md precisa ser refeita.
    """
    import inspect
    from faster_whisper.transcribe import WhisperModel

    fonte = inspect.getsource(WhisperModel.generate_segments)
    assert "not options.condition_on_previous_text" in fonte
    assert "prompt_reset_since = len(all_tokens)" in fonte

    # hotwords não passa por esse reset: entra em get_prompt toda vez
    get_prompt = inspect.getsource(WhisperModel.get_prompt)
    assert "if hotwords and not prefix:" in get_prompt
    # e a truncagem dele preserva a cabeça, ao contrário do initial_prompt
    assert "hotwords_tokens[: self.max_length // 2 - 1]" in get_prompt


@exige_tokenizer(MODELO_TOKENIZER)
def test_hotwords_cabe_no_orcamento(cad):
    assert contar_tokens(cad.gerar_hotwords()) <= LIMITE_PROMPT_TOKENS


@exige_tokenizer(MODELO_TOKENIZER)
def test_hotwords_poe_o_critico_na_cabeca(cad):
    """Espelho invertido do teste do initial_prompt: aqui o corte preserva a
    cabeça, então o irrecuperável tem de vir primeiro."""
    h = cad.gerar_hotwords()
    criticos = [t.termo for t in cad.config.vocabulario_extra if t.critico]
    assert h.startswith(criticos[0])
    # simula o corte de hotwords: mantém a cabeça
    from legis.cadastro import _obter_tokenizer
    tok = _obter_tokenizer()
    ids = tok.encode(" " + h.strip(), add_special_tokens=False).ids
    cabeca = tok.decode(ids[:LIMITE_PROMPT_TOKENS])
    perdidos = [t for t in criticos if t not in cabeca]
    assert not perdidos, f"críticos cortados da cabeça: {perdidos}"


def test_hotwords_e_prompt_tem_ordens_opostas(cad):
    """A mesma seleção montada nas duas ordens. Errar isso desperdiça o
    orçamento inteiro, silenciosamente."""
    p, h = cad.gerar_initial_prompt(), cad.gerar_hotwords()
    critico = [t.termo for t in cad.config.vocabulario_extra if t.critico][0]
    assert p.index(critico) > len(p) * 0.5    # no fim do prompt
    assert h.index(critico) < len(h) * 0.5    # no começo dos hotwords


def test_hotwords_nao_leva_cabecalho(cad):
    """hotwords é lista de viés, não contexto de estilo."""
    assert "Sessão da Câmara" not in cad.gerar_hotwords()
    assert "Sessão da Câmara" in cad.gerar_initial_prompt()


def test_partido_nunca_entra_no_prompt(cad):
    p = cad.gerar_initial_prompt()
    for sigla in ("Cidadania", "Republicanos", "Solidariedade", "Mobiliza"):
        assert sigla not in p, f"{sigla} queimou orçamento à toa"


def test_prioridade_declarada_bate_com_o_yaml(cad):
    """A ordem é o contrato, não o número.

    Este teste já fixou `== 3` para sigla crítica e quebrou quando topônimo
    entrou na alocação, sem que nada de errado tivesse acontecido. O que a
    alocação promete é ordem por irrecuperabilidade; o valor absoluto é
    detalhe de implementação e vai mudar de novo.
    """
    itens = dict((i[1], i[0]) for i in cad.itens_prompt())
    nome = next(v.nome_parlamentar for v in cad if v.nome_parlamentar in itens and not v.grafia_dificil)
    assert itens["Comurex"] > itens["Seplanux"], "sigla que colide vem antes"
    assert itens["Comurex"] > itens[nome], "sigla que colide vem antes de nome"
    assert itens["Seplanux"] == itens[nome], "sem colisão e nome comum empatam"


def test_toponimo_irrecuperavel_entra_entre_sigla_e_nome(tmp_path):
    """Alocação medida, não intuída: `resolver_toponimo` recupera 25 de 28
    topônimos ditos em Itaperuna, e os 3 que sobram são irrecuperáveis pelo
    mesmo motivo das siglas, só se defendem antes da decodificação."""
    c = Cadastro.carregar(escrever_cidade(tmp_path, """
        cidade: T
        uf: GO
        canal_youtube: "https://youtube.com/@t"
        vocabulario_extra:
          - {termo: Comurex, colide_com: com urex}
        vereadores:
          - id: fulana-exemplo
            nome_parlamentar: Fulana Exemplo
          - id: sicrano-dificil
            nome_parlamentar: Sicrano Difícil
            grafia_dificil: true
        toponimos:
          - {id: log-x, nome: Rua Inventada Comprida, tipo: logradouro,
             fonte: referencia_humana, grafia_dificil: true}
          - {id: log-y, nome: Rua Comum, tipo: logradouro,
             fonte: referencia_humana}
    """))
    itens = dict((i[1], i[0]) for i in c.itens_prompt())
    assert itens["Comurex"] > itens["Rua Inventada Comprida"]
    assert itens["Rua Inventada Comprida"] > itens["Sicrano Difícil"]
    assert itens["Sicrano Difícil"] > itens["Fulana Exemplo"]
    # topônimo que a pós-correção recupera não gasta orçamento
    assert "Rua Comum" not in itens


# ---------------------------------------------------------------------------
# Validação do YAML: erro tem de ser barulhento
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("mutacao,trecho", [
    ("id: fulana-exemplo\n        nome_parlamentar", "id: beltrano-exemplo\n        nome_parlamentar"),
])
def test_id_duplicado_falha(tmp_path, mutacao, trecho):
    corpo = BASE.replace("id: beltrano-exemplo", "id: fulana-exemplo")
    with pytest.raises(ErroCadastro, match="duplicado"):
        Cadastro.carregar(escrever_cidade(tmp_path, corpo))


@pytest.mark.parametrize("corpo,esperado", [
    (BASE.replace("id: fulana-exemplo", "id: Fulana_Exemplo"), "kebab"),
    (BASE.replace("fuso: America/Sao_Paulo", "fuso: Marte/Olympus"), "fuso"),
    (BASE.replace('anuncio: ["com a palavra,? (?:o|a) vereador(?:a)?"]',
                  'anuncio: ["com a palavra ((("]'), "regex"),
    (BASE.replace("fim: 2026-12-31", "fim: 2024-01-01"), "antes de começar"),
    (BASE.replace("partido: XPTO", "partdio: XPTO"), "partdio"),
    (BASE.replace("uf: go", "uf: goias"), "uf"),
    (BASE.replace("vereadores:", "vereadores: []\nignorado:"), ""),
])
def test_yaml_invalido_falha_alto(tmp_path, corpo, esperado):
    with pytest.raises(ErroCadastro) as e:
        Cadastro.carregar(escrever_cidade(tmp_path, corpo))
    assert esperado in str(e.value)


def test_arquivo_inexistente(tmp_path):
    with pytest.raises(ErroCadastro, match="não encontrado"):
        Cadastro.carregar(tmp_path / "nao-existe.yaml")


def test_yaml_malformado(tmp_path):
    p = tmp_path / "x.yaml"
    p.write_text("cidade: [aberto\n", encoding="utf-8")
    with pytest.raises(ErroCadastro, match="malformado"):
        Cadastro.carregar(p)


# ---------------------------------------------------------------------------
# O cadastro gerado de Vila Exemplo
# ---------------------------------------------------------------------------

def test_cadastro_gerado_valida(cad):
    assert cad.cidade == "Vila Exemplo"
    assert cad.uf == "ZZ"
    assert 8 <= len(cad) <= 40, "o gerador sorteia entre 8 e 40 pessoas"
    assert str(cad.fuso) == "America/Sao_Paulo"


def test_cadastro_gerado_tem_ritual_compilavel(cad):
    assert cad.padroes_anuncio
    alvo = f"Com a palavra, o nobre vereador {G.comum(_CAD).nome_parlamentar}."
    assert any(p.search(alvo) for p in cad.padroes_anuncio)
    assert any(p.search("Devolvo a palavra à Mesa.") for p in cad.padroes_fim)


def test_todo_vereador_e_alcancavel_pelo_proprio_nome(cad):
    """Se o nome parlamentar não resolve pra si mesmo, aquele vereador é
    invisível pro sistema: some do registro sem ninguém notar."""
    invisiveis = []
    for ver in cad:
        r = cad.resolver_nome(ver.nome_parlamentar)
        if r is None or r[0] != ver.id:
            invisiveis.append((ver.id, r))
    assert not invisiveis, f"não resolvem pro próprio nome: {invisiveis}"
