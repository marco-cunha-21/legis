# Operação

As coletas foram escritas para rodar sem supervisão: cada uma é retomável, tem orçamento de tempo, escreve uma linha de JSON com o resultado e sai com código diferente de zero quando não conseguiu terminar. Um resultado de bloqueio (403, servidor fora do ar) é registrado e a volta segue para a próxima casa.

## O que roda e quando

| volta | frequência | o que faz |
|---|---|---|
| SAPL diário | todo dia | `coleta/sapl_nacional.py sincronizar` e `conferir`, recente primeiro, com orçamento por câmara |
| semanal | uma vez por semana | vereadores em exercício, votações nominais municipais, votações das assembleias, cadeiras e mandatos; depois `portal/gerador/atualizar-dados.sh` e a verificação |
| fontes federais | de madrugada | `coleta/fontes_federais/rodar.sh`: TSE, emendas e serviços administrativos do Senado, com o orçamento dividido entre eles |
| atas | de madrugada | `coleta/colher_atas.py`: atas novas das câmaras com SAPL, para o gabarito de nome e para o que a casa decidiu |

A volta semanal termina pela verificação (placar contra votos individuais e `limpar_pessoais.py --conferir`). Se ela falhar, o resumo sai com `nao_publicar` e a publicação daquela semana não acontece.

## A volta semanal, passo a passo

```bash
python coleta/vereadores_api/coletar.py viva && python coleta/vereadores_api/coletar.py resto
python coleta/vereadores_api/montar.py && python coleta/vereadores_api/conferir.py
python coleta/cadastros/mandatos_sapl.py <vereadores.json> dados/mandatos-municipais/mandatos-municipais.json
python coleta/cadastros/portal_mandatos.py dados/mandatos-municipais/mandatos-municipais.json <dados do portal>/cadeiras-municipais.json
python coleta/votos_municipais/coletar.py && python coleta/votos_municipais/montar.py && python coleta/votos_municipais/conferir.py
python coleta/cadastros/portal.py dados/cadastros <dados do portal>/cadeiras.json
bash portal/gerador/atualizar-dados.sh <coleta de votos municipais> <dados do portal> <teste de temas>
python portal/gerador/limpar_pessoais.py <dados do portal> --conferir
```

As pastas de trabalho vêm de variáveis de ambiente (`VOTOS_MUNICIPAIS_DIR`, `VEREADORES_DIR`, `MANDATOS_DIR`, `LEGIS_CACHE`, `LEGIS_TRABALHO`). Cada `&&` importa: um passo que falha deixa o resultado anterior no lugar.

## Agendar com cron

```cron
# m h dom mês dsem  comando
15 8  *   *   *    cd /srv/legis && .venv/bin/python coleta/sapl_nacional.py sincronizar >> logs/sapl.log 2>&1
0  1  *   *   *    cd /srv/legis && bash coleta/fontes_federais/rodar.sh 300 >> logs/fontes.log 2>&1
30 4  *   *   1    cd /srv/legis && .venv/bin/python -m pytest -q && bash /etc/legis/semanal.sh >> logs/semanal.log 2>&1
```

O repositório não traz um script da volta semanal, porque as pastas de trabalho mudam de instalação para instalação: `/etc/legis/semanal.sh` é um arquivo que você escreve com o bloco da seção anterior e as suas pastas. Rodar a suíte antes, como na linha acima, faz a volta não começar com o código quebrado. O mesmo com systemd:

```ini
# /etc/systemd/system/legis-sapl.service
[Service]
Type=oneshot
WorkingDirectory=/srv/legis
ExecStart=/srv/legis/.venv/bin/python coleta/sapl_nacional.py sincronizar

# /etc/systemd/system/legis-sapl.timer
[Timer]
OnCalendar=*-*-* 08:15
Persistent=true
[Install]
WantedBy=timers.target
```

Numa máquina de coleta instalada antes da renomeação dos coletores, as pastas de dados mudam de nome uma vez, antes da próxima execução: `mv dados/fontes-mac dados/fontes-federais` e `mv dados/indices/fora dados/indices/assembleias`.

Duas coisas que valem para qualquer agendador. Um job que nunca roda não produz erro, produz silêncio; por isso convém um segundo job que confira se o primeiro deixou a linha de resultado do dia e avise se não deixou. E o agendador precisa enxergar `ffmpeg` e o Python do ambiente virtual no PATH, que costuma ser mais curto que o do terminal.
