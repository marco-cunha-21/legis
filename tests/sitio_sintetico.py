"""Uma câmara inventada, com duas sessões transcritas, para os testes do site.

Nenhum nome, vídeo ou fala aqui é de pessoa ou casa real: os testes do site
precisam de sessões com anúncio do rito, fala propagada e fala sem dono, e
montá-las com o cadastro de uma câmara real poria palavra inventada na boca de
um vereador de verdade. O rito é o de Itaperuna (vocativo puro e "com a
palavra"), copiado do YAML dela.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import yaml

SLUG = "sintetica"
RAIZ = Path(__file__).resolve().parents[1]

VEREADORES = [
    {"id": "difed-modelo-alves", "nome_parlamentar": "Difed Modelo Alves", "nome_civil": "Difed Modelo Alves",
     "cargos": [{"cargo": "Presidente da Mesa Diretora", "inicio": "2025-01-01"}]},
    {"id": "ana-exemplar-souza", "nome_parlamentar": "Ana Exemplar Souza", "nome_civil": "Ana Exemplar Souza"},
    {"id": "manapa-ficticio-lima", "nome_parlamentar": "Lotoce Fictício Lima", "nome_civil": "Lotoce Fictício Lima"},
    {"id": "quevina-inventada-reis", "nome_parlamentar": "Quevina Teste", "nome_civil": "Quevina Inventada Reis"},
]

# (início em s, fim em s, texto). O presidente abre, anuncia pelo vocativo, a fala propagada segue o anúncio e
# termina no fecho; um trecho sem anúncio fica sem dono.
FALAS_1 = [
    (5.0, 12.0, "Bom dia a todos. Está aberta a sessão ordinária desta casa."),
    (14.0, 17.0, "Vereadora Ana Exemplar Souza."),
    (18.0, 30.0, "Obrigada, senhor presidente. Venho falar da iluminação da praça central e do Hospital Regional."),
    (31.0, 44.0, "A reforma da ponte está parada há três meses e os moradores pedem resposta. Era o que eu tinha a dizer."),
    (46.0, 50.0, "Com a palavra o vereador Lotoce Fictício Lima."),
    (51.0, 63.0, "Senhor presidente, peço que a comissão de obras acompanhe a reforma do Hospital Regional."),
    (64.0, 70.0, "Devolvo a palavra."),
    (72.0, 84.0, "Fala sem anúncio nenhum sobre a pauta da semana que vem e o horário da próxima reunião."),
]
FALAS_2 = [
    (300.0, 306.0, "Retomamos a sessão depois do intervalo."),
    (308.0, 311.0, "Vereadora Quevina Teste."),
    (312.0, 326.0, "Obrigada, presidente. A escola municipal e o Hospital Regional precisam de reforma no telhado."),
    (327.0, 332.0, "Na cena de teste, era o que tinha a dizer hoje."),
]


def _segmento(t0: float, t1: float, texto: str) -> dict:
    palavras = texto.split()
    passo = (t1 - t0) / max(len(palavras), 1)
    return {"inicio": t0, "fim": t1, "texto": texto, "avg_logprob": -0.1, "no_speech_prob": 0.01, "suspeito": False,
            "palavras": [{"palavra": w, "inicio": round(t0 + i * passo, 2), "fim": round(t0 + (i + 1) * passo, 2),
                          "prob": 0.99} for i, w in enumerate(palavras)]}


def _sessao(raiz: Path, vid: str, titulo: str, duracao: int, falas, trecho: tuple[float, float]) -> None:
    base = raiz / SLUG
    (base / "sessoes").mkdir(parents=True, exist_ok=True)
    (base / "transcricoes").mkdir(parents=True, exist_ok=True)
    original = hashlib.sha256(vid.encode()).hexdigest()
    (base / "sessoes" / f"{vid}.json").write_text(json.dumps({
        "video_id": vid, "cidade": SLUG, "url": f"https://www.youtube.com/watch?v={vid}", "status": "baixado",
        "titulo": titulo, "duracao_s": str(duracao), "publicado_em": "20610529",
        "original": {"arquivo": f"originais/{vid}.webm", "ext": "webm", "sha256": original}}, ensure_ascii=False),
        encoding="utf-8")
    ini, dur = trecho
    (base / "transcricoes" / f"{vid}_large-v3_{int(ini)}-{int(ini + dur)}_semprompt.json").write_text(json.dumps({
        "video_id": vid, "cidade": SLUG, "trecho": {"inicio_s": ini, "duracao_s": dur}, "duracao_audio_s": dur,
        "execucao": {"modelo": "large-v3"},
        "segmentos": [_segmento(*f) for f in falas]}, ensure_ascii=False), encoding="utf-8")


def montar(destino: Path) -> tuple[Path, Path]:
    """Grava a câmara inventada em `destino`. Devolve (pasta de cidades, pasta de dados)."""
    cidades, dados = destino / "cidades", destino / "dados"
    cidades.mkdir(parents=True, exist_ok=True)
    modelo = yaml.safe_load((RAIZ / "tests" / "cadastros" / "porto-exemplo.yaml").read_text(encoding="utf-8"))
    cfg = {"cidade": "Cidade Sintética", "uf": modelo["uf"], "canal_youtube": "https://www.youtube.com/@exemplo",
           "fuso": modelo["fuso"], "legislatura": modelo["legislatura"],
           "ritual": modelo["ritual"], "vereadores": VEREADORES, "entidades": [], "vocabulario_extra": []}
    (cidades / f"{SLUG}.yaml").write_text(yaml.safe_dump(cfg, allow_unicode=True, sort_keys=False), encoding="utf-8")
    _sessao(dados, "SINTETICA01", "Reunião de teste em 28/05/2026", 900, FALAS_1, (0.0, 90.0))
    _sessao(dados, "SINTETICA02", "Reunião de teste em 04/06/2026", 2000, FALAS_2, (300.0, 40.0))
    return cidades, dados
