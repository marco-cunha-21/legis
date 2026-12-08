#!/usr/bin/env bash
# Regera os dados do portal Legis a partir das coletas, na ordem certa.
# A ordem importa: copiar_votos_municipais.py recopia os arquivos por UF da
# coleta e apaga o tema estimado; por isso os temas são aplicados depois dela.
#
# Uso: portal/gerador/atualizar-dados.sh <pasta da coleta de votos municipais> <pasta dados do portal> <resultado-teste-temas.json>
set -euo pipefail
COLETA="$1"; DADOS="$2"; TESTE="$3"
RAIZ="$(cd "$(dirname "$0")/../.." && pwd)"
cp "$COLETA/votos-municipais-indice.json" "$DADOS/"
python3 "$RAIZ/portal/gerador/copiar_votos_municipais.py" "$COLETA" "$DADOS"   # acerta no índice a contagem de quem está fora da lista
python3 "$RAIZ/coleta/temas/aplicar_municipal.py" "$DADOS/votos" "$TESTE"
mkdir -p "$DADOS/../pautas-saida"
python3 "$RAIZ/coleta/pautas/pautas.py" "$DADOS" "$DADOS/../pautas-saida/pautas.json"
mkdir -p "$DADOS/pautas" && cp "$DADOS/../pautas-saida/pautas/"*.json "$DADOS/pautas/"
# Proposições cadastradas com atraso: os arquivos anuais da Câmara não as trazem; a API lista. Falha aqui não para a
# atualização: sem a conferência, a página de situação mostra a lacuna (status.py, proposicoes_sem_complemento)
python3 "$RAIZ/portal/gerador/complementar_proposicoes.py" "$DADOS/proposicoes-2025-2026.json" > /dev/null || echo "AVISO: proposições não conferidas contra a API da Câmara"
# Temas federais recontados da mesma entrada das outras páginas (depois de complementar_proposicoes)
python3 "$RAIZ/portal/gerador/temas_federais.py" "$DADOS" > /dev/null || echo "AVISO: temas federais não recontados"
python3 "$RAIZ/portal/gerador/derivar_dados.py" "$DADOS"
python3 "$RAIZ/portal/gerador/partido_atual.py" "$DADOS/federal.json" "$RAIZ/dados/cadastros/camara.json"
python3 "$RAIZ/portal/gerador/https_senado.py" "$DADOS/federal.json"   # página e foto do Senado em https (o serviço publica http)
# Assembleias (opcional): VOTOS_ESTADUAIS_DIR aponta para a coleta do mesmo coletor sobre os SAPL das assembleias
if [ -n "${VOTOS_ESTADUAIS_DIR:-}" ] && [ -f "$VOTOS_ESTADUAIS_DIR/votos-municipais.json" ]; then
  python3 "$RAIZ/coleta/votos_municipais/portal_estaduais.py" "$VOTOS_ESTADUAIS_DIR/votos-municipais.json" "$RAIZ/dados/cadastros" "$DADOS/votos/votos-estaduais.json"
fi
# ALEPE e ALRN (opcional): ASSEMBLEIAS_API_DIR aponta para o acervo de coleta/assembleias_api.py (dados/assembleias).
# Troca PE e RN em estadual.json pelo cadastro diário (dados/cadastros/al-pe.json, al-rn.json) e põe os votos
# nominais da ALRN em votos-estaduais.json; depois do SAPL, que regrava esse arquivo
if [ -n "${ASSEMBLEIAS_API_DIR:-}" ] && [ -d "$ASSEMBLEIAS_API_DIR/RN/votos" ]; then
  python3 "$RAIZ/coleta/estadual/portal_api.py" "$DADOS" "${CADASTROS_DIR:-$RAIZ/dados/cadastros}" "$ASSEMBLEIAS_API_DIR"
fi
# O que mudou nas câmaras (opcional): TRAMITACAO_MUNICIPAL_DIR aponta para a coleta de tramitação municipal
if [ -n "${TRAMITACAO_MUNICIPAL_DIR:-}" ] && [ -f "$TRAMITACAO_MUNICIPAL_DIR/indice.json" ]; then
  python3 "$RAIZ/coleta/tramitacao/portal_mudou_municipal.py" "$TRAMITACAO_MUNICIPAL_DIR" "$DADOS/votos" "$DADOS"
fi
# Mandato do vereador (fim, afastamento) e homônimos: lê o cadastro bruto de mandatos do SAPL, que liga a saída ao
# código do parlamentar (nunca pelo nome). Precisa dos votos municipais já copiados (última presença)
MANDATOS_MUNICIPAIS="${MANDATOS_MUNICIPAIS:-$RAIZ/dados/mandatos-municipais/mandatos-municipais.json}"
if [ -f "$MANDATOS_MUNICIPAIS" ]; then
  python3 "$RAIZ/portal/gerador/mandato_vereadores.py" --mandatos "$MANDATOS_MUNICIPAIS" --dados "$DADOS" --saida "$DADOS/vereadores-mandato.json" > /dev/null
  # Mandatos vigentes contando uma vez a mesma pessoa com dois cadastros (depende do vereadores-mandato.json acima)
  python3 "$RAIZ/coleta/cadastros/portal_mandatos.py" "$MANDATOS_MUNICIPAIS" "$DADOS/cadeiras-municipais.json" --mesma-pessoa "$DADOS/vereadores-mandato.json" > /dev/null || echo "AVISO: cadeiras municipais não recalculadas"
fi
# Comissões (arquivo da legislatura + API, uma consulta por vez, cache novo a cada execução), gênero oficial, situação
# atual dos deputados e índices separados em leve e pesado
CACHE_LEGIS="${LEGIS_CACHE:-$HOME/legis-cache}"   # fora do repositório
CACHE_COMISSOES="${CACHE_COMISSOES:-$CACHE_LEGIS/comissoes-$(date +%Y%m%d)}"
python3 "$RAIZ/portal/gerador/comissoes.py" --saida "$DADOS/comissoes.json" --coletar --minutos 30 --cache "$CACHE_COMISSOES" --senado-de "$DADOS/comissoes.json" > /dev/null || echo "AVISO: comissões não remontadas"
python3 "$RAIZ/portal/gerador/sexo_parlamentar.py" --federal "$DADOS/federal.json" --saida "$DADOS/sexo.json" > /dev/null || echo "AVISO: sexo.json não gerado (texto neutro)"
python3 "$RAIZ/portal/gerador/situacao_camara.py" --federal "$DADOS/federal.json" --perfil "$DADOS/perfil/camara.json" --cache "$CACHE_LEGIS/situacao-camara" --saida "$DADOS/situacao-camara.json" > /dev/null || echo "AVISO: situação dos deputados não atualizada"
# Partido atual de novo, agora com a situação oficial e o histórico do perfil (só troca quando os dois concordam)
python3 "$RAIZ/portal/gerador/partido_atual.py" "$DADOS/federal.json" "$RAIZ/dados/cadastros/camara.json" "$DADOS/situacao-camara.json" "$DADOS/perfil/camara.json" > /dev/null || echo "AVISO: partido atual não conferido com a situação oficial"
[ -d "$DADOS/indices" ] && { python3 "$RAIZ/portal/gerador/derivar_indices_leves.py" "$DADOS/indices" --perfil-camara "$DADOS/perfil/camara.json" > /dev/null || echo "AVISO: índices não separados em leve e pesado"; }
# Fatias por deputado (ficha e comprovantes baixam só o balde da pessoa) e texto dos discursos à parte
python3 "$RAIZ/portal/gerador/fatiar.py" "$DADOS"
# Dado pessoal: última passada sobre todo texto livre de todos os arquivos (CPF, telefone, e-mail), e conferência
# que para a atualização se sobrar algum
python3 "$RAIZ/portal/gerador/limpar_pessoais.py" "$DADOS" > /dev/null
python3 "$RAIZ/portal/gerador/limpar_pessoais.py" "$DADOS" --conferir > /dev/null || { echo "FALHOU: dado pessoal restante em $DADOS"; exit 1; }
# Situação dos dados (página #/status): roda por último, para ler o que acabou de ser gerado
python3 "$RAIZ/portal/gerador/status.py" "$DADOS" "$DADOS/status.json" --publicacoes "$RAIZ/dados/portal/publicacoes.jsonl" --erros "$RAIZ/dados/portal/erros-conhecidos.json" ${RELATO_URL:+--relato "$RELATO_URL"}
echo "dados do portal regerados em $DADOS"
