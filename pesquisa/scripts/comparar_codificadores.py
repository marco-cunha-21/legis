#!/usr/bin/env python3
"""Compara os codificadores de voz GE2E (Resemblyzer) e WeSpeaker, pela emenda 2 do protocolo.

Roda uma vez: não repete se `dados/itaperuna/resultados/comparacao-
codificadores.json` existe. Nenhum parâmetro é escolhido aqui: o limiar de
cada codificador sai da R1 pela regra pré-registrada, e a R2 só é medida.

Códigos: 0 mediu os dois; 3 algum codificador não pôde ser medido (o JSON diz
qual e por quê, não-medido nunca vira zero). Nada é publicado.
"""
from __future__ import annotations

import copy
import os
import datetime as dt
import json
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(RAIZ))

SESSAO, CIDADE, DATA = "TM1KSh7XQ9Y", "itaperuna", "2026-05-28"
BASE = RAIZ / "dados" / CIDADE
AUDIO = BASE / "originais" / f"{SESSAO}.webm"
R1 = (BASE / "referencia" / f"{SESSAO}_0.txt",
      BASE / "transcricoes" / f"{SESSAO}_large-v3_0-532_hotwords.json")
R2 = (BASE / "referencia" / f"{SESSAO}_627.txt",
      BASE / "transcricoes" / f"{SESSAO}_large-v3_627-1466_hotwords.json")
DESTINO = BASE / "resultados" / "comparacao-codificadores.json"

# O contrafactual da auditoria: o anúncio que o reconhecimento escreveu com um
# apelido que o cadastro não conhecia, resolvido à mão. Mede se a fusão de vozes
# vira tipo 1 quando a nomeação deixa de falhar.
CONTRAFACTUAL_S = 1802.4
class _DadosJson:
    """Lido de dados/ só no primeiro uso (importar o módulo não toca o disco)."""
    def __init__(self, rel, conv=None):
        self._rel, self._conv, self._v = rel, conv, None

    def _carregar(self):
        if self._v is None:
            import json as _j
            from pathlib import Path as _P
            v = _j.loads((_P(__file__).resolve().parents[2] / self._rel).read_text(encoding="utf-8"))
            self._v = self._conv(v) if self._conv else v
        return self._v

    def __getattr__(self, k):
        return getattr(self._carregar(), k)

    def __iter__(self):
        return iter(self._carregar())

    def __contains__(self, k):
        return k in self._carregar()

    def __getitem__(self, k):
        return self._carregar()[k]

    def __len__(self):
        return len(self._carregar())


_PESQUISA = _DadosJson("dados/cidades/itaperuna-pesquisa.json")


def _segs(caminho):
    d = json.loads(Path(caminho).read_text(encoding="utf-8"))
    s = d.get("segmentos") if isinstance(d, dict) else d
    return sorted(s, key=lambda x: float(x["inicio"]))


def _falantes(segs, janelas):
    out = []
    for s in segs:
        meio = (float(s["inicio"]) + float(s["fim"])) / 2
        out.append(next((j.esperado for j in janelas
                         if j.inicio_s <= meio < j.fim_s), None))
    return out


def medir_codificador(nome, cad, wav, dev, teste):
    from legis.avaliacao_atribuicao import pontuar, pontuar_por_segmento
    from legis.diarizacao import atribuir_por_voz, nomear_clusters
    from legis.diarizacao_aberta import (agrupar, calibrar_limiar_eer,
                                       criar_codificador, pureza, turnos,
                                       vetores_por_segmento)
    from legis.procedencia import Atribuicao

    cod = criar_codificador(nome)

    # --- R1: calibrar (regra pré-registrada) e checagem de desenvolvimento --
    s1, j1 = dev
    v1 = vetores_por_segmento(wav, s1, cod)
    cal = calibrar_limiar_eer(v1, _falantes(s1, j1))
    lim = cal.limiar
    r1 = agrupar(v1, lim)
    a1 = atribuir_por_voz(cad, turnos(s1, r1), s1, DATA, criterio="ultima_fala")

    # --- R2 -----------------------------------------------------------------
    s2, j2 = teste
    v2 = vetores_por_segmento(wav, s2, cod)
    r2 = agrupar(v2, lim)
    vz = turnos(s2, r2)
    f2 = _falantes(s2, j2)
    a2 = atribuir_por_voz(cad, vz, s2, DATA, criterio="ultima_fala")

    # contrafactual, SEM a trava: o codificador sozinho evita a fusão?
    cf = copy.deepcopy(s2)
    alvo = [x for x in cf if abs(float(x["inicio"]) - CONTRAFACTUAL_S) < 0.2]
    if len(alvo) != 1:
        raise RuntimeError(f"segmento do contrafactual não encontrado ({len(alvo)})")
    # O texto do contrafactual é um anúncio escrito para o teste, não saída de script: não fica em dados/ (que só tem
    # saída não editada). Quem reproduz passa o texto por LEGIS_CONTRAFACTUAL_TEXTO, no formato "Com a palavra o
    # vereador <nome do cadastro>".
    texto_cf = os.environ.get("LEGIS_CONTRAFACTUAL_TEXTO")
    if not texto_cf:
        raise SystemExit("defina LEGIS_CONTRAFACTUAL_TEXTO (o anúncio do contrafactual; não é publicado)")
    alvo[0]["texto"] = texto_cf
    vz_cf = turnos(cf, r2)

    def sem_trava(segs, vozes):
        from legis.diarizacao import _voz_em
        nom, _ = nomear_clusters(cad, vozes, segs, DATA, criterio="ultima_fala",
                                 minimo_presidencia=10 ** 9)
        out = []
        for s in segs:
            v = _voz_em(vozes, float(s["inicio"]))
            n = nom.get(v.cluster) if v else None
            ok = n is not None and not n.conflito
            out.append(Atribuicao(float(s["inicio"]), float(s["fim"]), s["texto"],
                                  "voz" if ok else "desconhecido",
                                  falante=n.vereador_id if ok else None))
        return out

    a_cf_sem = sem_trava(cf, vz_cf)
    a_cf_com = atribuir_por_voz(cad, vz_cf, cf, DATA, criterio="ultima_fala")

    def placar(a, j):
        r = pontuar(a, j)
        return {"janela": {"certas": r.certas, "tipo_1": r.tipo_1,
                           "desconhecido": r.desconhecido},
                "segmento": pontuar_por_segmento(a, j)}

    return {
        "mediu": True,
        "limiar_da_R1": round(lim, 6),
        "taxa_erro_igual_R1": round(cal.taxa_erro_igual, 4),
        "faixa_sem_erro_R1": cal.faixa_sem_erro,
        "R1_desenvolvimento": {"pureza": pureza(s1, r1, _falantes(s1, j1)),
                               "placar": placar(a1, j1)},
        "R2": {
            "P_pureza": pureza(s2, r2, f2),
            "S_e_G_placar_com_trava": placar(a2, j2),
            "C_contrafactual_sem_trava": placar(a_cf_sem, j2),
            "contrafactual_com_trava": placar(a_cf_com, j2),
        },
    }


def main() -> int:
    import argparse
    argparse.ArgumentParser(description=__doc__.split("\n")[0]).parse_args()
    agora = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    if DESTINO.exists():
        print(json.dumps({"quando": agora, "rodou": False,
                          "motivo": "já comparado — apague o arquivo para repetir"},
                         ensure_ascii=False))
        return 0

    from legis.avaliacao_atribuicao import janelas_da_referencia
    from legis.cadastro import Cadastro
    from legis.diarizacao_aberta import CODIFICADORES, ErroDiarizacao, carregar_audio

    cad = Cadastro.carregar(RAIZ / "dados" / "cidades" / f"{CIDADE}.yaml")
    try:
        wav = carregar_audio(AUDIO)
    except ErroDiarizacao as e:
        print(json.dumps({"quando": agora, "rodou": False, "motivo": str(e)},
                         ensure_ascii=False))
        return 3
    dev = (_segs(R1[1]), janelas_da_referencia(cad, R1[0], DATA))
    teste = (_segs(R2[1]), janelas_da_referencia(cad, R2[0], DATA))

    res = {}
    for nome in CODIFICADORES:
        try:
            res[nome] = medir_codificador(nome, cad, wav, dev, teste)
        except ErroDiarizacao as e:
            res[nome] = {"mediu": False, "motivo": str(e)[:300]}

    todos = all(r.get("mediu") for r in res.values())
    veredito = None
    if todos:
        p_ge2e = res["resemblyzer"]["R2"]["P_pureza"]["palavras_fora_da_maioria"]
        p_wes = res["wespeaker"]["R2"]["P_pureza"]["palavras_fora_da_maioria"]
        s = res["wespeaker"]["R2"]["S_e_G_placar_com_trava"]
        seguro = s["janela"]["tipo_1"] == 0 and s["segmento"]["tipo_1"] == 0
        c = res["wespeaker"]["R2"]["C_contrafactual_sem_trava"]
        veredito = {
            "P_primario_wespeaker_mais_puro": p_wes < p_ge2e,
            "S_seguranca_tipo1_zero": seguro,
            "C_codificador_sozinho_evita_fusao":
                c["janela"]["tipo_1"] == 0 and c["segmento"]["tipo_1"] == 0,
            "decisao": ("wespeaker vira o padrão (não publicado)"
                        if p_wes < p_ge2e and seguro else
                        "wespeaker NÃO entra"),
        }

    saida = {"quando": agora, "protocolo": "pesquisa/protocolos/diarizacao-aberta.md, emenda 2",
             "publicou": False, "codificadores": res, "veredito": veredito}
    if todos:
        DESTINO.parent.mkdir(parents=True, exist_ok=True)
        tmp = DESTINO.with_suffix(".json.parcial")
        tmp.write_text(json.dumps(saida, ensure_ascii=False, indent=1,
                                  default=str), encoding="utf-8")
        tmp.replace(DESTINO)
    resumo = {"quando": agora, "rodou": True, "mediu_todos": todos,
              "veredito": veredito,
              "nao_medidos": {k: v["motivo"] for k, v in res.items()
                              if not v.get("mediu")}}
    print(json.dumps(resumo, ensure_ascii=False, default=str))
    return 0 if todos else 3


if __name__ == "__main__":
    raise SystemExit(main())
