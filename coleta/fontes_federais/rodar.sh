#!/bin/bash
# Rotina noturna das fontes federais que a rede do servidor do portal não alcança (TSE, Portal da Transparência e
# serviços administrativos do Senado). Roda à parte da volta diária do SAPL: agende com cron na máquina que alcança esses hosts
# (exemplo em docs/operacao.md).
#
#   bash coleta/fontes_federais/rodar.sh            # orçamento padrão: 300 minutos no total
#   bash coleta/fontes_federais/rodar.sh 120        # orçamento total em minutos
#
# Cada etapa é retomável (cache em ~/legis-cache) e roda com prazo próprio; uma etapa que falha não impede as outras.
# Códigos de saída de cada etapa: 0 ok, 2 incompleto (falta arquivo ou houve bloqueio), 3 prazo esgotado (retomar).
# Saída: dados/fontes-federais/{tse,emendas,senado-adm}/ ; registro: dados/fontes-federais/logs/AAAA-MM-DD.log
set -u
RAIZ="$(cd "$(dirname "$0")/../.." && pwd)"
TOTAL="${1:-300}"
PY="${PYTHON:-python3}"
CACHE="${LEGIS_CACHE:-$HOME/legis-cache}"
LOG_DIR="$RAIZ/dados/fontes-federais/logs"
mkdir -p "$LOG_DIR" "$CACHE"
LOG="$LOG_DIR/$(date +%Y-%m-%d).log"

# divisão do orçamento: o TSE tem os arquivos grandes (prestação de contas passa de 1 GB por eleição)
M_SENADO=$(( TOTAL * 15 / 100 ))
M_EMENDAS=$(( TOTAL * 15 / 100 ))
M_TSE=$(( TOTAL - M_SENADO - M_EMENDAS ))

etapa() {
  local nome="$1"; shift
  echo "== $(date '+%Y-%m-%dT%H:%M:%S') $nome: $*" >> "$LOG"
  "$PY" "$@" >> "$LOG" 2>&1
  local cod=$?
  echo "== $(date '+%Y-%m-%dT%H:%M:%S') $nome terminou com código $cod" >> "$LOG"
  RESUMO="$RESUMO $nome=$cod"
}

RESUMO=""
cd "$RAIZ" || exit 1
etapa senado  coleta/fontes_federais/senado_adm.py tudo --minutos "$M_SENADO"  --cache "$CACHE/senado-adm"
etapa emendas coleta/fontes_federais/emendas.py    tudo --minutos "$M_EMENDAS" --cache "$CACHE/emendas"
etapa tse     coleta/fontes_federais/tse.py        tudo --minutos "$M_TSE"     --cache "$CACHE/tse"
echo "fontes-federais:$RESUMO (registro em $LOG)"
