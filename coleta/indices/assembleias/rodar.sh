#!/bin/bash
# Roda em sequência, com prazo total, os coletores de assembleia que leem páginas HTML (SP, CE, SC, RJ, BA, MG, RS, GO).
#
#   bash coleta/indices/assembleias/rodar.sh [minutos_totais=180] [ufs="sp ce sc rj ba mg rs go"]
#
# Rotina noturna, agendada à parte (ver docs/operacao.md). Cada coletor recebe uma fatia do prazo (--minutos) e para sozinho ao
# esgotar; o cache em dados/indices/assembleias/cache/<uf> faz a próxima execução continuar de onde parou. Um vigia
# mata o coletor que passar 3 minutos da fatia (feito em shell porque `timeout`, do coreutils, nem sempre existe).
# Saída: dados/indices/<casa>.json, dados/indices/assembleias/<casa>-relatorio.json (ou -sondagem.json) e um log por noite.
set -u
RAIZ="$(cd "$(dirname "$0")/../../.." && pwd)"
TOTAL="${1:-180}"
UFS="${2:-sp ce sc rj ba mg rs go}"
PY="${PYTHON:-python3}"
LOGDIR="$RAIZ/dados/indices/assembleias"
mkdir -p "$LOGDIR"
LOG="$LOGDIR/rodar-$(date +%Y-%m-%d).log"

# fatias: as sondagens (rs, go) e o cadastro de MG levam pouco; o resto divide o prazo
n_pesados=0
for uf in $UFS; do case "$uf" in rs|go|mg) ;; *) n_pesados=$((n_pesados + 1));; esac; done
[ "$n_pesados" -lt 1 ] && n_pesados=1
leve=5
pesado=$(( (TOTAL - 15) / n_pesados ))
[ "$pesado" -lt 5 ] && pesado=5

echo "== $(date '+%Y-%m-%d %H:%M:%S') início; total ${TOTAL} min; ufs: $UFS" >>"$LOG"
for uf in $UFS; do
  script="$RAIZ/coleta/indices/assembleias/$uf.py"
  [ -f "$script" ] || { echo "-- $uf: $script não existe" >>"$LOG"; continue; }
  case "$uf" in rs|go|mg) min=$leve;; *) min=$pesado;; esac
  echo "-- $(date '+%H:%M:%S') $uf --minutos $min" >>"$LOG"
  ( cd "$RAIZ" && exec "$PY" "$script" --minutos "$min" ) >>"$LOG" 2>&1 &
  pid=$!
  ( sleep $(( (min + 3) * 60 )); kill "$pid" 2>/dev/null && echo "-- $uf: morto pelo vigia" >>"$LOG" ) &
  vigia=$!
  wait "$pid"; st=$?
  kill "$vigia" 2>/dev/null; wait "$vigia" 2>/dev/null
  echo "-- $(date '+%H:%M:%S') $uf saiu com $st" >>"$LOG"
done
echo "== $(date '+%Y-%m-%d %H:%M:%S') fim" >>"$LOG"
