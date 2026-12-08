#!/usr/bin/env python3
"""Coleta as PECs do Senado Federal nos Dados Abertos do Senado, com cache em disco e retomada.

Uso: coletar_senado.py <pasta> listas            # /dadosabertos/processo?sigla=PEC&ano=AAAA, 1988 a 2026
     coletar_senado.py <pasta> detalhes [ids...] # /dadosabertos/processo/{id} (identificação, outrosNumeros,
                                                 #  autuações com informes legislativos, deliberação, norma gerada)
     coletar_senado.py <pasta> votacoes [ids...] # /dadosabertos/votacao?idProcesso={id} (votações nominais)

Regras de coleta: uma requisição por vez, no mínimo 1,05 s entre elas; só o caminho /dadosabertos/ (o robots.txt de
legis.senado.leg.br responde 403 a qualquer cliente; ver legis/senado.py: RFC 9309 2.3.1.3, exceção estreita a
/dadosabertos/); um 403 numa requisição de dados para a coleta (não se contorna); 429/5xx/sem resposta: espera e
tenta de novo (5 s, 30 s, 120 s). Arquivo que já está no cache não é baixado de novo (retomada), salvo o que ainda pode
mudar, quando a cópia tem mais de VALIDADE_H horas (padrão 20; variável PEC_SENADO_VALIDADE_H): a lista dos dois últimos
anos (PEC nova), o processo que o próprio Senado marca "tramitando": "Sim" e as votações desse processo. Sem isso, a
situação de uma PEC que o Senado rejeita depois da primeira coleta fica velha para sempre (o estado final
vem da situação do Senado). Cada requisição vai para fetch_log.jsonl com status e tamanho.
"""
import argparse
import json, os, sys, time, urllib.error, urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from legis import rede  # noqa: E402

BASE = "https://legis.senado.leg.br/dadosabertos"
H = {"Accept": "application/json", "User-Agent": rede.agente()}
PAUSA = 1.05
VALIDADE_H = float(os.environ.get("PEC_SENADO_VALIDADE_H", "20"))
_ultimo = [0.0]


def vencido(arq, agora=None):
    """A cópia em cache tem mais de VALIDADE_H horas."""
    return ((agora or time.time()) - arq.stat().st_mtime) > VALIDADE_H * 3600


def pode_mudar(arq):
    """O processo em cache ainda tramita no Senado (a situação dele pode mudar)."""
    try:
        return json.loads(arq.read_text(encoding="utf-8")).get("tramitando") == "Sim"
    except (OSError, ValueError):
        return True


class Proibido(Exception):
    pass


def baixar(url, log):
    for espera in (5, 30, 120, None):
        dt = time.time() - _ultimo[0]
        if dt < PAUSA:
            time.sleep(PAUSA - dt)
        _ultimo[0] = time.time()
        st, corpo, err = None, b"", None
        rede.conferir(url)
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=H), timeout=90) as r:
                st, corpo = r.status, r.read()
        except urllib.error.HTTPError as e:
            st, err = e.code, str(e)
        except Exception as e:  # noqa: BLE001
            err = f"{type(e).__name__}: {e}"
        with open(log, "a", encoding="utf-8") as f:
            f.write(json.dumps({"t": time.time(), "url": url, "status": st, "err": err, "n": len(corpo)}) + "\n")
        if st == 200:
            return json.loads(corpo)
        if st == 404:
            return {"_status": 404}
        if st in (401, 403, 429):
            rede.parar(url, st)
            raise Proibido(f"{st} em {url}: coleta parada, sem contornar")
        if espera is None:
            raise RuntimeError(f"{url}: {st} {err}")
        time.sleep(espera)


def guarda(arq, obj):
    arq.parent.mkdir(parents=True, exist_ok=True)
    tmp = arq.with_suffix(".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")
    tmp.replace(arq)


def main(pasta, fase, *ids):
    P = Path(pasta); log = P / "fetch_log.jsonl"
    if fase == "listas":
        hoje = time.localtime().tm_year
        for ano in range(1988, hoje + 1):
            arq = P / "cache" / "lista" / f"{ano}.json"
            if not arq.exists() or (ano >= hoje - 1 and vencido(arq)):
                guarda(arq, baixar(f"{BASE}/processo?sigla=PEC&ano={ano}", log))
        return
    if not ids:
        ids = [l.strip() for l in sys.stdin if l.strip()]
    sub, url = {"detalhes": ("processo", BASE + "/processo/{}"), "votacoes": ("votacao", BASE + "/votacao?idProcesso={}")}[fase]
    feitos = 0
    for i in ids:
        arq = P / "cache" / sub / f"{i}.json"
        proc = P / "cache" / "processo" / f"{i}.json"
        if arq.exists() and not (proc.exists() and pode_mudar(proc) and vencido(arq)):
            continue
        guarda(arq, baixar(url.format(i), log))
        feitos += 1
        if feitos % 100 == 0:
            print(fase, feitos, "baixados", flush=True)
    print(fase, "fim:", feitos, "baixados nesta execução", flush=True)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("pasta", help="pasta da coleta (cache e saída)")
    ap.add_argument("fase", choices=["listas", "detalhes"])
    ap.add_argument("ids", nargs="*", help="em detalhes, só estes processos")
    a = ap.parse_args()
    main(a.pasta, a.fase, *a.ids)
