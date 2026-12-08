#!/usr/bin/env python3
"""Conferência de consistência dos resultados congelados em pesquisa/resultados/.

Uso:
    python pesquisa/reproduzir.py            # imprime a conferência
    python pesquisa/reproduzir.py --json     # a mesma conferência em JSON

Refaz contas a partir das contagens gravadas (soma quarto a quarto, taxas a
partir de substituições, remoções e inserções, p a partir das discordâncias).
Há três tipos de conferência, e cada bloco diz qual faz:

- Contra outro arquivo congelado: benchmark_senado, na parte pareada (a
  comparação na mesma referência e os testes do sinal por sessão e por quarto
  são refeitos de senado/benchmark.json e comparados com
  senado/benchmark-pareado.json), e o limiar do teste do experimento 1,
  comparado com o do arquivo do desenvolvimento.
- Refeito das medidas por janela: experimento1. A AUC de cada tipo de edição,
  o IC 95% por bootstrap de sessões (mesma semente e mesmas 2.000 réplicas da
  medição), a razão de custo, a fração roteada, o limiar do desenvolvimento e
  o veredito saem das pontuações e dos tempos de CPU gravados por quarto, e
  são comparados com o resultado gravado no mesmo arquivo.
- Refeito das linhas por sessão: nomes (recuperação de nomes depois da
  decodificação). As diferenças de cada sessão saem das contagens do controle e
  do método; delas, o p da permutação de sinais (enumerando os sinais), o ganho
  agregado de nomes e o ΔWER agregado com os IC 95% (bootstrap de sessões, mesma
  semente e mesmas 10.000 réplicas do script congelado), as somas de S e D, os
  vetos e a decisão, comparados com o `decisao` gravado; X e Y do resultado contra
  os do marcador; a sobreposição entre principal e conferência e o menor p
  possível da conferência; e os números de pesquisa/RESULTADOS.md, da tabela de
  pesquisa/README.md e da ficha, escritos a partir do arquivo e procurados no
  texto. data_do_benchmark_readme confere que RESULTADOS.md diz qual data do
  benchmark é a da medição e qual é a do pareamento.
- Consistência interna (a conta refeita a partir das contagens de um arquivo
  bate com o total ou a taxa gravados no mesmo arquivo): o agregado de
  benchmark_senado, alocacao, correcao_exp2, registro_alinhado,
  atribuicao_blocos e diarizacao_aberta. Isso pega arquivo editado à mão de
  forma incoerente, não um número errado escrito de forma coerente.
- Contra o texto de pesquisa/RESULTADOS.md e docs/numeros.md: readme escreve os números da tabela de
  pesquisa e da seção de limites a partir dos arquivos e os procura em RESULTADOS.md;
  mcnemar_goiania recalcula o p a partir de contagens escritas neste script
  (o arquivo da colheita não está no repositório) e procura o p e o "16 a 4"
  em RESULTADOS.md; forca_readme confere o rótulo de força de cada resultado; estado_e_data_readme confere o estado e a
  data de cada linha contra a ficha (e contra o arquivo, quando ele guarda a data); limite_da_correcao_pelo_som confere o
  limite de 5% citado em RESULTADOS.md contra o texto do protocolo (o 6 de 21 continua sem conferência);
  oradores_publicados confere que o benchmark publicado não tem nome de
  convidado (é a cópia de pesquisa/scripts/derivar_oradores.py, e o sha256 do
  original está na ficha vies-no-decodificador); painel_readme confere os números da tabela de docs/numeros.md contra a
  amostra agregada e o veredito do experimento 1 na prosa. O
  "6 de 21" do experimento 2b não tem conferência: não há arquivo.

O sha256 de cada arquivo é conferido contra pesquisa/resultados/SHA256SUMS.
Não retranscreve nem realinha nada: isso é o nível B, que precisa do áudio e
das referências do depósito de dados.

Sai com código 1 se alguma conta não bater ou se o sha256 de um arquivo não
for o de pesquisa/resultados/SHA256SUMS.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ))

from legis.suite import mcnemar_exato  # noqa: E402

RES = RAIZ / "pesquisa" / "resultados"


def _ler(rel: str) -> dict:
    return json.loads((RES / rel).read_text(encoding="utf-8"))


def _linha(numero: str, fonte: str, bate: bool) -> dict:
    return {"numero": numero, "fonte": fonte, "bate": bool(bate)}


def conferir_sha256() -> list[dict]:
    linhas = []
    for linha in (RES / "SHA256SUMS").read_text(encoding="utf-8").splitlines():
        if not linha.strip():
            continue
        esperado, rel = linha.split(maxsplit=1)
        rel = rel.lstrip("*")
        real = hashlib.sha256((RES / rel).read_bytes()).hexdigest()
        linhas.append({"arquivo": rel, "bate": real == esperado})
    return linhas


def _soma(quartos: list[dict], cfg: str) -> dict:
    t = {k: sum(q[cfg][k] for q in quartos) for k in
         ("substituicoes", "remocoes", "insercoes", "palavras_referencia", "nomes_acertados", "nomes_na_referencia")}
    n = t["palavras_referencia"]
    t["wer"] = round((t["substituicoes"] + t["remocoes"] + t["insercoes"]) / n, 4)
    return t


def _fmt(cfg: str, t: dict, nq: int) -> str:
    n = t["palavras_referencia"]
    return (f"{cfg}: WER {t['wer']:.2%} (S {t['substituicoes']/n:.2%}, D {t['remocoes']/n:.2%}, "
            f"I {t['insercoes']/n:.2%}), nomes {t['nomes_acertados']}/{t['nomes_na_referencia']}, "
            f"{nq} quartos, {n} palavras de referência")


def quartos_mesma_referencia(d: dict) -> list[dict]:
    """Quartos em que as duas configurações são medidas sobre o mesmo número
    de palavras da referência. A referência de cada quarto é recortada no
    trecho ancorado pela hipótese, e esse trecho muda com a configuração em
    30 dos 79 quartos com taquigrafia; comparar fora deste conjunto mistura réguas."""
    return [q for q in d["quartos"]
            if "semprompt" in q and "hotwords" in q
            and not q["semprompt"].get("audio_sem_taquigrafia") and not q["hotwords"].get("audio_sem_taquigrafia")
            and q["semprompt"]["palavras_referencia"] == q["hotwords"]["palavras_referencia"]]


def benchmark_senado() -> list[dict]:
    d = _ler("senado/benchmark.json")
    out = []
    # 1. o agregado gravado, refeito quarto a quarto (cada configuração na própria régua)
    for cfg in ("semprompt", "hotwords"):
        qs = [q for q in d["quartos"] if cfg in q and not q[cfg].get("audio_sem_taquigrafia")]
        t = _soma(qs, cfg)
        g = d["agregado"][cfg]["principal"]
        out.append(_linha("benchmark Senado, agregado gravado, " + _fmt(cfg, t, len(qs)), "senado/benchmark.json",
                          t["wer"] == g["wer"] and t["palavras_referencia"] == g["palavras_referencia"]))
    # 2. a comparação pareada, refeita de benchmark.json e comparada com o arquivo congelado dela
    par = _ler("senado/benchmark-pareado.json")
    qs = quartos_mesma_referencia(d)
    fonte = "senado/benchmark.json contra senado/benchmark-pareado.json"
    out.append(_linha(f"benchmark Senado, mesma referência: {len(qs)} quartos", fonte,
                      [q["quarto"] for q in qs] == par["quartos"]))
    for cfg in ("semprompt", "hotwords"):
        t = _soma(qs, cfg)
        out.append(_linha("benchmark Senado, mesma referência, " + _fmt(cfg, t, len(qs)), fonte, t == par["totais"][cfg]))
    erros = lambda lst, c: sum(q[c]["substituicoes"] + q[c]["remocoes"] + q[c]["insercoes"] for q in lst)
    sessoes: dict[str, list] = {}
    for q in qs:
        sessoes.setdefault(q["sessao"], []).append(q)
    pior = sum(1 for l in sessoes.values() if erros(l, "hotwords") > erros(l, "semprompt"))
    melhor = sum(1 for l in sessoes.values() if erros(l, "hotwords") < erros(l, "semprompt"))
    p = round(mcnemar_exato(melhor, pior), 4)
    g = par["por_sessao"]
    out.append(_linha(f"benchmark Senado, por sessão (unidade do protocolo): hotwords pior em {pior} de {len(sessoes)} "
                      f"sessões e melhor em {melhor}, teste do sinal p = {p:.4f}", fonte,
                      (pior, melhor, p, len(sessoes)) == (g["hotwords_pior"], g["hotwords_melhor"], g["p_sinal"], len(g["sessoes"]))))
    nomes = lambda l, c: sum(q[c]["nomes_acertados"] for q in l)
    n_mais = sum(1 for l in sessoes.values() if nomes(l, "hotwords") > nomes(l, "semprompt"))
    n_menos = sum(1 for l in sessoes.values() if nomes(l, "hotwords") < nomes(l, "semprompt"))
    p_n = mcnemar_exato(n_menos, n_mais)
    leia = README.read_text(encoding="utf-8")
    citado = (f"mais nomes em {n_mais} das {len(sessoes)} sessões e menos em "
              f"{'nenhuma' if n_menos == 0 else n_menos}, teste do sinal p = {_virgula(p_n, 4)}")
    out.append(_linha(f"benchmark Senado, nomes por sessão: hotwords acerta mais em {n_mais} e menos em {n_menos} de "
                      f"{len(sessoes)} sessões, teste do sinal p = {p_n:.4f}",
                      "senado/benchmark.json, recalculado e procurado no README", citado in leia))
    wer = lambda q, c: erros([q], c) / q[c]["palavras_referencia"]
    pior_q = sum(1 for q in qs if wer(q, "hotwords") > wer(q, "semprompt"))
    melhor_q = sum(1 for q in qs if wer(q, "hotwords") < wer(q, "semprompt"))
    p_q = round(mcnemar_exato(melhor_q, pior_q), 4)
    g = par["por_quarto"]
    out.append(_linha(f"benchmark Senado, por quarto (secundário): hotwords pior em {pior_q} e melhor em {melhor_q}, "
                      f"p = {p_q:.4f}", fonte, (pior_q, melhor_q, p_q) == (g["hotwords_pior"], g["hotwords_melhor"], g["p_sinal"])))
    return out


# Goiânia: discordâncias (sem viés ganha, lista ganha) do relatório da suíte. O
# arquivo da colheita não está neste repositório; estas contagens são texto do
# registro, e o que se confere é a conta do p e o número que pesquisa/RESULTADOS.md cita.
GOIANIA = {"2 sessões": (4, 16), "1 sessão": (4, 10)}


def mcnemar_goiania() -> list[dict]:
    """O p de Goiânia, recalculado a partir das discordâncias e comparado com o
    que pesquisa/RESULTADOS.md publica."""
    leia = README.read_text(encoding="utf-8")
    out = []
    for rotulo, casas in (("2 sessões", 5), ("1 sessão", 2)):
        b, c = GOIANIA[rotulo]
        p = mcnemar_exato(b, c)
        citado = f"p = {_virgula(p, casas)}"
        out.append(_linha(f"Goiânia, {rotulo}: {b}+{c} discordâncias, p = {p:.5f} (exploratório)",
                          "texto do registro, sem arquivo: contagens do relatório da suíte, p contra o README",
                          citado in leia))
    b, c = GOIANIA["2 sessões"]
    citado = f"{c} a {b} nas {b + c} discordâncias"
    out.append(_linha(f"Goiânia, 2 sessões: \"{citado}\" no README",
                      "texto do registro, sem arquivo: contagens do relatório da suíte contra o README", citado in leia))
    return out


# Rótulo de força de cada linha da tabela de pesquisa/RESULTADOS.md (pelas duas primeiras palavras) e do parágrafo de
# Goiânia. Escritos aqui à mão a partir da ficha de cada experimento: a conferência pega rótulo trocado na tabela.
FORCA = {"Benchmark do": "exploratório", "Registro taquigráfico": "exploratório",
         "Alinhamento forçado": "exploratório", "Correção de": "sem arquivo", "Diarização sem": "exploratório",
         "Recuperação de": "pré-registrado com desvio"}


# Estado e data de cada linha da tabela de pesquisa/RESULTADOS.md, conferidos contra a ficha do experimento (e, quando o
# arquivo de resultado guarda a data da medição, contra o arquivo; o 2b não tem arquivo e a data é a do PROVENANCE).
FICHA_DA_LINHA = {"Benchmark do": "vies-no-decodificador", "Registro taquigráfico": "registro-alinhado",
                  "Alinhamento forçado": "alinhamento-forcado", "Correção de": "correcao-pelo-som",
                  "Diarização sem": "diarizacao-aberta", "Recuperação de": "nomes-pos-decodificacao"}
# A data da linha é a da medição: no benchmark, `medido_em` de benchmark.json (22/11), não o `calculado_em` do pareamento
# (23/11), que pesquisa/RESULTADOS.md cita à parte e `data_do_benchmark_readme` confere; nos nomes, a abertura única
# do teste.
DATA_NO_ARQUIVO = {"Benchmark do": ("senado/benchmark.json", "medido_em"),
                   "Alinhamento forçado": ("senado/experimento1-teste.json", "gerado_em"),
                   "Diarização sem": ("itaperuna/diarizacao-aberta-r2.json", "quando"),
                   "Recuperação de": ("senado/nomes-teste-aberto.json", "aberto_em")}


def estado_e_data_readme() -> list[dict]:
    out = []
    t = tabela_pesquisa_readme()
    prov = (RAIZ / "pesquisa" / "PROVENANCE.md").read_text(encoding="utf-8")
    for chave, ficha in FICHA_DA_LINHA.items():
        c = [x.strip() for x in t.get(chave, "|||||").strip().strip("|").split("|")]
        estado, data = (c[1], c[3]) if len(c) > 3 else ("", "")
        texto = (RAIZ / "pesquisa" / "experimentos" / ficha / "README.md").read_text(encoding="utf-8")
        out.append(_linha(f"RESULTADOS, estado de \"{chave}\": {estado}", f"pesquisa/experimentos/{ficha}/README.md",
                          bool(estado) and estado.lower() in texto.lower()))
        ok = bool(data) and (data in texto or any(data in l and ("2b" if chave == "Correção de" else ficha) in l.lower()
                                                   for l in prov.splitlines()))
        if chave in DATA_NO_ARQUIVO:
            arq, campo = DATA_NO_ARQUIVO[chave]
            iso = str(_ler(arq).get(campo, ""))[:10]
            ok = ok and iso == "-".join(reversed(data.split("/")))
        out.append(_linha(f"RESULTADOS, data de \"{chave}\": {data}", f"pesquisa/experimentos/{ficha}/README.md", ok))
    return out


def limite_da_correcao_pelo_som() -> list[dict]:
    """O 6 de 21 não tem arquivo; o que se confere é o limite citado em pesquisa/RESULTADOS.md contra o texto do
    protocolo."""
    prot = (RAIZ / "pesquisa" / "protocolos" / "pergunta-e-hipoteses.md").read_text(encoding="utf-8")
    m = re.search(r"Mata se houver troca errada em mais de (\d+)% das trocas verificáveis", prot)
    leia = README.read_text(encoding="utf-8")
    ok = bool(m) and f"contra o limite de {m.group(1)}%" in leia
    return [_linha(f"RESULTADOS, correção pelo som: limite de {m.group(1) if m else '?'}% igual ao do protocolo",
                   "pesquisa/protocolos/pergunta-e-hipoteses.md (H1 do 2b)", ok)]


def sessoes_nas_fichas() -> list[dict]:
    """Quartos e sessões citados nas fichas do experimento 0 e do 2b, contra os arquivos congelados."""
    out = []
    t = (FICHAS / "vies-no-decodificador" / "README.md").read_text(encoding="utf-8")
    m = re.search(r"Experimento 0 \([^,]+, (\d+) quartos, (\d+) regiões de (\d+) sessões", t)
    a = _ler("senado/alocacao.json")
    out.append(_linha(f"ficha do viés, experimento 0: {m.group(1) if m else '?'} quartos, {m.group(2) if m else '?'} regiões, "
                      f"{m.group(3) if m else '?'} sessões", "senado/alocacao.json",
                      bool(m) and tuple(map(int, m.groups())) == (a["quartos"], a["regioes"], a["sessoes"])))
    t = (FICHAS / "correcao-pelo-som" / "README.md").read_text(encoding="utf-8")
    m = re.search(r"Experimento 2b \((\d+) quartos novos de (\d+) sessões", t)
    e = _ler("senado/experimento1-teste.json")
    n = (len(e["conjunto"]["quartos"]), len({q["sessao"] for q in e["quartos"]}))
    out.append(_linha(f"ficha da correção, 2b: {m.group(1) if m else '?'} quartos de {m.group(2) if m else '?'} sessões",
                      "senado/experimento1-teste.json (a mesma lista de quartos do 2b)",
                      bool(m) and tuple(map(int, m.groups())) == n))
    return out


def forca_readme() -> list[dict]:
    out = []
    t = tabela_pesquisa_readme()
    for chave, rotulo in FORCA.items():
        celulas = [x.strip() for x in t.get(chave, "|||").strip().strip("|").split("|")]
        achado = celulas[2] if len(celulas) > 2 else ""
        out.append(_linha(f"RESULTADOS, força de \"{chave}\": {rotulo}", "pesquisa/experimentos/ (fichas)",
                          achado.split(" (")[0].split(":")[0] == rotulo))
    secao = README.read_text(encoding="utf-8").split("\n", 1)[1].split("\n## ", 1)[0]
    out.append(_linha("RESULTADOS, força de Goiânia: sem arquivo", "vies-no-decodificador (ficha)",
                      "\nSem arquivo, à parte: em Goiânia" in secao))
    return out


def oradores_publicados() -> list[dict]:
    """O benchmark publicado é a cópia sem nome de convidado (pesquisa/scripts/derivar_oradores.py): todo orador é
    parlamentar do cadastro, ou da lista declarada no script, ou "CONVIDADO n"."""
    import importlib.util
    spec = importlib.util.spec_from_file_location("derivar_oradores", RAIZ / "pesquisa" / "scripts" / "derivar_oradores.py")
    D = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(D)
    nomes = D.parlamentares(RAIZ / "dados" / "cidades" / "senado.yaml")
    todos = [o for q in _ler("senado/benchmark.json")["quartos"] for o in q.get("oradores", [])]
    fora = [o for o in todos if D.normalizar(o.split(":", 1)[1] if o.startswith("PRESIDENTE:") else o) not in nomes
            and not (o.split(":", 1)[-1].strip().startswith("CONVIDADO "))]
    conv = sum(1 for o in todos if o.split(":", 1)[-1].strip().startswith("CONVIDADO "))
    return [_linha(f"benchmark Senado, oradores: {len(todos)} citações, {conv} como CONVIDADO, {len(fora)} fora da regra",
                   "senado/benchmark.json", not fora)]


PESQ = RAIZ / "pesquisa"


def textos_da_pesquisa() -> list[dict]:
    """Os números de pesquisa/README.md (tabela de experimentos) e das fichas que este script diz conferir, escritos a
    partir dos arquivos congelados e procurados no texto."""
    out = []
    idx = (PESQ / "README.md").read_text(encoding="utf-8")
    linha = lambda nome: next((l for l in idx.splitlines() if l.startswith(f"| [{nome}]")), "")  # noqa: E731
    e1 = _ler("senado/experimento1-teste.json")
    cv = e1["resultado"]["curva"]
    razao = e1["resultado"]["custo_cpu_s_por_hora"]["razao_alinhamento_decodificacao"]
    esperado = [f"AUC {_virgula(cv['frase_apagada']['auc'], 2)} (frase apagada)",
                f"{_virgula(cv['frase_inserida']['auc'], 2)} (frase inserida)",
                f"{_virgula(cv['nome_trocado']['auc'], 2)} (nome trocado)",
                f"custo {_virgula(razao, 2)} do da decodificação"]
    out += [_linha(f"pesquisa/README, experimento 1: \"{e}\"", "senado/experimento1-teste.json",
                   e in linha("alinhamento-forcado")) for e in esperado]
    par = _ler("senado/benchmark-pareado.json")["totais"]
    esperado = [f"WER {_virgula(par['semprompt']['wer'] * 100, 2)}% sem a lista e {_virgula(par['hotwords']['wer'] * 100, 2)}% com ela",
                f"({par['hotwords']['nomes_acertados']} contra {par['semprompt']['nomes_acertados']} de {par['hotwords']['nomes_na_referencia']})"]
    out += [_linha(f"pesquisa/README, viés no decodificador: \"{e}\"", "senado/benchmark-pareado.json",
                   e in linha("vies-no-decodificador")) for e in esperado]
    r = _ler("senado/registro-teste.json")["resultados"]["10"]
    esperado = [f"{_virgula(r['palavras_com_tempo'] / r['palavras_no_trecho'] * 100, 1)}% com tempo",
                f"{r['ins_detectadas']}/{r['ins_tentadas']} inserções e {r['rem_detectadas']}/{r['rem_tentadas']} remoções"]
    out += [_linha(f"pesquisa/README, registro alinhado: \"{e}\"", "senado/registro-teste.json",
                   e in linha("registro-alinhado")) for e in esperado]
    # ficha do viés: os 30 quartos fora do conjunto pareado
    d = _ler("senado/benchmark.json")
    pareados = {q["quarto"] for q in quartos_mesma_referencia(d)}
    fora = [q for q in d["quartos"] if q["quarto"] not in pareados and "semprompt" in q and "hotwords" in q
            and not q["semprompt"].get("audio_sem_taquigrafia") and not q["hotwords"].get("audio_sem_taquigrafia")]
    werq = lambda q, c: (q[c]["substituicoes"] + q[c]["remocoes"] + q[c]["insercoes"]) / q[c]["palavras_referencia"]  # noqa: E731
    pior = sum(1 for q in fora if werq(q, "hotwords") > werq(q, "semprompt"))
    melhor = sum(1 for q in fora if werq(q, "hotwords") < werq(q, "semprompt"))
    ficha = (PESQ / "experimentos" / "vies-no-decodificador" / "README.md").read_text(encoding="utf-8")
    citado = f"nos {len(fora)} excluídos `hotwords` também é pior na maioria ({pior} contra {melhor})"
    out.append(_linha(f"ficha do viés: \"{citado}\"", "senado/benchmark.json", citado in ficha))
    # ficha da diarização: pureza P de cada codificador
    c = _ler("itaperuna/comparacao-codificadores.json")["codificadores"]
    p_ge2e, p_wes = (c[k]["R2"]["P_pureza"]["palavras_fora_da_maioria"] for k in ("resemblyzer", "wespeaker"))
    ficha = (PESQ / "experimentos" / "diarizacao-aberta" / "README.md").read_text(encoding="utf-8")
    citado = f"GE2E {p_ge2e}, WeSpeaker {p_wes}"
    out.append(_linha(f"ficha da diarização: \"{citado}\"", "itaperuna/comparacao-codificadores.json", citado in ficha))
    return out


AMOSTRA = RAIZ / "dados" / "amostra"


def painel_readme() -> list[dict]:
    """Cada linha da tabela da seção "Contagens" de docs/numeros.md, com os números lidos da amostra agregada
    (dados/amostra/) e procurados na linha correspondente, e o veredito do experimento 1 na prosa de
    pesquisa/RESULTADOS.md."""
    texto = NUMEROS.read_text(encoding="utf-8")
    linhas = {l.split("|")[1].strip(): l for l in texto.splitlines() if l.startswith("| ") and l.count("|") > 3}
    frentes = json.loads((AMOSTRA / "painel.json").read_text(encoding="utf-8"))["frentes"]
    painel, camara, senado = frentes[0], frentes[1], frentes[2]
    ver = json.loads((AMOSTRA / "vereadores-resumo.json").read_text(encoding="utf-8"))
    meta = json.loads((AMOSTRA / "votos-municipais-indice-meta.json").read_text(encoding="utf-8"))["contagens"]
    resumo = json.loads((AMOSTRA / "votos-municipais-resumo.json").read_text(encoding="utf-8"))
    pct = _virgula(resumo["placar_diverge"] / resumo["votacoes"] * 100, 2)
    esperado = [
        ("municípios sondados", f"| {_milhar(painel['fonte_identificada']['de'])} |", "painel.json"),
        ("câmaras com SAPL achado", f"| {_milhar(painel['fonte_identificada']['n'])} |", "painel.json"),
        ("câmaras com acervo baixado", f"| {_milhar(painel['coleta']['n'])} |", "painel.json"),
        ("votações nominais municipais com voto individual", f"| {_milhar(resumo['votacoes'])} |",
         "votos-municipais-resumo.json"),
        ("registros de voto nessas votações",
         f"| {_milhar(resumo['registros_de_voto'])}, dos quais {_milhar(resumo['votos'])} votos |",
         "votos-municipais-resumo.json"),
        ("votações em que os votos não somam o placar", f"| {resumo['placar_diverge']} ({pct}%) |",
         "votos-municipais-resumo.json"),
        ("câmaras com vereador na ficha", f"| {_milhar(ver['camaras'])} |", "vereadores-resumo.json"),
        ("vereadores em exercício", f"| {_milhar(ver['vereadores'])} |", "vereadores-resumo.json"),
        ("vereadores em exercício nas câmaras com acervo", f"| {_milhar(painel['indexacao']['n'])} |", "painel.json"),
        ("câmaras consultadas para votação", f"| {_milhar(meta['camaras'])} |", "votos-municipais-indice-meta.json"),
        ("câmaras com votação nominal",
         f"| {_milhar(meta['camaras_com_nominal'])} | ao menos uma votação nominal (tipo 2 no SAPL) com voto por vereador na "
         f"janela; das outras, {meta['por_status']['so_simbolicas']} só têm votação simbólica",
         "votos-municipais-indice-meta.json"),
        ("Câmara dos Deputados", f"| {_milhar(camara['coleta']['n'])} votações e {_milhar(camara['organizacao']['n'])} "
         f"registros de voto individual |", "painel.json"),
        ("Senado", f"| {_milhar(senado['coleta']['n'])} votações nominais, {_milhar(senado['organizacao']['n'])} discursos |",
         "painel.json"),
    ]
    out = [_linha(f"numeros.md, {rotulo}: \"{e.strip('| ')}\"", f"dados/amostra/{fonte}",
                  e in linhas.get(rotulo, "")) for rotulo, e, fonte in esperado]
    # números da prosa das linhas do painel, cada um da sua conta no arquivo agregado
    import re as _re
    antes = _re.search(r"o total era ([\d.]+)", camara["organizacao"]["unidade"]).group(1)
    prosa = [
        ("registros de voto nessas votações", f"os outros {_milhar(resumo['registros_de_voto'] - resumo['votos'])} registros",
         "votos-municipais-resumo.json (registros_de_voto - votos)"),
        ("votações nominais municipais com voto individual", f"ficam fora {resumo['votacoes_simbolicas_com_voto']} marcadas como simbólica",
         "votos-municipais-resumo.json (votacoes_simbolicas_com_voto)"),
        ("Câmara dos Deputados", f"dos quais {_milhar(camara['indexacao']['n'])} são votos válidos", "painel.json (indexacao)"),
        ("Câmara dos Deputados", f"o total era {antes}", "painel.json (unidade de organizacao)"),
        ("câmaras com votação nominal", f"{meta['por_status']['sem_votacao_registrada']} não registram votação",
         "votos-municipais-indice-meta.json (por_status.sem_votacao_registrada)"),
        ("câmaras com votação nominal", f"{meta['por_status']['inacessivel']} estavam inacessíveis",
         "votos-municipais-indice-meta.json (por_status.inacessivel)"),
        ("câmaras com votação nominal",
         f"{meta['por_status']['ok'] - meta['camaras_com_nominal']} tem voto por vereador só em votação marcada com outro tipo",
         "votos-municipais-indice-meta.json (por_status.ok - camaras_com_nominal)"),
        ("votações nominais municipais com voto individual", f"{resumo['votacoes_leitura_com_voto']} como leitura",
         "votos-municipais-resumo.json (votacoes_leitura_com_voto)"),
        ("votações nominais municipais com voto individual", f"e {resumo['votacoes_secretas_sem_voto']} marcadas como secretas",
         "votos-municipais-resumo.json (votacoes_secretas_sem_voto)"),
    ]
    out += [_linha(f"numeros.md, {rotulo}: \"{e}\"", f"dados/amostra/{fonte}", e in linhas.get(rotulo, ""))
            for rotulo, e, fonte in prosa]
    veredito = _ler("senado/experimento1-teste.json")["veredito"]
    secao = README.read_text(encoding="utf-8").split("\n", 1)[1].split("\n## ", 1)[0]
    prosa = secao.strip().split("\n\n", 1)[0]
    esperado_prosa = "decodificar) morreu:" if veredito == "morre" else "decodificar) sobreviveu:"
    out.append(_linha(f"RESULTADOS, Pesquisa: experimento 1 \"{esperado_prosa}\" na prosa", "senado/experimento1-teste.json",
                      esperado_prosa in prosa))
    return out


# Os resultados da pesquisa, com a tabela de força, ficam em pesquisa/RESULTADOS.md; o README da raiz só aponta
# para ele. As contagens do acervo ficam em docs/numeros.md.
README = RAIZ / "pesquisa" / "RESULTADOS.md"
NUMEROS = RAIZ / "docs" / "numeros.md"
FICHAS = RAIZ / "pesquisa" / "experimentos"


def _virgula(x: float, casas: int) -> str:
    return f"{x:.{casas}f}".replace(".", ",")


def _milhar(n: int) -> str:
    return f"{n:,}".replace(",", ".")


def tabela_pesquisa_readme(texto: str | None = None) -> dict[str, str]:
    """As linhas da tabela de pesquisa/RESULTADOS.md, pelas primeiras palavras."""
    texto = README.read_text(encoding="utf-8") if texto is None else texto
    secao = texto.split("\n", 1)[1].split("\n## ", 1)[0]
    linhas = [l for l in secao.splitlines() if l.startswith("| ") and not l.startswith("| resultado") and "---" not in l]
    return {" ".join(l.split("|")[1].split()[:2]): l for l in linhas}


def readme() -> list[dict]:
    """Os números da tabela de pesquisa/RESULTADOS.md, escritos a partir dos arquivos
    congelados e procurados no texto: se a tabela e o arquivo divergem, a linha falha."""
    t = tabela_pesquisa_readme()
    out = []
    par = _ler("senado/benchmark-pareado.json")
    sp, hw, ps = par["totais"]["semprompt"], par["totais"]["hotwords"], par["por_sessao"]
    ns = len(ps["sessoes"])
    esperado = [
        f"{len(par['quartos'])} trechos de 4 minutos de {ns} sessões",
        f"({hw['nomes_acertados']} de {hw['nomes_na_referencia']}, contra {sp['nomes_acertados']};",
        f"({_virgula(hw['wer'] * 100, 2)}% contra {_virgula(sp['wer'] * 100, 2)}%)",
        f"piora {ps['hotwords_pior']} das {ns} sessões (p = {_virgula(ps['p_sinal'], 4)})",
        f"as remoções vão de {_milhar(sp['remocoes'])} para {_milhar(hw['remocoes'])} e as substituições de "
        f"{_milhar(sp['substituicoes'])} para {_milhar(hw['substituicoes'])}",
    ]
    linha = t.get("Benchmark do", "")
    for e in esperado:
        out.append(_linha(f"RESULTADOS, benchmark do Senado: \"{e}\"", "senado/benchmark-pareado.json", e in linha))
    r = _ler("senado/registro-teste.json")["resultados"]["10"]
    esperado = [
        f"{_virgula(r['palavras_com_tempo'] / r['palavras_no_trecho'] * 100, 1)}% das palavras",
        f"{r['ins_detectadas']} de {r['ins_tentadas']} inserções e {r['rem_detectadas']} de {r['rem_tentadas']} remoções",
    ]
    linha = t.get("Registro taquigráfico", "")
    for e in esperado:
        out.append(_linha(f"RESULTADOS, registro alinhado: \"{e}\"", "senado/registro-teste.json", e in linha))
    d = _ler("itaperuna/diarizacao-aberta-r2.json")
    f1 = d["fase_1_re_rodada"]
    jan = d["por_criterio"]["janela"]["diarizacao_aberta"]
    uf = d["por_criterio"]["ultima_fala"]["diarizacao_aberta"]
    esperado = [
        f"de {_milhar(f1['tipo_1'])} palavras para {_milhar(jan['tipo_1'])}",
        f"de {_milhar(f1['certas'])} para {_milhar(jan['certas'])}",
        f"o erro vai a {_milhar(uf['tipo_1'])} e as {_milhar(uf['certas'])} certas ficam",
    ]
    linha = t.get("Diarização sem", "")
    for e in esperado:
        out.append(_linha(f"RESULTADOS, diarização: \"{e}\"", "itaperuna/diarizacao-aberta-r2.json", e in linha))
    e1 = _ler("senado/experimento1-teste.json")
    cv, ap = e1["resultado"]["curva"], e1["aplicado"]
    esperado = [
        f"{e1['conjunto']['n_quartos']} trechos de {len(e1['conjunto']['sessoes'])} sessões",
        f"abaixo do mínimo de {_virgula(ap['auc_minima'], 2)} nos três tipos",
        f"frase apagada {_virgula(cv['frase_apagada']['auc'], 2)}, frase inserida {_virgula(cv['frase_inserida']['auc'], 2)}, "
        f"nome trocado {_virgula(cv['nome_trocado']['auc'], 2)}",
        f"custo do alinhamento é {_virgula(e1['resultado']['custo_cpu_s_por_hora']['razao_alinhamento_decodificacao'], 2)} "
        f"do da decodificação, abaixo do limite de {_virgula(ap['razao_custo_maxima'], 1)}",
    ]
    linha = t.get("Alinhamento forçado", "")
    for e in esperado:
        out.append(_linha(f"RESULTADOS, experimento 1: \"{e}\"", "senado/experimento1-teste.json", e in linha))
    if e1["veredito"] == "morre":
        out.append(_linha("RESULTADOS, experimento 1: estado \"morreu\"", "senado/experimento1-teste.json",
                          "| morreu |" in linha))
    a = _ler("senado/atribuicao-blocos.json")["total"]
    esperado = [
        f"{_milhar(a['publicavel']['atribuidas'])} de {_milhar(a['palavras_rotuladas'])} palavras saem com procedência publicável",
        f"a propagação acerta {round(a['maquina']['precisao'] * 100)}% das que atribui",
    ]
    secao = README.read_text(encoding="utf-8").split("\n## Limites", 1)[-1].split("\n## ", 1)[0]
    for e in esperado:
        out.append(_linha(f"RESULTADOS, Limites: \"{e}\"", "senado/atribuicao-blocos.json", e in secao))
    return out


def alocacao() -> list[dict]:
    d = _ler("senado/alocacao.json")["resultados"]
    out = []
    for chave in ("uniforme:semprompt", "uniforme:hotwords", "oraculo:hotwords"):
        r = d[chave]
        wer = round((r["s"] + r["d"] + r["i"]) / r["n"], 4)
        out.append(_linha(f"experimento 0, {chave}: WER {wer:.2%}, nomes {r['nomes_certos']}/{r['nomes']}, "
                          f"re-decodificado {r['fracao_redecodificada']:.0%}", "senado/alocacao.json",
                          wer == r["wer"] and round(r["nomes_certos"] / r["nomes"], 4) == r["recall_nomes"]))
    return out


def correcao_exp2() -> list[dict]:
    out = []
    for conj in ("dev", "teste"):
        d = _ler(f"senado/correcao-pelo-som-exp2-{conj}.json")
        ok = len(d["lista_trocas"]) == d["trocas"]
        partes = []
        for cfg in ("puro", "corrigido"):
            r = d["resultado"][cfg]
            wer = round((r["substituicoes"] + r["remocoes"] + r["insercoes"]) / r["palavras_referencia"], 4)
            ok = ok and wer == r["wer"]
            partes.append(f"{cfg} WER {wer:.2%}, nomes {r['nomes_acertados']}/{r['nomes_na_referencia']}")
        out.append(_linha(f"experimento 2 ({conj}): " + "; ".join(partes) + f"; {d['trocas']} trocas",
                          f"senado/correcao-pelo-som-exp2-{conj}.json", ok))
    return out


def registro_alinhado() -> list[dict]:
    r = _ler("senado/registro-teste.json")["resultados"]["10"]
    frac = r["palavras_com_tempo"] / r["palavras_no_trecho"]
    nat = r["nat_escrito_nao_ouvido"] + r["nat_falado_nao_registrado"]
    horas = r["segundos"] / 3600
    return [_linha(f"registro alinhado, teste (L=10): {frac:.1%} das palavras com tempo; inserções "
                   f"{r['ins_detectadas']}/{r['ins_tentadas']}, remoções {r['rem_detectadas']}/{r['rem_tentadas']}; "
                   f"{nat} divergências naturais em {horas:.1f} h", "senado/registro-teste.json",
                   round(frac, 4) == r["fracao_com_tempo"]
                   and r["recall_insercao"] == round(r["ins_detectadas"] / r["ins_tentadas"], 4)
                   and r["recall_remocao"] == round(r["rem_detectadas"] / r["rem_tentadas"], 4)
                   and round(nat / horas, 2) == r["naturais_por_hora"])]


def atribuicao_blocos() -> list[dict]:
    d = _ler("senado/atribuicao-blocos.json")
    t = d["total"]
    soma = {k: sum(b[k] for b in d["blocos"]) for k in ("palavras_rotuladas",)}
    pub, maq = t["publicavel"], t["maquina"]
    ok = (soma["palavras_rotuladas"] == t["palavras_rotuladas"]
          and pub["certo"] == sum(b["publicavel"]["certo"] for b in d["blocos"])
          and maq["tipo_1"] == sum(b["maquina"]["tipo_1"] for b in d["blocos"])
          and round(pub["atribuidas"] / t["palavras_rotuladas"], 4) == pub["cobertura"]
          and round(maq["certo"] / maq["atribuidas"], 4) == maq["precisao"])
    return [_linha(f"atribuição só pelo áudio, Senado: publicável {pub['atribuidas']} de {t['palavras_rotuladas']} "
                   f"palavras ({pub['cobertura']:.1%}); com propagação, {maq['precisao']:.0%} certas",
                   "senado/atribuicao-blocos.json", ok)]


def diarizacao_aberta() -> list[dict]:
    d = _ler("itaperuna/diarizacao-aberta-r2.json")
    f1 = d["fase_1_re_rodada"]
    jan = d["por_criterio"]["janela"]["diarizacao_aberta"]
    uf = d["por_criterio"]["ultima_fala"]["diarizacao_aberta"]
    cob = lambda x: round((x["certas"] + x["tipo_1"]) / x["palavras_referencia"], 4) == x["cobertura"]
    out = [
        _linha(f"diarização, regra do protocolo (janela): tipo 1 {f1['tipo_1']} -> {jan['tipo_1']}, "
               f"certas {f1['certas']} -> {jan['certas']}, cobertura {f1['cobertura']:.3f} -> {jan['cobertura']:.3f}",
               "itaperuna/diarizacao-aberta-r2.json", cob(f1) and cob(jan)),
        _linha(f"diarização, emenda 1 (última fala): tipo 1 {f1['tipo_1']} -> {uf['tipo_1']}, "
               f"certas {f1['certas']} -> {uf['certas']}, cobertura {f1['cobertura']:.3f} -> {uf['cobertura']:.3f}",
               "itaperuna/diarizacao-aberta-r2.json", cob(uf)),
    ]
    c = _ler("itaperuna/comparacao-codificadores.json")["codificadores"]
    for nome, v in sorted(c.items()):
        if not v.get("R2"):
            continue
        pz = v["R2"]["P_pureza"]
        minoria = sum(sum(a["falantes"].values()) - max(a["falantes"].values()) for a in pz["agrupamentos_impuros"])
        out.append(_linha(f"emenda 2, {nome}: pureza P = {pz['palavras_fora_da_maioria']} palavras fora da maioria",
                          "itaperuna/comparacao-codificadores.json", minoria == pz["palavras_fora_da_maioria"]))
    return out


# Experimento 1: as curvas são refeitas das pontuações por janela gravadas no próprio arquivo, com a mesma
# AUC (Mann-Whitney, empate conta meio) e o mesmo bootstrap por sessão (semente e réplicas fixas) da medição.
EXP1_TIPOS = ("frase_apagada", "frase_inserida", "nome_trocado")
EXP1_SEMENTE, EXP1_REPS = 20261110, 2000


def _auc(intactas: list[float], editadas: list[float]) -> float | None:
    from bisect import bisect_left, bisect_right
    if not intactas or not editadas:
        return None
    s = sorted(intactas)
    n = len(s)
    total = 0.0
    for e in editadas:
        menores_ou_iguais = bisect_right(s, e)
        total += (n - menores_ou_iguais) + 0.5 * (menores_ou_iguais - bisect_left(s, e))
    return total / (n * len(editadas))


def _percentil(xs: list[float], p: float) -> float:
    import math
    s = sorted(xs)
    if len(s) == 1:
        return s[0]
    pos = (len(s) - 1) * p
    i = int(math.floor(pos))
    f = pos - i
    return s[i] if i + 1 >= len(s) else s[i] * (1 - f) + s[i + 1] * f


def _curva_exp1(intactas: list[tuple[str, float]], editadas: list[tuple[str, float]]) -> dict:
    import random
    por: dict[str, tuple[list[float], list[float]]] = {}
    for s, v in intactas:
        por.setdefault(s, ([], []))[0].append(v)
    for s, v in editadas:
        por.setdefault(s, ([], []))[1].append(v)
    sessoes = sorted(por)
    rng = random.Random(EXP1_SEMENTE)
    valores, descartadas = [], 0
    for _ in range(EXP1_REPS):
        ints, eds = [], []
        for _ in sessoes:
            i, e = por[rng.choice(sessoes)]
            ints += i
            eds += e
        a = _auc(ints, eds)
        if a is None:
            descartadas += 1
        else:
            valores.append(a)
    return {"auc": _auc([v for _, v in intactas], [v for _, v in editadas]),
            "auc_ic95": [_percentil(valores, 0.025), _percentil(valores, 0.975)] if valores else None,
            "bootstrap_reps": EXP1_REPS, "bootstrap_descartadas": descartadas, "sessoes": len(sessoes),
            "janelas_intactas": len(intactas), "janelas_editadas": len(editadas)}


def _iguais(a, b) -> bool:
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(_iguais(x, y) for x, y in zip(a, b))
    if isinstance(a, float) or isinstance(b, float):
        return a is not None and b is not None and abs(a - b) <= 1e-12
    return a == b


def refazer_experimento1(d: dict) -> dict:
    """Curvas, custo, fração roteada e veredito refeitos das janelas gravadas em `quartos`."""
    intactas, editadas = [], {t: [] for t in EXP1_TIPOS}
    sem_pont = {t: 0 for t in EXP1_TIPOS}
    for q in d["quartos"]:
        for j in q["intacto"]["janelas"]:
            if not j["borda"] and j["pontuacao"] is not None:
                intactas.append((q["sessao"], j["pontuacao"]))
        for e in q["edicoes"]:
            for p in e["pontuacoes"]:
                if p["borda"]:
                    continue
                if p["pontuacao"] is None:
                    sem_pont[e["tipo"]] += 1
                else:
                    editadas[e["tipo"]].append((q["sessao"], p["pontuacao"]))
    curva = {t: _curva_exp1(intactas, editadas[t]) for t in EXP1_TIPOS}
    todas = [x for t in EXP1_TIPOS for x in editadas[t]]
    curva["todas"] = _curva_exp1(intactas, todas)
    horas = sum(q["duracao_s"] for q in d["quartos"]) / 3600
    alin = sum(q["cpu_s"]["alinhamento"] for q in d["quartos"]) / horas
    deco = sum(q["cpu_s"]["transcricao"] for q in d["quartos"]) / horas
    limiar = d["resultado"]["roteamento"]["limiar"]
    tot = rot = 0.0
    for q in d["quartos"]:
        for j in q["intacto"]["janelas"]:
            tot += j["t1"] - j["t0"]
            if j["borda"] or j["pontuacao"] is None or j["pontuacao"] <= limiar:
                rot += j["t1"] - j["t0"]
    ap = d["aplicado"]
    mortes = [t for t in EXP1_TIPOS if curva[t]["auc"] < ap["auc_minima"]]
    razao = alin / deco
    morre = bool(mortes) or razao > ap["razao_custo_maxima"]
    return {"curva": curva, "razao": razao, "fracao_roteada": rot / tot, "sem_pontuacao": sem_pont,
            "veredito": "morre" if morre else "sobrevive", "abaixo": mortes,
            "limiar_pela_regra": _limiar_quantil([v for _, v in todas],
                                                 d["parametros"]["regra_limiar_roteamento"]["fracao_editadas_abaixo"])}


def _limiar_quantil(editadas: list[float], fracao: float) -> float | None:
    """A regra do limiar da medição: a pontuação abaixo da qual (ou igual) fica a fração pedida das editadas."""
    import math
    if not editadas:
        return None
    return sorted(editadas)[max(0, math.ceil(float(fracao) * len(editadas)) - 1)]


def experimento1() -> list[dict]:
    """Experimento 1, desenvolvimento e teste: cada número do resultado gravado refeito das janelas do mesmo
    arquivo; o limiar do teste comparado com o do arquivo do desenvolvimento."""
    out = []
    dev = _ler("senado/experimento1-dev.json")
    for nome, d in (("desenvolvimento", dev), ("teste", _ler("senado/experimento1-teste.json"))):
        rel = f"senado/experimento1-{'dev' if nome == 'desenvolvimento' else 'teste'}.json"
        r = refazer_experimento1(d)
        g = d["resultado"]
        for t in (*EXP1_TIPOS, "todas"):
            c, gc = r["curva"][t], g["curva"][t]
            ok = all(_iguais(c[k], gc[k]) for k in c)
            out.append(_linha(f"experimento 1, {nome}, {t}: AUC {c['auc']:.4f} (IC 95% {c['auc_ic95'][0]:.2f} a "
                              f"{c['auc_ic95'][1]:.2f}), {c['janelas_intactas']} janelas intactas e "
                              f"{c['janelas_editadas']} editadas, {c['bootstrap_descartadas']} réplicas descartadas",
                              rel, ok))
        custo = g["custo_cpu_s_por_hora"]
        out.append(_linha(f"experimento 1, {nome}: razão de custo alinhamento/decodificação {r['razao']:.4f}; "
                          f"fração do áudio roteada {r['fracao_roteada']:.4f}", rel,
                          _iguais(r["razao"], custo["razao_alinhamento_decodificacao"])
                          and _iguais(r["fracao_roteada"], g["roteamento"]["fracao_audio_roteada"])))
        out.append(_linha(f"experimento 1, {nome}: veredito \"{r['veredito']}\" pelo critério aplicado "
                          f"(AUC abaixo de {d['aplicado']['auc_minima']} em {len(r['abaixo'])} de 3 tipos)", rel,
                          r["veredito"] == d["veredito"] and len(r["abaixo"]) == len(d["motivos"])))
        sem = d["diagnostico"]["janelas_editadas_sem_pontuacao"]
        out.append(_linha(f"experimento 1, {nome}: janelas editadas sem pontuação {r['sem_pontuacao']}", rel,
                          r["sem_pontuacao"] == sem))
        if nome == "desenvolvimento":
            out.append(_linha(f"experimento 1, desenvolvimento: limiar {r['limiar_pela_regra']:.4f} pela regra do "
                              f"quantil das editadas", rel, _iguais(r["limiar_pela_regra"], g["roteamento"]["limiar"])))
        else:
            out.append(_linha(f"experimento 1, teste: limiar reusado do desenvolvimento ({g['roteamento']['limiar']:.4f})",
                              "senado/experimento1-teste.json contra senado/experimento1-dev.json",
                              g["roteamento"]["limiar"] == dev["resultado"]["roteamento"]["limiar"]))
    return out


def recoleta_readme() -> list[dict]:
    """docs/numeros.md cita a recoleta dos votos municipais (10 votações, 0 iguais) a partir da amostra
    versionada."""
    d = json.loads((RAIZ / "dados" / "amostra" / "votos-municipais-resumo.json").read_text(encoding="utf-8"))
    leia = NUMEROS.read_text(encoding="utf-8")
    v = d.get("verificacao", {})
    n, iguais = v.get("recoleta_amostra"), v.get("recoleta_igual")
    frase = f"`recoleta_amostra` {n}, `recoleta_igual` {iguais}"
    return [_linha(f"numeros.md, recoleta: {n} votações, {iguais} iguais", "dados/amostra/votos-municipais-resumo.json",
                   n == 10 and iguais == 0 and frase in leia)]


def datas_do_painel_e_dos_limites() -> list[dict]:
    """Cada data citada numa linha da tabela da seção "Contagens" de docs/numeros.md (coluna data e período na
    definição) está no arquivo que a linha cita; e a data da recoleta, na seção "Recoleta dos votos municipais", está
    no resumo dos votos municipais."""
    import re as _re
    leia = NUMEROS.read_text(encoding="utf-8")
    secao = leia.split("## Contagens", 1)[1].split("\n## ", 1)[0]
    out, arqs_ant = [], []
    for linha in secao.split("\n"):
        if not linha.startswith("| ") or linha.startswith("| medida") or linha.startswith("|---"):
            continue
        cel = [c.strip() for c in linha.strip("|").split("|")]
        achados = _re.findall(r"`(dados/[^`]+)`", cel[-1])
        arqs = achados or arqs_ant
        arqs_ant, arq = arqs, ", ".join(arqs)
        texto = "".join((RAIZ / a).read_text(encoding="utf-8") for a in arqs)
        for d in sorted(set(_re.findall(r"\b(\d{2})/(\d{2})/(\d{4})\b", linha))):
            br, iso = "/".join(d), f"{d[2]}-{d[1]}-{d[0]}"
            out.append(_linha(f"numeros.md, {cel[0]}: data {br}", arq, br in texto or iso in texto))
    limites = leia.split("\n## Recoleta", 1)[1].split("\n## ", 1)[0]
    par = next(p for p in limites.split("\n\n") if "recoleta" in p)
    res = (RAIZ / "dados" / "amostra" / "votos-municipais-resumo.json").read_text(encoding="utf-8")
    for d in sorted(set(_re.findall(r"\b\d{2}/\d{2}/\d{4}\b", par))):
        out.append(_linha(f"numeros.md, recoleta: data {d}", "dados/amostra/votos-municipais-resumo.json", d in res))
    return out


def data_do_benchmark_readme() -> list[dict]:
    """pesquisa/RESULTADOS.md diz qual data do benchmark é a da medição e qual é a do pareamento, as duas lidas dos
    arquivos."""
    medido = str(_ler("senado/benchmark.json")["medido_em"])[:10]
    calculado = str(_ler("senado/benchmark-pareado.json")["calculado_em"])[:10]
    br = lambda iso: "/".join(reversed(iso.split("-")))  # noqa: E731
    secao = README.read_text(encoding="utf-8").split("\n", 1)[1].split("\n## ", 1)[0]
    frase = (f"a data é a da medição (`medido_em` de `benchmark.json`, {br(medido)}); {br(calculado)} é o "
             f"`calculado_em` de `benchmark-pareado.json`")
    return [_linha(f"RESULTADOS, benchmark do Senado: medição {br(medido)}, pareamento {br(calculado)}",
                   "senado/benchmark.json e senado/benchmark-pareado.json", frase in secao)]


# Recuperação de nomes depois da decodificação. Tudo é refeito das linhas por sessão (`por_sessao`) do resultado: as
# diferenças de cada sessão a partir das contagens do controle e do método, e daí o p (enumerando os sinais), os ganhos,
# os IC 95% (bootstrap de sessões com a semente e as réplicas do script congelado), o ΔWER, as somas de S e D, os vetos e
# a decisão, comparados com o `decisao` gravado no mesmo arquivo.
NOMES_SEMENTE, NOMES_REPS = 20261127, 10000
NOMES_ALFA, NOMES_TROCAS_MAX = 0.05, 0.05


def _sessao_nomes(x: dict) -> dict:
    """As diferenças de uma sessão, refeitas das contagens do controle e do método."""
    c, m = x["controle"], x["metodo"]
    return {"sessao": x["sessao"], "N": c["N"], "nomes_ref": c["nomes_ref"],
            "d_nomes": m["nomes_certos"] - c["nomes_certos"],
            "d_S": m["S"] - c["S"], "d_D": m["D"] - c["D"], "d_I": m["I"] - c["I"],
            "d_err": (m["S"] + m["D"] + m["I"]) - (c["S"] + c["D"] + c["I"]),
            "inv_metodo": m["nomes_inventados"], "inv_controle": c["nomes_inventados"],
            "trocas_certas": x["trocas_certas"], "trocas_erradas": x["trocas_erradas"]}


def _perm_sinais_unilateral(difs: list[int]) -> float:
    """p unilateral exato (H1: soma > 0), enumerando os 2^k sinais das k diferenças não nulas."""
    import itertools
    d = [x for x in difs if x != 0]
    obs = sum(d)
    if not d:
        return 1.0
    cont = sum(1 for s in itertools.product((1, -1), repeat=len(d)) if sum(a * abs(b) for a, b in zip(s, d)) >= obs)
    return cont / 2 ** len(d)


def _ganho_nomes(ss: list[dict]) -> float:
    return 100 * sum(x["d_nomes"] for x in ss) / (sum(x["nomes_ref"] for x in ss) or 1)


def _delta_wer(ss: list[dict]) -> float:
    return 100 * sum(x["d_err"] for x in ss) / (sum(x["N"] for x in ss) or 1)


def _ic_sessoes(ss: list[dict], estat) -> tuple[float, float]:
    import random
    rng = random.Random(NOMES_SEMENTE)
    n = len(ss)
    vals = sorted(estat([rng.choice(ss) for _ in range(n)]) for _ in range(NOMES_REPS))
    return vals[int(0.025 * NOMES_REPS)], vals[int(0.975 * NOMES_REPS) - 1]


def _clopper_pearson_sup(x: int, n: int, conf: float = 0.95) -> float:
    """Limite superior exato (bilateral) de uma proporção binomial, por bisseção na cauda."""
    from math import comb
    if x >= n:
        return 1.0
    alvo = (1 - conf) / 2
    cauda = lambda p: sum(comb(n, k) * p ** k * (1 - p) ** (n - k) for k in range(x + 1))  # noqa: E731
    lo, hi = x / n, 1.0
    for _ in range(100):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if cauda(mid) > alvo else (lo, mid)
    return (lo + hi) / 2


def _n_para_limite(conf: float, limite: float = 0.05) -> int:
    """Quantas trocas sem nenhum erro põem o limite superior de Clopper-Pearson abaixo de `limite`."""
    n = 1
    while _clopper_pearson_sup(0, n, conf) >= limite:
        n += 1
    return n


def refazer_nomes(sessoes: list[dict], x_pp: float, y_pp: float) -> dict:
    """A regra de decisão do protocolo (seção 4.3), refeita das linhas por sessão."""
    ss = [_sessao_nomes(x) for x in sessoes]
    p = _perm_sinais_unilateral([x["d_nomes"] for x in ss])
    ganho, dw = _ganho_nomes(ss), _delta_wer(ss)
    ic_g, ic_w = _ic_sessoes(ss, _ganho_nomes), _ic_sessoes(ss, _delta_wer)
    verif = sum(x["trocas_certas"] + x["trocas_erradas"] for x in ss)
    erradas = sum(x["trocas_erradas"] for x in ss)
    criterios = {"nomes_p": p < NOMES_ALFA, "nomes_ganho_x": ganho >= x_pp, "wer_y": ic_w[1] <= y_pp,
                 "inventados_por_sessao": all(x["inv_metodo"] <= x["inv_controle"] for x in ss),
                 "trocas_erradas": (erradas / verif <= NOMES_TROCAS_MAX) if verif else True,
                 "S_nao_piora": sum(x["d_S"] for x in ss) <= 0, "D_nao_piora": sum(x["d_D"] for x in ss) <= 0}
    vive = all(criterios.values())
    return {"sessoes": len(ss), "p_unilateral": p, "ganho_nomes_pp": round(ganho, 4),
            "ic95_ganho_nomes_pp": [round(v, 4) for v in ic_g], "delta_wer_pp": round(dw, 4),
            "ic95_delta_wer_pp": [round(v, 4) for v in ic_w], "trocas_verificaveis": verif, "trocas_erradas": erradas,
            "criterios": criterios, "vive": vive,
            "leitura": "passa" if vive else "não passa: sem evidência a favor do método (não é refutação)",
            "_bruto": {"ganho": ganho, "dw": dw, "ic_g": ic_g, "ic_w": ic_w, "ss": ss}}


def _textos_dos_nomes(d: dict, ab: dict) -> dict[str, list[str]]:
    """Os números que pesquisa/RESULTADOS.md, a tabela de pesquisa/README.md e a ficha citam, escritos a partir do
    resultado."""
    pr = d["principal"]["por_sessao"]
    r = refazer_nomes(pr, d["x_pp"], d["y_pp"])["_bruto"]
    c = sum(x["controle"]["nomes_certos"] for x in pr)
    m = sum(x["metodo"]["nomes_certos"] for x in pr)
    tot = sum(x["nomes_ref"] for x in pr)
    sc, sm = sum(x["controle"]["S"] for x in pr), sum(x["metodo"]["S"] for x in pr)
    dc, dm = sum(x["controle"]["D"] for x in pr), sum(x["metodo"]["D"] for x in pr)
    difs = [x["d_nomes"] for x in r["ss"]]
    ganham, perdem = sum(1 for v in difs if v > 0), sum(1 for v in difs if v < 0)
    p = _perm_sinais_unilateral(difs)
    verif = sum(x["trocas_certas"] + x["trocas_erradas"] for x in pr)
    erradas = sum(x["trocas_erradas"] for x in pr)
    trocas = sum(x["trocas"] for x in pr)
    cp = _clopper_pearson_sup(erradas, verif)
    maior = max(r["ss"], key=lambda x: x["d_nomes"])
    sem = [x for x in r["ss"] if x["sessao"] != maior["sessao"]]
    p_sem = _perm_sinais_unilateral([x["d_nomes"] for x in sem])
    cf = d["conferencia"]["por_sessao"]
    comum = {x["sessao"] for x in pr} & {x["sessao"] for x in cf}
    difere = sum(1 for x in cf if _sessao_nomes(x)["d_nomes"] != 0)
    so_conf = [x for x in cf if x["sessao"] not in comum]
    difere_so = sum(1 for x in so_conf if _sessao_nomes(x)["d_nomes"] != 0)
    pct = lambda a: _virgula(100 * a / tot, 1)  # noqa: E731
    linha = [
        f"de {c} para {m} de {tot} ({pct(c)}% para {pct(m)}%",
        f"+{_virgula(r['ganho'], 2)} pontos, IC 95% de {_virgula(r['ic_g'][0], 2)} a {_virgula(r['ic_g'][1], 2)}, "
        f"contra o mínimo X = {d['x_pp']:g}",
        f"{ganham} sessões ganham e {'nenhuma' if perdem == 0 else perdem} perde",
        f"p = {_virgula(p, 4)}",
        f"ΔWER de {_virgula(r['dw'], 3)} ponto (IC 95% de {_virgula(r['ic_w'][0], 3)} a {_virgula(r['ic_w'][1], 3)}, "
        f"contra o máximo Y = {_virgula(d['y_pp'], 2)}",
        f"substituições de {_milhar(sc)} para {_milhar(sm)}, remoções iguais ({_milhar(dc)})" if dc == dm
        else f"remoções de {_milhar(dc)} para {_milhar(dm)}",
        f"{erradas} trocas erradas em {verif} (limite superior de 95% de {_virgula(100 * cp, 1)}%",
        f"{maior['d_nomes']} dos {sum(difs)} nomes vêm de uma sessão, e sem ela o ganho é de "
        f"+{_virgula(_ganho_nomes(sem), 2)} pontos ({sum(x['d_nomes'] for x in sem)} de {sum(x['nomes_ref'] for x in sem)}), "
        f"p = {_virgula(p_sem, 4)}",
        f"repete {len(comum)} das {len(pr)}",
        f"menor p possível de {_virgula(1 / 2 ** difere, 3)}",
    ]
    ficha = linha[:8] + [f"repete {len(comum)} das {len(pr)} sessões da principal",
                         f"com {difere} sessões que diferem o menor p possível na permutação é 1/{2 ** difere} = "
                         f"{_virgula(1 / 2 ** difere, 3)}",
                         f"de 95% (Clopper-Pearson, bilateral) para {erradas} em {verif} é de {_virgula(100 * cp, 1)}%",
                         f"{trocas} trocas, todas verificáveis" if trocas == verif else f"{trocas} trocas, {verif} verificáveis",
                         f"unilateral, {_virgula(100 * _clopper_pearson_sup(erradas, verif, 0.90), 1)}%",
                         f"Uma taxa real de 5% daria {erradas} erros em {verif} trocas com probabilidade de "
                         f"{round(100 * 0.95 ** verif)}%" if erradas == 0 else "",
                         f"seriam precisas {_n_para_limite(0.90)} trocas sem erro pelo limite unilateral, "
                         f"{_n_para_limite(0.95)} pelo bilateral",
                         f"Nas {len(so_conf)} sessões que só estão nela, {difere_so} diferem, e o menor p possível é "
                         f"{_virgula(1 / 2 ** difere_so, 2)}",
                         ab["sha256_script"], ab["sha256_modulo"]]
    indice = [f"de {c} para {m} de {tot}", f"p = {_virgula(p, 4)}", f"{erradas} trocas erradas em {verif}",
              f"menor p possível de {_virgula(1 / 2 ** difere, 3)}"]
    return {"README": linha, "ficha": ficha, "indice": indice}


def nomes() -> list[dict]:
    """Recuperação de nomes: linhas por sessão coerentes, decisão refeita delas, marcador coerente com o resultado, e os
    números de pesquisa/RESULTADOS.md, da tabela de pesquisa/README.md e da ficha escritos a partir do arquivo."""
    d, ab = _ler("senado/nomes-teste-resultado.json"), _ler("senado/nomes-teste-aberto.json")
    rel = "senado/nomes-teste-resultado.json"
    out = [_linha(f"nomes: X = {d['x_pp']} e Y = {d['y_pp']} iguais no resultado e no marcador (aberto em {ab['aberto_em']})",
                  "senado/nomes-teste-aberto.json contra senado/nomes-teste-resultado.json",
                  (d["x_pp"], d["y_pp"]) == (ab["x_pp"], ab["y_pp"]))]
    for analise in ("principal", "conferencia"):
        sess = d[analise]["por_sessao"]
        campos = ("N", "nomes_ref", "d_nomes", "d_S", "d_D", "d_I", "d_err", "inv_metodo", "inv_controle")
        incoerentes = [x["sessao"] for x in sess if any(_sessao_nomes(x)[k] != x[k] for k in campos)
                       or x["metodo"]["N"] != x["controle"]["N"]
                       or x["trocas"] < x["trocas_certas"] + x["trocas_erradas"]]
        out.append(_linha(f"nomes, {analise}: {len(sess)} linhas por sessão, diferenças refeitas das contagens do controle e "
                          f"do método ({len(incoerentes)} incoerentes)", rel, not incoerentes))
        r, g = refazer_nomes(sess, d["x_pp"], d["y_pp"]), d[analise]["decisao"]
        b = r["_bruto"]
        ss = b["ss"]
        difs = [x["d_nomes"] for x in ss]
        out += [
            _linha(f"nomes, {analise}: p unilateral {r['p_unilateral']:.7f} pela enumeração dos sinais "
                   f"({sum(1 for v in difs if v > 0)} sessões a favor, {sum(1 for v in difs if v < 0)} contra)", rel,
                   r["p_unilateral"] == g["p_unilateral"]),
            _linha(f"nomes, {analise}: ganho agregado {r['ganho_nomes_pp']:.4f} pp, IC 95% {r['ic95_ganho_nomes_pp']}", rel,
                   (r["ganho_nomes_pp"], r["ic95_ganho_nomes_pp"]) == (g["ganho_nomes_pp"], g["ic95_ganho_nomes_pp"])),
            _linha(f"nomes, {analise}: ΔWER agregado {r['delta_wer_pp']:.4f} pp, IC 95% {r['ic95_delta_wer_pp']}", rel,
                   (r["delta_wer_pp"], r["ic95_delta_wer_pp"]) == (g["delta_wer_pp"], g["ic95_delta_wer_pp"])),
            _linha(f"nomes, {analise}: soma de S {sum(x['d_S'] for x in ss):+d}, de D {sum(x['d_D'] for x in ss):+d}, "
                   f"de I {sum(x['d_I'] for x in ss):+d} (método menos controle)", rel,
                   all(r["criterios"][k] == g["criterios"][k] for k in ("S_nao_piora", "D_nao_piora"))),
            _linha(f"nomes, {analise}: vetos, inventados por sessão "
                   f"{'ok' if r['criterios']['inventados_por_sessao'] else 'falha'}; trocas erradas {r['trocas_erradas']} "
                   f"de {r['trocas_verificaveis']} verificáveis", rel,
                   r["criterios"]["inventados_por_sessao"] == g["criterios"]["inventados_por_sessao"]
                   and (r["trocas_verificaveis"], r["trocas_erradas"]) == (g["trocas_verificaveis"], g["trocas_erradas"])
                   and r["criterios"]["trocas_erradas"] == g["criterios"]["trocas_erradas"]),
            _linha(f"nomes, {analise}: decisão \"{r['leitura']}\" ({sum(r['criterios'].values())} de "
                   f"{len(r['criterios'])} critérios)", rel,
                   all(r[k] == g[k] for k in ("sessoes", "criterios", "vive", "leitura"))),
        ]
    pr = {x["sessao"] for x in d["principal"]["por_sessao"]}
    cf = d["conferencia"]["por_sessao"]
    comum = pr & {x["sessao"] for x in cf}
    difere = sum(1 for x in cf if _sessao_nomes(x)["d_nomes"] != 0)
    out.append(_linha(f"nomes, conferência: {len(comum)} das {len(cf)} sessões também na principal; {difere} diferem, "
                      f"menor p possível 1/{2 ** difere} = {1 / 2 ** difere:.3f}", rel,
                      _perm_sinais_unilateral([1] * difere) == 1 / 2 ** difere))
    textos = _textos_dos_nomes(d, ab)
    linha_readme = tabela_pesquisa_readme().get("Recuperação de", "")
    idx = (PESQ / "README.md").read_text(encoding="utf-8")
    linha_idx = next((l for l in idx.splitlines() if l.startswith("| [nomes-pos-decodificacao]")), "")
    ficha = (FICHAS / "nomes-pos-decodificacao" / "README.md").read_text(encoding="utf-8")
    for onde, texto, fonte in (("README", linha_readme, "pesquisa/RESULTADOS.md"), ("indice", linha_idx, "pesquisa/README.md"),
                               ("ficha", ficha, "pesquisa/experimentos/nomes-pos-decodificacao/README.md")):
        out += [_linha(f"{fonte}, nomes: \"{e}\"", rel + " e senado/nomes-teste-aberto.json", e in texto)
                for e in textos[onde]]
    return out


BLOCOS = [benchmark_senado, alocacao, correcao_exp2, registro_alinhado, atribuicao_blocos, diarizacao_aberta,
          experimento1, mcnemar_goiania, readme, forca_readme, estado_e_data_readme, limite_da_correcao_pelo_som, sessoes_nas_fichas, painel_readme,
          oradores_publicados, textos_da_pesquisa, recoleta_readme, datas_do_painel_e_dos_limites, data_do_benchmark_readme,
          nomes]


def tudo() -> dict:
    return {"numeros": [x for b in BLOCOS for x in b()], "sha256": conferir_sha256()}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    r = tudo()
    ok = all(x["bate"] for x in r["numeros"]) and all(x["bate"] for x in r["sha256"])
    if a.json:
        print(json.dumps({**r, "ok": ok}, ensure_ascii=False, indent=1))
    else:
        for x in r["numeros"]:
            print(("ok    " if x["bate"] else "DIFERE"), x["numero"], f"[{x['fonte']}]")
        ruins = [x["arquivo"] for x in r["sha256"] if not x["bate"]]
        print(f"sha256: {len(r['sha256']) - len(ruins)}/{len(r['sha256'])} arquivos conferem"
              + (f"; diferem: {', '.join(ruins)}" if ruins else ""))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
