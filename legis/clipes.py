"""Corta, para cada turno com nome, o clipe de áudio que mostra a evidência do nome.

Só há clipe onde o site afirma um nome. Onde a procedência é `propagado` ou
`desconhecido` o site não afirma nada, e o leitor que quiser ouvir tem o link
para o vídeo. Por isso o armazenamento cresce com o que o sistema afirma, não
com o tamanho do acervo: nas três sessões transcritas em 27/09/2026 eram 4
turnos com nome, cerca de 77 s de áudio e 0,3 MB, contra 12 MB do áudio inteiro
de uma sessão de Itaperuna.

O clipe começa no anúncio, não na fala. A evidência de que o nome está certo é
o anúncio da mesa, que vem antes; um clipe que começasse no turno faria o
leitor ouvir alguém sem meio de saber se é quem o site diz. O corte vai de
`ancora_s` (o segundo do anúncio) até o fim do turno, e quem ouve escuta "com a
palavra o vereador X" e depois X falando. Quando não há âncora antes da fala, o
clipe começa na fala e `comeca_no_anuncio` sai `False`.

O clipe não torna o erro de atribuição inofensivo: nome errado publicado
continua errado. Ele torna o erro auditável.
"""

from __future__ import annotations

import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Sequence

from legis.procedencia import Atribuicao

# Áudio de fala para auditoria: mono, 48 kbps AAC. O que importa é entender a fala,
# não a fidelidade do som, porque o uso é conferir "esta voz é de quem o site diz?". AAC e não Opus
# porque Opus em webm não toca em Safari anterior ao 17, e servir os dois
# formatos dobraria o armazenamento para ganhar qualidade que este uso não pede.
BITRATE = "48k"
EXTENSAO = ".m4a"
TIPO_MIME = "audio/mp4"

# Teto de duração do corte. Turno longo não vira arquivo longo: o clipe entrega
# o anúncio e a entrada do orador, que é o que a auditoria do nome precisa, e o
# resto continua no link do vídeo.
MAX_CLIPE_S = 180.0

# Folga depois do fim do turno. Sem ela o corte cai exatamente na fronteira do
# segmento do ASR, que não é fronteira de frase, e a última palavra sai
# cortada, o que parece defeito de transcrição quando é defeito de corte.
FOLGA_FIM_S = 0.7


class ErroClipe(Exception):
    """Ferramenta ausente ou corte que falhou.

    Nunca vira "não há clipe": ausência de ffmpeg é erro de ambiente, e
    tratá-la como resultado negativo esconderia a falha.
    """


@dataclass(frozen=True)
class Clipe:
    """Um corte pronto, com a janela que ele cobre."""

    caminho: Path
    inicio: float
    fim: float
    comeca_no_anuncio: bool

    @property
    def duracao(self) -> float:
        return self.fim - self.inicio


def ffmpeg_disponivel() -> bool:
    return shutil.which("ffmpeg") is not None


def janela_do_turno(bloco: Sequence[Atribuicao],
                    max_s: float = MAX_CLIPE_S) -> tuple[float, float, bool]:
    """Janela `[inicio, fim]` do clipe deste turno, e se ela pega o anúncio.

    Começa na âncora quando ela existe e vem antes da fala. Fora disso começa
    na fala, e o chamador fica sabendo, porque o terceiro valor diz que a
    evidência do nome não está dentro do clipe.
    """
    cab = bloco[0]
    fala_ini = float(cab.inicio)
    fim = float(bloco[-1].fim) + FOLGA_FIM_S

    anc = cab.ancora_s
    if anc is not None and float(anc) < fala_ini:
        ini, pega_anuncio = float(anc), True
    else:
        ini, pega_anuncio = fala_ini, False

    if fim - ini > max_s:
        fim = ini + max_s
    return ini, fim, pega_anuncio


def nome_do_arquivo(video_id: str, inicio: float, fim: float) -> str:
    """Determinístico, para que reconstruir o site não re-corte o que existe."""
    return (f"{video_id}-{int(round(inicio * 1000))}"
            f"-{int(round(fim * 1000))}{EXTENSAO}")


def cortar(origem: Path, inicio: float, fim: float, destino: Path,
           bitrate: str = BITRATE, forcar: bool = False) -> Path:
    """Corta `[inicio, fim]` de `origem` em `destino`. Devolve `destino`.

    `-ss` antes de `-i` com `-accurate_seek`: rápido e exato, porque estamos
    recodificando de todo jeito. Sem `-accurate_seek` o corte cai no keyframe
    anterior e o clipe começa antes do que diz começar: num arquivo que existe
    para ser evidência, isso é o defeito, não detalhe.
    """
    if not ffmpeg_disponivel():
        raise ErroClipe(
            "ffmpeg ausente — sem ele não há clipe. Instalar (`brew install "
            "ffmpeg`) ou construir o site com clipes desligados, mas não "
            "silenciar: trecho com nome e sem clipe é afirmação sem evidência."
        )
    if not origem.exists():
        raise ErroClipe(f"áudio original ausente: {origem}")
    if fim <= inicio:
        raise ErroClipe(f"janela vazia ou invertida: [{inicio}, {fim}]")

    if destino.exists() and not forcar:
        return destino

    destino.parent.mkdir(parents=True, exist_ok=True)
    # A marca de "pela metade" vai no miolo do nome, não no fim: o ffmpeg
    # deduz o formato de saída pela extensão, e um arquivo terminando em
    # `.parcial` fazia ele abortar com "Unable to find a suitable output
    # format". Achado por teste, e é o tipo de defeito que só aparece quando o
    # corte roda de verdade.
    parcial = destino.with_name(f"{destino.stem}.parcial{destino.suffix}")
    cmd = [
        "ffmpeg", "-nostdin", "-v", "error", "-y",
        "-accurate_seek", "-ss", f"{inicio:.3f}", "-t", f"{fim - inicio:.3f}",
        "-i", str(origem),
        "-vn", "-ac", "1", "-c:a", "aac", "-b:a", bitrate,
        # nada da origem além do som: título, descrição e capítulos do vídeo
        # baixado não vão para o clipe publicado
        "-map_metadata", "-1", "-map_chapters", "-1",
        "-movflags", "+faststart",
        str(parcial),
    ]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0 or not parcial.exists():
        parcial.unlink(missing_ok=True)
        raise ErroClipe(
            f"ffmpeg falhou ({r.returncode}) em {origem.name} "
            f"[{inicio:.1f}, {fim:.1f}]: {(r.stderr or '').strip()[:300]}"
        )
    # Renomear só no fim: arquivo pela metade num diretório servido é pior que
    # arquivo ausente, porque ausência aparece e meio-arquivo toca errado.
    parcial.replace(destino)
    return destino


def clipes_de_sessao(blocos: Sequence[Sequence[Atribuicao]],
                     video_id: str,
                     origem: Path,
                     destino_dir: Path,
                     max_s: float = MAX_CLIPE_S,
                     ) -> dict[int, Clipe]:
    """Um clipe por turno com nome. Devolve `{inicio_do_turno_int: Clipe}`.

    A chave é `int(inicio)` do cabeçalho do turno, que é a mesma âncora que
    `bloco_turno` usa em `id="t<inicio>"`: assim o HTML encontra o clipe sem
    precisar recalcular janela.

    Turno sem nome não entra: não há afirmação a auditar. Turno com nome cujo
    corte falhar levanta `ErroClipe` e derruba a construção, porque publicar
    nome sem a evidência que este módulo existe para dar é pior do que não
    publicar a página.
    """
    saida: dict[int, Clipe] = {}
    for bloco in blocos:
        cab = bloco[0]
        if not (cab.publicavel and cab.falante):
            continue
        ini, fim, pega = janela_do_turno(bloco, max_s=max_s)
        destino = destino_dir / nome_do_arquivo(video_id, ini, fim)
        cortar(origem, ini, fim, destino)
        saida[int(cab.inicio)] = Clipe(destino, ini, fim, pega)
    return saida
