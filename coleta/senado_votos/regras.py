"""Regras de classificação dos códigos de voto do Senado e de cálculo, escritas antes de qualquer conta.

montar.py importa CODIGOS e REGRAS daqui.
"""

# Código -> (grupo, significado oficial). Significados: serviço /plenario/lista/tiposComparecimento
# e campo descricaoVotoParlamentar de /votacao. Onde a fonte não traz descrição, isso é dito.
CODIGOS = {
    "Sim": ("VOTO", "Voto Sim (votação aberta)."),
    "Não": ("VOTO", "Voto Não (votação aberta)."),
    "Abstenção": ("VOTO", "Abstenção registrada no painel (votação aberta). Conta como voto registrado e como posição própria."),
    "Votou": ("VOTO_SECRETO", "Usado só em votação secreta: o senador votou, mas o voto individual é sigiloso. Registramos apenas a participação."),
    "P-NRV": ("PRESENTE_SEM_VOTO", "Presente – Não registrou voto."),
    "P-OD": ("PRESENTE_SEM_VOTO", "Presente – Obstrução Declarada (obstrução)."),
    "Presidente (art. 51 RISF)": ("PRESENTE_SEM_VOTO", "Senador que presidia a sessão na votação. A API não traz descrição para este código; pelo Regimento Interno do Senado o presidente só vota em votação aberta para desempatar."),
    "AP": ("AUSENCIA_JUSTIFICADA", "Atividade parlamentar (art. 13 do RISF, conforme a página oficial da votação)."),
    "MIS": ("AUSENCIA_JUSTIFICADA", "Missão da Casa no País/exterior (a página oficial mostra 'Presente (art. 40 - em Missão)')."),
    "MERC": ("AUSENCIA_JUSTIFICADA", "Código sem descrição na API e ausente da tabela oficial; a tabela traz 'MER' = 'Presente no Parlamento do Mercosul'. Tratado como representação externa."),
    "LS": ("AUSENCIA_JUSTIFICADA", "Licença saúde."),
    "LP": ("AUSENCIA_JUSTIFICADA", "Licença Particular."),
    "LG": ("AUSENCIA_JUSTIFICADA", "Licença à gestante."),
    "LAP": ("AUSENCIA_JUSTIFICADA", "Licença paternidade ou ao adotante."),
    "LIC": ("AUSENCIA_JUSTIFICADA", "Licença, sem o tipo: código do Legis, não do Senado. No voto de cada senador, LS, LP, LG e LAP saem como LIC (docs/privacidade.md)."),
    "NA": ("AUSENCIA_JUSTIFICADA", "'Dispositivo não citado' (descrição oficial). Ausência registrada com justificativa sem artigo regimental citado; o significado exato não é detalhado na documentação."),
    "NCom": ("AUSENCIA", "Não Compareceu (ausência sem justificativa registrada)."),
}

REGRAS = """\
FONTE E ESCOPO
- Senadores: os 81 de /dadosabertos/senador/lista/atual (em exercício na data de geração; inclui suplentes em exercício).
- Votações: /dadosabertos/votacao?dataInicio=...&dataFim=..., consultado mês a mês de 2019-02-01 até a data de geração (legislaturas 56 e 57). Esse serviço só traz votações do Plenário do Senado (casaSessao = SF) e só lista votos individuais de votações nominais; votações simbólicas não aparecem. Votações de comissões e de sessões do Congresso Nacional não entram.
- Uma votação = um registro com codigoSessaoVotacao único (o mesmo projeto pode ter várias: texto principal, destaques, requerimentos).

VOTAÇÃO REGISTRADA DUAS VEZES (requerimento)
- A fonte às vezes publica a votação nominal de um requerimento (RQS) duas vezes: uma ligada ao próprio RQS e outra à matéria a que ele se refere, com a mesma lista nominal voto a voto (o informe legislativo oficial registra uma votação só).
- Regra: dois registros da mesma sessão (codigoSessao), mesma data, mesmo resultado, mesma votação secreta ou aberta e lista nominal idêntica (cada senador com o mesmo código), em que um é um RQS e a descrição do outro cita esse requerimento ("Requerimento nº <n>, de <ano>"), são a mesma votação. Fica o registro do RQS; o outro sai das contas e fica listado em meta.duplicadas (com o motivo), e o registro mantido leva o número e a matéria do descartado em 'tambem_registrada_como'.
- Duas votações distintas com a mesma lista (1º e 2º turno de uma PEC, duas mensagens na mesma sessão) não são juntadas: nenhuma delas é um requerimento citado pela outra.

REGISTRO EM ATUALIZAÇÃO
- O Senado completa o registro de uma votação depois da sessão (já se viu senador registrado como 'NCom' no fim do dia e, depois, com outro código). Por isso os meses que tocam os últimos 35 dias são baixados de novo a cada rodada (baixar_votacoes.py, SENADO_RELER_DIAS), e as votações dos últimos JANELA_DIAS dias antes da geração (padrão 3, SENADO_JANELA_DIAS) saem com 'em_atualizacao': true e estão listadas em meta.janela_atualizacao: o portal deve dizer "registro em atualização pelo Senado" ao lado delas.

VOTAÇÃO SECRETA (votacaoSecreta = 'S')
- O voto individual é sigiloso. A fonte só informa 'Votou' (participou) ou o motivo de ausência. Gravamos apenas a lista de votações secretas em que o senador participou ('Votou'), em 'secretas_participou'. Nenhum Sim/Não/Abstenção individual de votação secreta é gravado (verificado por asserção). Os totais Sim/Não/Abstenção da votação, que são públicos, aparecem em 'votacoes'.

O QUE CONTA COMO VOTO (votações abertas)
- Voto registrado = 'Sim', 'Não' ou 'Abstenção'. Todos os outros códigos significam que o senador não registrou voto.
- Grupos de códigos (cada código visto na fonte e seu significado oficial estão em meta.codigos):
  VOTO: Sim, Não, Abstenção. VOTO_SECRETO: Votou.
  PRESENTE_SEM_VOTO: P-NRV, P-OD (obstrução declarada), Presidente (art. 51 RISF).
  AUSENCIA_JUSTIFICADA: AP, MIS, MERC, LS, LP, LG, LAP, NA.
  AUSENCIA: NCom.
- Licença no voto de cada senador: LS (saúde), LP (particular), LG (gestante) e LAP (paternidade ou adoção) saem como LIC, licença sem o tipo, em senadores[codigo].votos e em resumo.por_codigo. Saúde e família de pessoa nomeada não são publicadas, e a particular entra junto para que LIC não aponte, por exclusão, para as outras. O grupo é o mesmo (AUSENCIA_JUSTIFICADA), então presença e demais contas não mudam. meta.codigos guarda a contagem de cada código oficial no total, sem pessoa.
- Obstrução (P-OD) não conta como voto nem como posição na concordância partidária.

ELEGIBILIDADE E PRESENÇA (por senador, só votações abertas com lista nominal)
- Elegível = o senador aparece na lista nominal da votação. A fonte lista os senadores em exercício naquela data (normalmente 80 ou 81 nomes), com voto ou motivo de ausência. Votações de antes da posse, de quando o senador estava fora do exercício (ex.: suplente que já devolveu a vaga) ou em que ele não aparece não contam.
- n_votacoes_nominais = número de votações abertas em que o senador é elegível.
- presenca = votos registrados (Sim+Não+Abstenção) / elegíveis.
- presenca_sem_justificadas = votos registrados / (elegíveis - AUSENCIA_JUSTIFICADA - Presidente). Ou seja, não conta contra o senador licenças, missões, atividade parlamentar registrada e as vezes em que presidia a sessão.
- secretas: elegíveis = aparece na lista da votação secreta; participou = 'Votou'.
- pct_sim / pct_nao / pct_abst = parcela de cada opção sobre os votos registrados (Sim+Não+Abstenção) em votações abertas.

CONCORDÂNCIA COM O PRÓPRIO PARTIDO (definida antes do cálculo)
- Partido = siglaPartidoParlamentar no registro do voto, que a fonte grava com o partido da época da votação (quem troca de partido aparece com a sigla de cada época). Não usamos o partido atual.
- Para cada votação aberta em que o senador votou Sim, Não ou Abstenção: colegas = os outros senadores do mesmo partido naquela votação (inclusive quem não está mais no Senado hoje) que votaram Sim, Não ou Abstenção. Posição do partido = a opção mais votada entre esses colegas (pluralidade; Abstenção é uma opção).
- A votação fica fora da conta se nenhum colega votou ou se houver empate na opção mais votada.
- concordancia_partido = votações em que o voto do senador é igual à posição do partido / votações que entraram na conta. Também informamos n_concordancia (o denominador).

TOTAIS DAS VOTAÇÕES
- 'totais' = totalVotosSim/Nao/Abstencao como vêm da fonte. A fonte só preenche esses campos nas votações secretas; nas abertas vêm nulos e ficam nulos.
- 'totais_lista' (só votações abertas) = contagem nossa de Sim, Não e Abstenção na lista nominal da fonte. Não inclui o voto do presidente, que aparece como 'Presidente (art. 51 RISF)'.

LIMITES
- Os números refletem só o que a fonte publica. Uma votação aberta (codigoSessaoVotacao 5981, 26/06/2019) não tem lista nominal na fonte e fica fora das contas individuais.
"""
