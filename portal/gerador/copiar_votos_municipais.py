"""Copia os votos municipais para o portal e grava um resumo calculado deles.
Única alteração nos arquivos por UF: parlamentares_fora_da_lista perde quem está na lista de vereadores do portal
(a coleta marca "fora da lista" pela lista dela; em 12/11/2026, 47 das 603 entradas tinham ficha, com presença só no
acervo). "Fora da lista" = votou numa votação publicada e não está na lista de vereadores do Legis
para aquela câmara (presença nas sessões recentes ou, sem ela, presença no acervo da janela): aparece pelo nome, sem ficha.
Uso: copiar_votos_municipais.py <pasta da coleta de votos> <pasta dados do portal>"""
import argparse, json, glob, os, shutil, collections

# tipo_votacao do SAPL (legis/conferencia_sapl.py): 2 nominal, 1 simbólica, 3 secreta, 4 leitura
TIPO_NOMINAL, TIPO_SECRETA = 2, 3
VOTOS_DADOS = {"Sim", "Não", "Abstenção", "Abster"}
_ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
_ap.add_argument("origem", help="pasta da coleta de votos municipais (votos-municipais-<UF>.json e o índice)")
_ap.add_argument("destino", help="pasta dados do portal (com vereadores.json)")
# O índice vem da coleta, que conta como "fora da lista" quem a coleta não achou na lista DELA. Depois da junção com
# a lista do portal, o número que vale é o da junção (em 12/11/2026, 603 no índice contra 556 aqui).
import os


def main():
    global com_lista, ind, pub, t
    _a = _ap.parse_args()
    src, dst = _a.origem, _a.destino
    os.makedirs(f"{dst}/votos", exist_ok=True)
    shutil.copyfile(f"{src}/votos-municipais-indice.json", f"{dst}/votos-municipais-indice.json")
    ver = json.load(open(f"{dst}/vereadores.json"))["vereadores"]
    vk = {(str(v["c"]), int(v["id"])) for v in ver}
    com_lista = {str(v["c"]) for v in ver}
    n_vot = n_unan = n_div = n_votos = n_regs = n_sim = 0
    n_outras = collections.Counter()   # votações fora da conta de nominais, por tipo
    n_conf = 0   # votações com totais publicados (a conferência do placar só vale para elas)
    juncao = collections.defaultdict(lambda: [0, 0, 0])  # na lista, fora da lista, sem correspondência
    for f in sorted(glob.glob(f"{src}/votos-municipais-??.json")):
        d = json.load(open(f))
        antes = len(d["parlamentares_fora_da_lista"])
        d["parlamentares_fora_da_lista"] = [x for x in d["parlamentares_fora_da_lista"] if (str(x["c"]), int(x["id"])) not in vk]
        # voto individual de votação secreta não é copiado, mesmo que um arquivo de coleta antigo o traga
        secretas_com_voto = [v for v in d["votacoes"] if v.get("tipo_votacao") == TIPO_SECRETA and v["votos"]]
        for v in secretas_com_voto:
            v["votos"] = []
        if len(d["parlamentares_fora_da_lista"]) == antes and not secretas_com_voto:
            shutil.copyfile(f, f"{dst}/votos/{os.path.basename(f)}")
        else:
            with open(f"{dst}/votos/{os.path.basename(f)}", "w", encoding="utf-8") as o:
                json.dump(d, o, ensure_ascii=False, separators=(",", ":"))
        fora = {(str(x["c"]), int(x["id"])) for x in d["parlamentares_fora_da_lista"]}
        vistos = set()
        for v in d["votacoes"]:
            if v.get("tipo_votacao") not in (TIPO_NOMINAL, None):
                n_outras[v.get("tipo_votacao")] += 1
                continue
            n_vot += 1
            vals = [x[1] for x in v["votos"]]
            if len({x for x in vals if x != "Não Votou"}) <= 1: n_unan += 1
            c = collections.Counter(vals); t = v["totais"]
            # mesma regra da página (_diverge) e de placar em coleta/votos_municipais/conferir.py: "Abster" (Barra Mansa) conta como abstenção; sem totais
            # publicados, nada a conferir
            if any(t.get(k) is not None for k in ("sim", "nao", "abstencoes")):
                n_conf += 1
                pub = {k: t.get(k) for k in ("sim", "nao", "abstencoes")}
                ind = {"sim": c.get("Sim", 0), "nao": c.get("Não", 0), "abstencoes": c.get("Abstenção", 0) + c.get("Abster", 0)}
                if any(pub[k] is not None and pub[k] != ind[k] for k in pub): n_div += 1
            for pid, val in v["votos"]:
                n_regs += 1; n_votos += val in VOTOS_DADOS; n_sim += val == "Sim"
                k = (str(v["c"]), int(pid))
                if k in vistos: continue
                vistos.add(k)
                juncao[k[0]][0 if k in vk else 1 if k in fora else 2] += 1
    verif = json.load(open(f"{src}/verificacao.json"))
    c2 = verif["check2"]
    # Recoleta que não aconteceu (o servidor não respondeu, bloqueou ou devolveu lista incompleta) não é diferença: conta à
    # parte e sai da amostra. Contada junto, dez falhas de download viravam "0 de 10 iguais", lido como divergência.
    c2_erro = [x for x in c2 if "erro" in x]
    c2_feita = [x for x in c2 if "erro" not in x]
    sem_lista = sorted(c for c in juncao if c not in com_lista)
    res = {
        "calculado_de": "arquivos votos-municipais-<UF>.json e vereadores.json",
        "votacoes": n_vot, "unanimes": n_unan, "votos": n_votos, "registros_de_voto": n_regs, "sim": n_sim,
        "placar_diverge": n_div,
        "votacoes_secretas_sem_voto": n_outras[TIPO_SECRETA], "votacoes_simbolicas_com_voto": n_outras[1],
        "votacoes_leitura_com_voto": n_outras[4],
        "regra": "votacoes conta só as nominais (tipo_votacao 2 ou sem tipo); votos conta Sim, Não, Abstenção e Abster; "
                 "registros_de_voto conta também Não Votou e Ausente; votação secreta sai sem voto individual",
        "unanimes_regra": "todos os votos registrados iguais, sem contar 'Não Votou'",
        # Conferência do placar recalculada destes arquivos (a verificacao.json anterior à regra do "Abster" dava 134 e a
        # página marcava 133). Só a recoleta por outra URL vem da verificacao.json.
        "verificacao": {"placar_conferido": n_conf, "placar_bate": n_conf - n_div, "placar_diverge": n_div,
                         "recoleta_amostra": len(c2_feita), "recoleta_igual": sum(1 for x in c2_feita if x.get("igual")),
                         "recoleta_diferente": sum(1 for x in c2_feita if not x.get("igual")), "recoleta_erro": len(c2_erro)},
        "juncao": {"camaras": len(juncao), "camaras_100": sum(1 for a in juncao.values() if a[1] + a[2] == 0),
                   "regra_fora_da_lista": "votou numa votação publicada e não está na lista de vereadores do Legis para a câmara "
                                          "(presença nas sessões recentes ou, sem ela, no acervo); aparece pelo nome, sem ficha. "
                                          "Câmara sem ninguém na lista (não publica presença) conta à parte",
                   "parlamentares_na_lista": sum(a[0] for a in juncao.values()),
                   # numa câmara sem nenhuma pessoa na lista de vereadores do Legis (não publica presença), quem votou
                   # não está "fora da lista atual": a câmara não tem lista. Contagem à parte.
                   "fora_da_lista": sum(a[1] for c, a in juncao.items() if c in com_lista),
                   "fora_da_lista_camara_sem_lista": sum(a[1] + a[2] for c, a in juncao.items() if c not in com_lista),
                   "camaras_sem_lista": sem_lista,
                   "sem_correspondencia": sum(a[2] for c, a in juncao.items() if c in com_lista)},
    }
    json.dump(res, open(f"{dst}/votos/resumo.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    ip = f"{dst}/votos-municipais-indice.json"
    if os.path.exists(ip):
        idx = json.load(open(ip, encoding="utf-8"))
        ct = idx["meta"]["contagens"]
        ct["parlamentares_fora_da_lista_na_coleta"] = ct.get("parlamentares_fora_da_lista")
        ct["parlamentares_fora_da_lista"] = res["juncao"]["fora_da_lista"]
        ct["parlamentares_em_camara_sem_lista"] = res["juncao"]["fora_da_lista_camara_sem_lista"]
        ct["camaras_com_nominal_sem_lista"] = len(sem_lista)
        json.dump(idx, open(ip, "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))
    print(json.dumps(res, ensure_ascii=False))


if __name__ == "__main__":
    main()
