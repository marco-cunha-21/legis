"""limpar_pessoais.py: CPF, RG, telefone, e-mail e data de nascimento saem de todo texto livre; link, CNPJ, lei, processo
e valor ficam; --conferir acusa e lista candidatos a endereço residencial sem mascarar."""
import importlib.util, json
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("limpar_pessoais", RAIZ / "portal/gerador/limpar_pessoais.py")
L = importlib.util.module_from_spec(spec); spec.loader.exec_module(L)


def test_cpf_so_com_digito_valido():
    assert L.cpf_valido("529.982.247-25") and L.cpf_valido("52998224725")
    assert not L.cpf_valido("52998224724") and not L.cpf_valido("11111111111")
    # resto 10 na conta do dígito vale 0: no primeiro dígito, no segundo e nos dois
    assert L.cpf_valido("00000000604") and L.cpf_valido("00000001830") and L.cpf_valido("00000028100")


def test_limpa_texto_e_deixa_link_e_cnpj(tmp_path):
    d = tmp_path / "dados"; (d / "sub").mkdir(parents=True)
    (d / "sub/a.json").write_text(json.dumps({"em": "à firma TESTE 52998224725 - CNPJ nº 11.222.333/0001-81",
        "tx": "meu CPF 529.982.247-25, zap (61) 98765-1111, escreva para fulano@exemplo.com.br",
        "u": "https://sapl.x.leg.br/materia/1", "n": 52998224725, "processo": "12345678901"}), encoding="utf-8")
    with pytest.raises(SystemExit):                                   # controle positivo: --conferir acusa
        L.main([str(d), "--conferir"])
    L.main([str(d)])
    j = json.loads((d / "sub/a.json").read_text(encoding="utf-8"))
    assert j["em"] == "à firma TESTE [CPF omitido] - CNPJ nº 11.222.333/0001-81"
    assert j["tx"] == "meu CPF [CPF omitido], zap [telefone omitido], escreva para [e-mail omitido]"
    assert j["u"] == "https://sapl.x.leg.br/materia/1" and j["n"] == 52998224725   # link e número não são texto livre
    assert j["processo"] == "12345678901"                            # 11 dígitos sem dígito verificador válido ficam
    L.main([str(d), "--conferir"])                                   # depois de limpo, não acusa nada


def _l(t):
    import collections
    c = collections.Counter()
    return L.limpar_texto(t, c), {k: v for k, v in c.items() if v}


@pytest.mark.parametrize("t, esperado", [
    # grafias que escapavam da regra anterior
    ("fone (62) 9 9999-1234", "fone [telefone omitido]"),
    ("fone (62) 99999 1234", "fone [telefone omitido]"),
    ("zap 99999-1234", "zap [telefone omitido]"),
    ("fone 62999991234", "fone [telefone omitido]"),
    ("CPF 529982247-25", "CPF [CPF omitido]"),
    ("CPF 529 982 247 25", "CPF [CPF omitido]"),
    # telefone fixo escrito com espaço no meio
    ("Fone: (61) 3999 0000", "Fone: [telefone omitido]"),
    ("telefone para contato: 3999-0000", "telefone para contato: [telefone omitido]"),
    ("62 9 9999-1234", "[telefone omitido]"),
    # grafias que já eram pegas continuam
    ("529.982.247-25", "[CPF omitido]"), ("52998224725", "[CPF omitido]"),
    ("62 99999-1234", "[telefone omitido]"), ("(62)99999-1234", "[telefone omitido]"),
])
def test_grafias_de_telefone_e_cpf(t, esperado):
    assert _l(t)[0] == esperado


@pytest.mark.parametrize("t", [
    # falsos positivos que a regra nova não pode criar
    "Lei nº 12.345/2024", "Lei 9.999, de 1999", "Processo 97103-2061", "protocolo 99999-2025", "Ofício 20611-2061",
    "CNPJ 11.222.333/0001-81", "CNPJ 11222333000181", "R$ 529.982.247,25", "R$ 99.999,12",
    "processo 0809999-00.2061.8.99.0001", "PL 9876/2061", "12345678901", "529.982.247-24",  # DV inválido fica
    "contato 2024-2025", "período 2023-2026", "telefone 2024", "CEP 79999-900", "matrícula 99999 1234",
    "RG 70.123 FULANO EXEMPLO", "RGPM 812346", "nascidos em 2007", "nascido em Goiânia",
    "Rua 9 de Julho, 1234-5678",
    # instituição como sujeito, ano anterior a 1900 e RG funcional de 6 dígitos com dígito verificador não são dado
    # pessoal: a forma destas frases imita a de atas reais, o conteúdo (lugar, data, nome) é inventado
    "a cooperativa agrícola nasceu em 8 de março de 1998 e cresceu desde então",
    "a escola municipal, que nasceu em 2 de fevereiro, celebra a data todo ano",
    "o tropeiro que fundou o povoado nasceu em 11 de novembro de 1795 e morreu em 1861",
    "Nascido em 30 de abril de 1888, segundo o livro da capela",
    "SERVIDOR DA SECRETARIA TESTE (SET) - RG 615243-7.",
])
def test_nao_mascara_numero_que_nao_e_dado_pessoal(t):
    assert _l(t) == (t, {})


# A forma de cada caso (onde fica o RG, como se escreve a data de nascimento) imita a de atas reais, porque são essas
# as formas que a limpeza tem de pegar; o conteúdo foi trocado: nomes, datas, lugares e números de RG são inventados.
# Os números repetidos em outros testes são de exemplo e não identificam ninguém: o CPF 529.982.247-25 e o CNPJ
# 11.222.333/0001-81 são os exemplos de manual com dígito válido, e 9999-1234 é telefone de preenchimento.
@pytest.mark.parametrize("t, esperado", [
    # RG civil com e sem pontuação, depois de "RG"
    ("ciclista, RG 27.183.282-8 - na prova", "ciclista, [RG omitido] - na prova"),
    ("RG nº 7654321 SSP/ZZ", "[RG omitido] SSP/ZZ"),
    ("RG: ZZ-98.765.432", "[RG omitido]"),
    ("R.G. 98.765.432-X", "[RG omitido]"),
    ("rg 987654321", "[RG omitido]"),
    # data de nascimento vira [data omitida]; o resto fica
    ("a aluna Quirelda, nascida em 14 de outubro de 2011, mora no bairro", "a aluna Quirelda, nascida em [data omitida], mora no bairro"),
    ("a avó dela, nascida em 2 de dezembro de 1939, mora no sítio", "a avó dela, nascida em [data omitida], mora no sítio"),
    ("nascido em 27/09/1984.", "nascido em [data omitida]."),
    ("NASCIDO EM 4 DE JULHO DE 1976, MORA NO CENTRO", "NASCIDO EM [data omitida], MORA NO CENTRO"),
    ("nascido no dia 1º de setembro de 1962", "nascido no dia [data omitida]"),
    ("nascido aos 17 dias do mês de novembro de 2003", "nascido aos [data omitida]"),
    ("Orizux de Tal nasceu em 19 de janeiro de 1945. Depois", "Orizux de Tal nasceu em [data omitida]. Depois"),
    ("compositor Ozorildo Teste, nascido no dia 8 de junho – quase no fim do outono – de 1953.",
     "compositor Ozorildo Teste, nascido no dia [data omitida] – quase no fim do outono – de 1953."),
    ("A homenageada chegou cedo. Nascida em 12 de abril de 1949, criou seis filhos na roça",
     "A homenageada chegou cedo. Nascida em [data omitida], criou seis filhos na roça"),
    ("o tesoureiro da liga nasceu em 6 de fevereiro de 1958",
     "o tesoureiro da liga nasceu em [data omitida]"),
    ("a praça onde ele nasceu em 6 de fevereiro de 1958",
     "a praça onde ele nasceu em [data omitida]"),
    ("Fulgox Inventado nasceu em 6 de fevereiro de 1958",
     "Fulgox Inventado nasceu em [data omitida]"),
    ("festa dele, nascido em 30 de setembro, homenageado",
     "festa dele, nascido em [data omitida], homenageado"),
    ("nascido em 21/07/91 e criado na beira do rio",
     "nascido em [data omitida] e criado na beira do rio"),
    ("RG 7.654.321-0",
     "[RG omitido]"),
])
def test_rg_e_nascimento(t, esperado):
    assert _l(t)[0] == esperado


def test_mascara_e_idempotente():
    t = "Sr. X, RG 31.415.926-5, nascido em 03/03/2008, fone (62) 9 9999-1234, CPF 529 982 247 25"
    um = _l(t)[0]
    assert _l(um) == (um, {})
    assert um == "Sr. X, [RG omitido], nascido em [data omitida], fone [telefone omitido], CPF [CPF omitido]"


def test_conferir_lista_endereco_sem_mascarar_e_sem_mudar_saida(tmp_path, capsys):
    d = tmp_path / "dados"; d.mkdir()
    textos = {"a": "a moradora Fulgoxa Teste, residente no Sítio Inventado, pede uma visita",
              "b": "pede poda da árvore em frente à casa da Dona Quivalda, na Travessa Inventada, nº 40",
              "c": "regulamenta o pagamento de auxílio ao médico residente no hospital",       # não é candidato
              "d": "casas para famílias residentes e domiciliadas no município",               # não é candidato
              "e": "Denomina Rua Fulano de Tal a via pública do bairro",                       # lei de nome de rua
              "f": "o prédio municipal localizado na Rua Doutor Teste, nº 72, Bairro Jardim Teste"}
    (d / "x.json").write_text(json.dumps(textos, ensure_ascii=False), encoding="utf-8")
    lista = tmp_path / "enderecos.json"
    L.main([str(d), "--conferir", "--enderecos", str(lista)])               # sem SystemExit: endereço não reprova
    achados = json.loads(lista.read_text(encoding="utf-8"))
    assert sorted(x["campo"] for x in achados) == ["a", "b"]
    assert json.loads(capsys.readouterr().out)["enderecos_para_revisar"]["n"] == 2
    L.main([str(d)])                                                         # modo de gravação não toca em endereço
    assert json.loads((d / "x.json").read_text(encoding="utf-8")) == textos


def test_formatos_novos_reprovam_no_conferir_e_somem_ao_limpar(tmp_path):
    d = tmp_path / "dados"; d.mkdir()
    (d / "v.json").write_text(json.dumps({"e": "zap 99999-1234; RG 31.415.926-5; nascida em 3 de março de 2008",
                                          "lei": "Lei nº 12.345/2024"}, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(SystemExit):
        L.main([str(d), "--conferir"])
    L.main([str(d)])
    j = json.loads((d / "v.json").read_text(encoding="utf-8"))
    assert j == {"e": "zap [telefone omitido]; [RG omitido]; nascida em [data omitida]", "lei": "Lei nº 12.345/2024"}
    L.main([str(d), "--conferir"])
