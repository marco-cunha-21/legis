#!/usr/bin/env python3
"""Última passada sobre todos os arquivos de dados do portal: tira CPF, RG, telefone, e-mail e data de nascimento de todo
texto livre, e lista para revisão humana os trechos que parecem endereço residencial de particular.

Uso: limpar_pessoais.py <pasta dados do portal> [--conferir] [--enderecos <arquivo.json>]

Por que existe: até 12/11/2026, a máscara de dado pessoal rodava só nos arquivos de votações
municipais. Sobravam um CPF de microempreendedor dentro de uma ementa municipal (o CPF faz parte do nome empresarial
do MEI), um CPF dito em plenário na transcrição oficial da Câmara e telefones e e-mails de gabinete nos discursos.
Uma segunda conferência, no mesmo dia, achou RG e data de nascimento de particular em ementa municipal, e
grafias de telefone e CPF que a regra não pegava.

Regras, iguais para todo arquivo:
  CPF        000.000.000-00, 000000000-00, 000 000 000 00, 00000000000 (qualquer mistura de ponto, espaço, hífen),
             só com dígito verificador válido                                                  -> [CPF omitido]
  RG         "RG" (ou "R.G.") seguido de número de 7 a 10 dígitos, com ou sem pontuação: RG 31.415.926-5, RG nº 1234567,
             RG: MG-12.345.678. RG funcional de policial (RG 70.123, RGPM 812346, RG 812345-6: 5 ou 6 dígitos, sem
             contar o dígito verificador depois do hífen) é identificação de agente público em moção oficial e fica
                                                                                                 -> [RG omitido]
  telefone   com DDD: (DD) 0000-0000, (DD) 90000-0000, (DD) 9 0000-0000, (DD) 90000 0000, DD 90000-0000, DD 9 0000-0000;
             sem DDD ou só dígitos (90000-0000, 9 0000-0000, DD900000000, DD00000000): só depois de palavra de contato
             (fone, tel., telefone, celular, cel., whatsapp, zap, contato, ligar...), porque sem ela a mesma grafia é
             número de processo, protocolo ou lei                                                -> [telefone omitido]
  e-mail     qualquer endereço                                                                   -> [e-mail omitido]
  nascimento "nascido(a)/nasceu em/no dia/aos <data com dia>": a data vira [data omitida] e o resto fica
             ("nascida em <dia> de <mês> de <ano>" -> "nascida em [data omitida]"; só o ano fica como está).
             Não é dado pessoal, e fica: data com ano anterior a 1900 (o ano da própria
             data ou, sem ele, o "de AAAA" logo depois: "nascido no dia <dia> de <mês>, num aposto, de <ano>"); e data cujo sujeito, logo antes, é instituição e não pessoa: artigo ou demonstrativo + um
             substantivo de instituição da lista NAO_PESSOA + até três palavras, com ", que" opcional ("a escola
             municipal nasceu em", "o hospital, que nasceu em"). Na dúvida (sujeito que não se reconhece, ano que não
             se acha), mascara.
Só em texto: valor que é endereço web (http, https, dados/) não é tocado. CNPJ não é dado pessoal e fica.

Endereço residencial não tem regra segura (nome de rua é também o assunto de lei de denominação): não é mascarado.
Com --conferir, os candidatos (residente, domiciliado, Rua/Sítio ... nº perto de Sr., Sra., munícipe...) são listados
para revisão humana, no resumo e, com --enderecos, inteiros num arquivo. Eles não mudam o código de saída.

Com --conferir, não grava: só conta o que acharia e sai com erro se achar algo mascarável (para a verificação antes de
publicar).
"""
from __future__ import annotations

import argparse, collections, json, re, sys
from pathlib import Path

EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
# CPF: 3-3-3-2 dígitos, separados ou não por ponto/espaço (e hífen, barra ou ponto antes dos 2 últimos). Não pode estar
# colado a outro dígito, nem continuar como número maior (ponto, barra ou hífen seguido de dígito).
CPF = re.compile(r"(?<![\d./-])\d{3}[.\s]?\d{3}[.\s]?\d{3}[\s./-]?\d{2}(?!\d)(?![./-]\d)")
CPF_FMT = re.compile(r"\b\d{3}\.\d{3}\.\d{3}-\d{2}\b")          # mantido para quem importa o nome antigo
CPF_NU = re.compile(r"(?<![\d./-])\d{11}(?![\d./-])")            # idem
RG = re.compile(r"\bR\.?\s?G\.?(?!\s?PM)(?:\s*(?:n[º°o]\.?|n\.\s?º|nº|número|num\.)?\s*[:\-.]?\s*)(?:[A-Z]{2}\s?-?\s?)?"
                r"(\d{1,3}(?:[.\s]?\d{3}){1,3}(?:\s?-\s?[\dXx])?|\d{5,10}(?:\s?-\s?[\dXx])?)(?![\d])", re.I)
_DDD = r"[1-9][1-9]"
FONE = re.compile(
    rf"\(\s?{_DDD}\s?\)\s?(?:9[\s.]?)?\d{{4}}[\s.-]?\d{{4}}(?![\d])"          # (DD) [9] 0000-0000, com ou sem separador
    rf"|(?<![\d./-]){_DDD}\s(?:9[\s.]?)?\d{{4}}-\d{{4}}(?![\d])")              # DD [9] 0000-0000
CONTATO = (r"(?:fone|telefone|telefones|tel\.?|cel\.?|celular|whats\s?app|whats|zap|wpp|contato|contatos|ligar|ligue"
           r"|liga[çc][ãa]o)")
FONE_CTX = re.compile(
    rf"(\b{CONTATO}\s*(?:para\s+contato\s*)?[:\-–]?\s*(?:n[º°o]\.?\s*)?)"
    rf"(9[\s.]?\d{{4}}[\s.-]\d{{4}}|(?<![\d./-]){_DDD}9\d{{8}}(?![\d./-])|(?<![\d./-]){_DDD}[2-5]\d{{7}}(?![\d./-])"
    rf"|(?!20\d\d-20\d\d)[2-5]\d{{3}}-\d{{4}})(?![\d])", re.I)              # 2024-2025 é intervalo de anos
_MES = r"(?:janeiro|fevereiro|mar[çc]o|abril|maio|junho|julho|agosto|setembro|outubro|novembro|dezembro)"
NASC = re.compile(
    rf"(\b(?:nascid[oa]s?|nasceu)\s+(?:em|no\s+dia|aos|a)\s+)"
    rf"(\d{{1,2}}\s?[./-]\s?\d{{1,2}}\s?[./-]\s?\d{{2,4}}|\d{{1,2}}[º°o]?\s+(?:dias\s+do\s+m[êe]s\s+)?de\s+{_MES}\s+de\s+\d{{4}}"
    rf"|\d{{1,2}}[º°o]?\s+de\s+{_MES}(?!\s+de\s+\d))", re.I)
# Sujeito que não é pessoa, logo antes de "nasceu/nascido": artigo ou demonstrativo + um substantivo de instituição da
# lista abaixo, com até três palavras depois e ", que" opcional ("a escola municipal nasceu em", "o hospital, que nasceu
# em"). Sem o artigo colado ao substantivo não vale ("o presidente do clube nasceu em" é pessoa e é mascarado).
NAO_PESSOA = re.compile(r"(?<!\w)" r"(?:[Oo]|[Aa]|[Oo]s|[Aa]s|[Ee]ss[ea]|[Ee]st[ea]|[Nn]oss[oa])\s+(?:[Pp]rograma|[Pp]rojeto|[Mm]ovimento|[Pp]artido|[Hh]ospital|[Ee]scola|[Cc]ol[eé]gio|[Aa]ssocia[çc][ãa]o|[Ff]unda[çc][ãa]o|[Ii]nstitui[çc][ãa]o|[Uu]niversidade|[Ff]aculdade|[Ee]mpresa|[Cc]ooperativa|[Ss]indicato|[Ii]greja|[Pp]ar[óo]quia|[Cc]lube|[Jj]ornal|[Cc]idade|[Mm]unic[íi]pio|[Bb]airro|[Ff]esta|[Ff]eira|[Ee]vento|[Ss]ervi[çc]o)(?:\s+[\w-]+){0,3}(?:\s*,\s*que)?\s*$")
ANO_DEPOIS = re.compile(r"[^.;]{0,60}?(?<!\w)de\s+(\d{4})(?!\d)")


def _ano_nasc(data: str, depois: str) -> int | None:
    m = re.search(r"\d{4}", data)
    if m:
        return int(m.group(0))
    if re.search(r"\d{1,2}\s?[./-]\s?\d{1,2}\s?[./-]\s?\d{2}$", data):
        return None                      # ano com 2 dígitos: não dá para saber o século
    m = ANO_DEPOIS.match(depois)
    return int(m.group(1)) if m else None


def nascimento_mascaravel(t: str, ini: int, fim: int, data: str) -> bool:
    """A data de nascimento casada em t[ini:fim] é de pessoa e de 1900 em diante (ou na dúvida)?"""
    ano = _ano_nasc(data, t[fim:fim + 80])
    if ano is not None and ano < 1900:
        return False
    return not NAO_PESSOA.search(t[max(0, ini - 120):ini])


# Candidatos a endereço residencial de particular (só listados, nunca mascarados)
_LUGAR = (r"(?:Rua|R\.|Avenida|Av\.|Travessa|Tv\.|Alameda|Rodovia|Estrada|S[íi]tio|Fazenda|Ch[áa]cara|Quadra|Qd\.|Lote"
          r"|Conjunto|Residencial|Condom[íi]nio|Vila|bairro|distrito|povoado|comunidade|assentamento|linha)")
# "residente/domiciliado no Sítio X": só vira candidato com sinal de pessoa logo antes (Sr., Sra., Dona...), para não listar
# "médico residente" nem "famílias residentes no município"
END_PALAVRA = re.compile(rf"\b(?:residente|domiciliad[oa])\s+(?:e\s+domiciliad[oa]\s+)?(?:n[ao]|à|em)\s+(?:\S+\s+){{0,2}}?"
                         rf"{_LUGAR}\b", re.I)
END_RUA = re.compile(r"\b(Rua|R\.|Avenida|Av\.|Travessa|Tv\.|Alameda|Rodovia|S[íi]tio|Fazenda|Ch[áa]cara|Quadra|Qd\.)\s+"
                     r"[^,;\n]{2,60}?,?\s*(?:n[º°o]\.?|número|nº)\s*\d+", re.I)
END_PESSOA = re.compile(r"(?<!nossa )(?<!nosso )\b(Sr\.?|Sra\.?|Senhor|Senhora|Dona|D\.|mun[íi]cipe|morador[a]?|resid[êe]ncia)\s",
                        re.I)                                  # "Nossa Senhora" é nome de bairro, praça, capela

MASCARAS = ("cpf", "rg", "telefone", "email", "nascimento")


def cpf_valido(d: str) -> bool:
    d = re.sub(r"\D", "", d)
    if len(d) != 11 or d == d[0] * 11:
        return False
    for n in (9, 10):
        s = sum(int(d[i]) * (n + 1 - i) for i in range(n))
        if (s * 10 % 11) % 10 != int(d[n]):
            return False
    return True


def limpar_texto(t: str, cont: collections.Counter) -> str:
    if t.startswith(("http://", "https://", "dados/")):
        return t
    def cpf(m):
        if cpf_valido(m.group(0)):
            cont["cpf"] += 1; return "[CPF omitido]"
        return m.group(0)
    t = CPF.sub(cpf, t)
    def rg(m):                       # RG civil tem 7 a 10 dígitos; RG funcional de PM (5 ou 6) é de agente público e fica
        # o dígito verificador depois do hífen não conta ("RG 812345-6" é funcional, 6 dígitos)
        if 7 <= len(re.sub(r"\D", "", re.sub(r"\s?-\s?[\dXx]$", "", m.group(1)))) <= 10:
            cont["rg"] += 1; return "[RG omitido]"
        return m.group(0)
    t = RG.sub(rg, t)
    t, n = FONE.subn("[telefone omitido]", t); cont["telefone"] += n
    t, n = FONE_CTX.subn(lambda m: m.group(1) + "[telefone omitido]", t); cont["telefone"] += n
    t, n = EMAIL.subn("[e-mail omitido]", t); cont["email"] += n
    def nasc(m):
        if nascimento_mascaravel(t, m.start(), m.end(), m.group(2)):
            cont["nascimento"] += 1; return m.group(1) + "[data omitida]"
        return m.group(0)
    t = NASC.sub(nasc, t)
    return t


def candidatos_endereco(t: str) -> list[str]:
    """Trechos (±80 caracteres) que parecem endereço residencial de particular. Só para revisão humana."""
    if t.startswith(("http://", "https://", "dados/")):
        return []
    out = []
    for m in END_PALAVRA.finditer(t):
        if END_PESSOA.search(t[max(0, m.start() - 150):m.start()]):
            out.append(t[max(0, m.start() - 80):m.end() + 80])
    for m in END_RUA.finditer(t):
        janela = t[max(0, m.start() - 120):m.end() + 40]
        if END_PESSOA.search(janela):
            out.append(t[max(0, m.start() - 80):m.end() + 40])
    return out


def limpar(v, cont):
    if isinstance(v, str):
        return limpar_texto(v, cont)
    if isinstance(v, list):
        return [limpar(x, cont) for x in v]
    if isinstance(v, dict):
        return {k: limpar(x, cont) for k, x in v.items()}
    return v


def enderecos(v, caminho, saida):
    if isinstance(v, str):
        for tr in candidatos_endereco(v):
            saida.append({"campo": caminho, "trecho": tr})
    elif isinstance(v, list):
        for i, x in enumerate(v):
            enderecos(x, f"{caminho}[{i}]", saida)
    elif isinstance(v, dict):
        for k, x in v.items():
            enderecos(x, f"{caminho}.{k}" if caminho else k, saida)


def _pode_ter(texto: str) -> bool:
    return bool(EMAIL.search(texto) or CPF.search(texto) or FONE.search(texto) or FONE_CTX.search(texto)
                or RG.search(texto) or NASC.search(texto))


def main(argv=None):
    ap = argparse.ArgumentParser(); ap.add_argument("dados"); ap.add_argument("--conferir", action="store_true")
    ap.add_argument("--enderecos", help="com --conferir: grava aqui a lista completa de candidatos a endereço")
    a = ap.parse_args(argv)
    total, por_arquivo = collections.Counter(), {}
    lista_end = []
    for p in sorted(Path(a.dados).rglob("*.json")):
        texto = p.read_text(encoding="utf-8")
        rel = str(p.relative_to(a.dados))
        if a.conferir and (END_PALAVRA.search(texto) or END_RUA.search(texto)):
            achados = []
            enderecos(json.loads(texto), "", achados)
            lista_end += [{"arquivo": rel, **x} for x in achados]
        if not _pode_ter(texto):
            continue
        cont = collections.Counter()
        novo = limpar(json.loads(texto), cont)
        if sum(cont.values()):
            por_arquivo[rel] = {k: v for k, v in cont.items() if v}; total.update(cont)
            if not a.conferir:
                compacto = not texto.lstrip().startswith("{\n") and "\n " not in texto[:200]
                p.write_text(json.dumps(novo, ensure_ascii=False, separators=(",", ":")) if compacto
                             else json.dumps(novo, ensure_ascii=False, indent=1), encoding="utf-8")
    total = collections.Counter({k: v for k, v in total.items() if v})
    resumo = {"total": dict(total), "arquivos": len(por_arquivo), "por_arquivo": por_arquivo}
    if a.conferir:
        resumo["enderecos_para_revisar"] = {"n": len(lista_end), "exemplos": lista_end[:10],
                                            "nota": "candidatos, não mascarados; revisão humana"}
        if a.enderecos:
            Path(a.enderecos).write_text(json.dumps(lista_end, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(resumo, ensure_ascii=False)[:3000])
    if a.conferir and sum(total.values()):
        sys.exit(1)


if __name__ == "__main__":
    main()
