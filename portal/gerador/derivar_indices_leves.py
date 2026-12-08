"""Separa cada dados/indices/<casa>.json em dois arquivos para o portal:

- <casa>.json (leve): totais, rótulos, regras e os links de prova de cada bloco e de cada categoria. É o que a ficha e a
  tabela da casa baixam.
- <casa>-listas.json (pesado): as listas por pessoa (sessões de cada categoria, link de cada proposição, ids,
  designações, planilhas), baixado só quando o leitor pede "ver todas as sessões" ou "ver as proposições".

Um arquivo pesado por casa, nunca por pessoa (a hospedagem aceita no máximo 511 arquivos). Casa sem lista, ou com
listas pequenas (menos de 300 KB), não ganha arquivo pesado. Idempotente: arquivo já separado (tem o campo "listas") fica como está.
Grava em arquivo novo e troca o nome (os.replace): a prévia usa hardlinks e nunca pode ser editada no lugar.

Uso: python3 portal/gerador/derivar_indices_leves.py <pasta dados/indices> [--conferir] [--perfil-camara <perfil/camara.json>]

Também grava:
- <pasta>/../indices-lista.json: o manifesto das casas que têm arquivo de índices (dados/indices/<casa>.json) e das que
  têm perfil (dados/perfil/<casa>.json), tirado dos arquivos que existem na pasta no momento. O portal lê o manifesto
  em vez de mandar um pedido HEAD por casa (eram 29 por página, com 404 para 20 estados). Fica fora de dados/indices/
  porque status.py lê todo .json dessa pasta como arquivo de casa.
- com --perfil-camara: na Câmara, quem não esteve em exercício em nenhum dia da janela do arquivo ganha
  "exercicio_na_janela": [] (o mesmo campo do Senado), e o portal diz "não exerceu no período" em vez de "ainda não
  coletado". O exercício vem da carreira
  em perfil/camara.json (entradas e saídas de /deputados/{id}/historico): sem exercício quando o último evento antes do
  começo da janela é uma saída e não há entrada até o fim dela. Sem carreira, ou com qualquer dúvida, nada é marcado.
"""
import json
import os
import sys
from pathlib import Path

PESADOS = {"sessoes_por_categoria", "url_por_id", "ids", "designacoes", "planilhas", "datas"}
MINIMO = 300_000   # listas menores que isto ficam no arquivo leve: cada arquivo a mais conta no limite de 511


def separar(arq: dict):
    """Devolve (leve, listas). listas = {id da pessoa: {bloco: {campo: valor}}}; vazio se não havia lista."""
    listas = {}
    for pid, p in (arq.get("pessoas") or {}).items():
        if not isinstance(p, dict):
            continue
        for bloco, x in p.items():
            if not isinstance(x, dict):
                continue
            # um nível abaixo também (ex.: relatoria.ad_hoc.ids, autoria.justificativas_de_ausencia.url_por_id)
            for alvo, caminho in [(x, (bloco,))] + [(v, (bloco, k)) for k, v in x.items() if isinstance(v, dict)]:
                for campo in [c for c in list(alvo) if c in PESADOS]:
                    d = listas.setdefault(pid, {})
                    for c in caminho:
                        d = d.setdefault(c, {})
                    d[campo] = alvo.pop(campo)
    return arq, listas


def gravar(caminho: Path, obj) -> None:
    tmp = caminho.with_name("." + caminho.name + ".novo")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    os.replace(tmp, caminho)


def sem_exercicio_na_janela(carreira: dict, desde: str, ate: str) -> bool:
    """True só quando é certo que a pessoa não esteve em exercício em nenhum dia de [desde, ate]."""
    ev = sorted([(str(d)[:10], "e") for d, *_ in (carreira.get("entradas") or []) if d] +
                [(str(d)[:10], "s") for d, *_ in (carreira.get("saidas") or []) if d])
    if not ev or not desde or not ate:
        return False
    antes = [t for d, t in ev if d < desde]
    if not antes or antes[-1] != "s":
        return False
    return not any(t == "e" for d, t in ev if desde <= d <= ate)


def marcar_sem_exercicio(arq: dict, perfil: dict) -> list[str]:
    j = arq.get("janela") or {}
    pf = (perfil or {}).get("pessoas") or {}
    marcados = []
    for pid, p in (arq.get("pessoas") or {}).items():
        if not isinstance(p, dict) or "exercicio_na_janela" in p:
            continue
        if any(k in p for k in ("presenca", "votos", "autoria", "relatoria")):
            continue                  # tem número na janela: esteve em exercício
        c = (pf.get(pid) or {}).get("carreira")
        if c and sem_exercicio_na_janela(c, j.get("desde"), j.get("ate")):
            p["exercicio_na_janela"] = []
            marcados.append(pid)
    return marcados


def manifesto(pasta: Path) -> dict:
    from datetime import datetime, timezone
    ind = sorted(f.stem for f in pasta.glob("*.json") if not f.name.endswith("-listas.json"))
    pf = pasta.parent / "perfil"
    per = sorted(f.stem for f in pf.glob("*.json")) if pf.is_dir() else []
    return {"gerado_em": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "regra": "casas com arquivo em dados/indices/<casa>.json e em dados/perfil/<casa>.json, tiradas dos arquivos "
                     "que existiam quando este manifesto foi gravado (portal/gerador/derivar_indices_leves.py)",
            "indices": ind, "perfil": per}


def principal(pasta: Path, conferir: bool, perfil_camara: Path | None = None) -> int:
    if perfil_camara and (pasta / "camara.json").exists():
        arq = json.loads((pasta / "camara.json").read_text(encoding="utf-8"))
        m = marcar_sem_exercicio(arq, json.loads(perfil_camara.read_text(encoding="utf-8")))
        print(f"camara.json: {len(m)} pessoas sem exercício na janela marcadas{': ' + ', '.join(m[:10]) if m else ''}")
        if m and not conferir:
            gravar(pasta / "camara.json", arq)
    for f in sorted(pasta.glob("*.json")):
        if f.name.endswith("-listas.json"):
            continue
        arq = json.loads(f.read_text(encoding="utf-8"))
        if "listas" in arq:
            print(f"{f.name}: já separado")
            continue
        antes = f.stat().st_size
        leve, listas = separar(arq)
        tam = len(json.dumps(listas, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
        if tam < MINIMO:
            print(f"{f.name}: listas pequenas ({tam / 1e6:.2f} MB), fica como está ({antes / 1e6:.2f} MB)")
            continue
        nome = f.stem + "-listas.json"
        leve["listas"] = f"dados/indices/{nome}"
        if conferir:
            print(f"{f.name}: separaria {len(listas)} pessoas em {nome}")
            continue
        gravar(pasta / nome, {"casa": arq.get("casa"), "gerado_em": arq.get("gerado_em"), "pessoas": listas})
        gravar(f, leve)
        print(f"{f.name}: {antes / 1e6:.2f} MB -> {f.stat().st_size / 1e6:.2f} MB; {nome} {(pasta / nome).stat().st_size / 1e6:.2f} MB")
    man = manifesto(pasta)
    if not conferir:
        gravar(pasta.parent / "indices-lista.json", man)
    print(f"indices-lista.json: {len(man['indices'])} casas com índice, {len(man['perfil'])} com perfil")
    return 0


def _cli(argv: list[str]) -> int:
    """Só o primeiro argumento que não é opção é a pasta; --help, opção desconhecida e pasta que não existe saem sem gravar
    nada (o manifesto é gravado ao lado da pasta, e `--help` lido como pasta o gravava no diretório atual)."""
    if "-h" in argv or "--help" in argv or not argv:
        print(__doc__)
        return 0 if argv else 2
    conhecidas = {"--conferir", "--perfil-camara"}
    perfil, pasta, i = None, None, 0
    while i < len(argv):
        a = argv[i]
        if a == "--perfil-camara":
            if i + 1 >= len(argv):
                print("--perfil-camara pede o caminho de perfil/camara.json", file=sys.stderr)
                return 2
            perfil, i = Path(argv[i + 1]), i + 2
            continue
        if a.startswith("-") and a not in conhecidas:
            print(f"opção desconhecida: {a}", file=sys.stderr)
            return 2
        if not a.startswith("-"):
            if pasta is not None:
                print(f"só uma pasta de índices por vez (recebi também {a})", file=sys.stderr)
                return 2
            pasta = Path(a)
        i += 1
    if pasta is None or not pasta.is_dir():
        print(f"pasta de índices não encontrada: {pasta}", file=sys.stderr)
        return 2
    if perfil is not None and not perfil.is_file():
        print(f"perfil da Câmara não encontrado: {perfil}", file=sys.stderr)
        return 2
    return principal(pasta, "--conferir" in argv, perfil)


if __name__ == "__main__":
    sys.exit(_cli(sys.argv[1:]))
