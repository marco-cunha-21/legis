#!/usr/bin/env python3
"""Discursos dos deputados com a transcrição oficial da taquigrafia da Câmara (dados abertos).

Uso: camara.py <federal.json> <pasta saída> [--desde 2025-02-01] [--por-segundo 1.5]

Fonte: /api/v2/deputados/{id}/discursos. A Câmara publica para cada pronunciamento: início, fase do evento,
tipo (Pela ordem, Breves comunicações...), sumário, palavras-chave, a transcrição feita pelos taquígrafos
("Sem revisão do orador" quando é o caso) e o link do Diário. A autoria é da própria Câmara: o Legis não
transcreve nem atribui nada aqui; guarda, indexa e confere o nome do orador escrito no texto (abaixo).

Saída: <pasta>/cache/<id>.json (lista crua por deputado) e <pasta>/discursos-camara.jsonl (um por linha).

Orador do cabeçalho (achado de 12/11/2026). A lista que a API devolve para um deputado pode trazer texto de
outro: textos encaminhados por um deputado aparecem também na lista de outro com o mesmo sobrenome. A taquigrafia escreve o orador no começo de
todo texto ("O SR. FULANO (PARTIDO - UF. ...) -", "A SRA. PRESIDENTE (Fulana. PARTIDO - UF) -", "... ENCAMINHADO PELO
SR. DEPUTADO FULANO (SEM REGISTRO TAQUIGRÁFICO)"). conferir_orador() compara esse nome com o deputado da lista:
  confere        o nome do cabeçalho é o do deputado (sem acento, pontuação e caixa; "JÚNIOR" = "JR")
  conflito       o cabeçalho nomeia outro deputado do cadastro (nome idêntico ao de outro id) ou outra UF
  grafia         nome diferente, mas não é o de nenhum outro deputado e a UF não contradiz (ex.: nome civil)
  sem_cabecalho  texto vazio ou sem o padrão da taquigrafia: nada a conferir
Conflito não é reatribuído: o texto sai da ficha do deputado da lista e vai para a lista de conflitos, que diz o que a
Câmara atribui e o que o próprio texto diz. Atribuir ao nomeado seria o Legis decidindo a autoria (erro tipo 1 se o
nome coincidir com outro); quem decide é a Câmara, a quem cabe a correção.
"""
import argparse, collections, datetime as dt, json, re, sys, time, unicodedata
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from legis.rede import Bloqueio, abrir  # noqa: E402

API = "https://dadosabertos.camara.leg.br/api/v2/deputados/{id}/discursos?dataInicio={d0}&dataFim={d1}&itens=100&pagina={p}&ordem=ASC&ordenarPor=dataHoraInicio"

# "DISCURSO NA ÍNTEGRA ENCAMINHADO PELO SR. DEPUTADO <NOME> (SEM REGISTRO TAQUIGRÁFICO)."
_MAI = r"A-ZÀ-ÖØ-Þ0-9'’\-"
_ENC = re.compile(r"\s*(?:DISCURSOS?\s+NA\s+[ÍI]NTEGRA\s+)?ENCAMINHAD[OA]S?\s+PEL[OA]\s+(?:SR|SRA)\.?\s+DEPUTAD[OA]\s+"
                  rf"((?:[{_MAI}]+\.?\s+)*?[{_MAI}]+\.?)(?=\s*\(|\s*$|\s+[A-ZÀ-Þ][a-zß-ÿ])")
# "O SR. FULANO (Bloco/PX - ZZ. Pela ordem...) -", "A SRA. PRESIDENTE (Fulana. PY - ZZ) -", "O SR. MINISTRO FULANO -"
_SR = re.compile(r"\s*(O\s+SR\.|A\s+SRA\.)\s+([^()\n]+?)\s*(?:\(([^()]*)\)|(?=\s[-–\x96]\s))")
_PART_UF = re.compile(r"(?:^|[\s.(/])([A-Za-zÀ-ú.]+)\s*-\s*([A-Z]{2})\b")
_CARGOS = ("PRESIDENTE", "PRESIDENTA")
_CARGO_ANTES = re.compile(r"^(?:MINISTR[OA]|SECRETARI[OA]|DEPUTAD[OA])\s+")


def nome_chave(s: str) -> str:
    """Nome para comparar: sem acento, sem pontuação, maiúsculo, "JUNIOR" = "JR"."""
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().upper()
    p = re.sub(r"[^A-Z0-9 ]", " ", s).split()
    return " ".join("JR" if w in ("JUNIOR", "JR") else w for w in p)


def orador_do_cabecalho(texto: str):
    """O orador que a taquigrafia escreveu no começo do texto: {nome, partido, uf, cabecalho} literais, ou None."""
    t = (texto or "").strip()
    m = _ENC.match(t)
    if m:
        fim = t.find(")", m.end()) if t[m.end():m.end() + 3].lstrip().startswith("(") else m.end()
        return {"nome": m.group(1).strip(), "partido": None, "uf": None, "cabecalho": t[:(fim + 1 if fim >= m.end() else m.end())][:240]}
    m = _SR.match(t)
    if not m:
        return None
    nome, par = m.group(2).strip(), (m.group(3) or "")
    if nome_chave(nome) in _CARGOS:                      # "O SR. PRESIDENTE (<nome>. PX - ZZ)"
        pu = _PART_UF.search(par)                         # o nome vai até o partido: "<nome>. Bloco/PY - ZZ"
        nome = re.sub(r"[\s.]*(?:Bloco)?/?$", "", par[:pu.start()] if pu else par).strip()
        if not nome:
            return None
        par = par[pu.start():] if pu else ""
    pu = _PART_UF.search(par)
    fim = m.end()
    return {"nome": nome, "partido": pu.group(1).strip(". ") if pu else None, "uf": pu.group(2) if pu else None,
            "cabecalho": t[:fim + 1][:240].strip()}


def indice_nomes(deputados) -> dict:
    """nome_chave -> [{id, n, uf}] de todo deputado do cadastro (federal.json)."""
    out = collections.defaultdict(list)
    for d in deputados:
        out[nome_chave(d["n"])].append({"id": str(d["id"]), "n": d["n"], "uf": d.get("uf")})
    return dict(out)


def conferir_orador(texto: str, dep: dict, nomes: dict) -> dict:
    """Compara o orador do cabeçalho com o deputado da lista (dep = {id, n, uf}). Ver o docstring do módulo."""
    o = orador_do_cabecalho(texto)
    if not o or not nome_chave(o["nome"]):
        return {"situacao": "sem_cabecalho"}
    k, kd = _CARGO_ANTES.sub("", nome_chave(o["nome"])), nome_chave(dep["n"])
    outros = [x for x in nomes.get(k, []) if x["id"] != str(dep["id"])]
    uf_contra = bool(o["uf"] and dep.get("uf") and o["uf"] != dep["uf"])
    if k == kd and not uf_contra:
        sit = "confere"
    elif k != kd and (outros or uf_contra):
        sit = "conflito"
    elif uf_contra:                                       # mesmo nome, outra UF: homônimo de outro estado
        sit = "conflito"
    else:
        sit = "grafia"
    # cargo escrito antes do nome ("O SR. MINISTRO <NOME>"): a autoria confere, o papel é outro
    cg = _CARGO_ANTES.match(nome_chave(o["nome"]))
    cargo = cg.group(0).strip() if cg and not cg.group(0).startswith("DEPUTAD") else None
    return {"situacao": sit, "orador_texto": o["nome"], "partido_texto": o["partido"], "uf_texto": o["uf"],
            "cabecalho": o["cabecalho"], "nome_igual_a": [x["id"] for x in outros], "cargo": cargo}


def pegar(url, tent=4):
    """GET com até 4 tentativas para falha de rede ou 5xx; bloqueio (401, 403, 429, robots) não é repetido."""
    for t in range(tent):
        try:
            return json.loads(abrir(url))
        except Bloqueio:
            raise
        except Exception:  # noqa: BLE001
            if t == tent - 1:
                raise
            time.sleep(10 * (t + 1))


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("federal"); ap.add_argument("saida")
    ap.add_argument("--desde", default="2025-02-01"); ap.add_argument("--por-segundo", type=float, default=1.5)
    ap.add_argument("--max-dias-cache", type=float, default=6)
    a = ap.parse_args(argv)
    F = json.load(open(a.federal, encoding="utf-8"))
    hoje = dt.date.today().isoformat()
    deps = [d for d in F["deputados"] if max(int(x) for x in d["anos"]) >= int(a.desde[:4])]
    O = Path(a.saida); C = O / "cache"; C.mkdir(parents=True, exist_ok=True)
    pausa = 1 / a.por_segundo
    falhas = []
    for i, d in enumerate(deps, 1):
        arq = C / f"{d['id']}.json"
        if arq.exists() and time.time() - arq.stat().st_mtime < a.max_dias_cache * 86400:
            continue
        out, p = [], 1
        try:
            while True:
                j = pegar(API.format(id=d["id"], d0=a.desde, d1=hoje, p=p)); time.sleep(pausa)
                out += j.get("dados") or []
                if not any(l.get("rel") == "next" for l in j.get("links") or []):
                    break
                p += 1
            arq.write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
        except Exception as e:  # noqa: BLE001
            falhas.append({"id": d["id"], "erro": f"{type(e).__name__}: {e}"[:200]})
        if i % 50 == 0:
            print(i, "de", len(deps), flush=True)
    n = 0
    with open(O / "discursos-camara.jsonl", "w", encoding="utf-8") as f:
        for d in deps:
            arq = C / f"{d['id']}.json"
            if not arq.exists():
                continue
            for x in json.loads(arq.read_text(encoding="utf-8")):
                f.write(json.dumps({"dep": d["id"], "n": d["n"], "uf": d["uf"], **x}, ensure_ascii=False) + "\n"); n += 1
    (O / "coletados.json").write_text(json.dumps(sorted(str(d["id"]) for d in deps if (C / f"{d['id']}.json").exists())), encoding="utf-8")
    (O / "falhas.json").write_text(json.dumps(falhas, ensure_ascii=False, indent=1), encoding="utf-8")
    print(len(deps), "deputados;", n, "discursos;", len(falhas), "falhas")
    nomes = indice_nomes(F["deputados"])
    sit = collections.Counter()
    for d in deps:
        arq = C / f"{d['id']}.json"
        if arq.exists():
            sit.update(conferir_orador(x.get("transcricao"), d, nomes)["situacao"] for x in json.loads(arq.read_text(encoding="utf-8")))
    print("orador do cabeçalho:", dict(sit), "(conflito sai da ficha em discursos/portal.py)")


if __name__ == "__main__":
    main()
