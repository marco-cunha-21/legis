# Fontes

Os coletores leem o `robots.txt` do servidor antes do primeiro pedido (os de API e os downloads de referência do benchmark pela função comum de `legis/rede.py`) e não pedem caminho proibido; `robots.txt` que responde 4xx vale como ausência de regra (RFC 9309), que é o caso de legis.senado.leg.br, onde ele responde 403 a qualquer cliente, e um 5xx no `robots.txt` para o servidor. Eles identificam o projeto no User-Agent, escrito num lugar só (`legis/rede.py`; alguns acrescentam a tarefa entre os parênteses), com o contato de `LEGIS_CONTATO` quando a variável está definida, guardam cache em disco e são retomáveis. Depois de 401, 403 ou 429 o coletor para aquele servidor e não repete o pedido; um 5xx é repetido poucas vezes, com espera crescente. Nenhum resolve CAPTCHA nem usa login. A espera entre pedidos ao mesmo servidor depende do coletor. Onde o servidor publica `Crawl-delay`, vale o maior dos dois:

| coletor | espera entre pedidos ao mesmo servidor | paralelismo |
|---|---|---|
| acervo do SAPL das câmaras (`coleta/sapl_nacional.py`, `coleta/indices/sapl.py`, `coleta/assembleias.py`) | 60 s | até 32 câmaras ao mesmo tempo, no máximo 12 por endereço IP |
| votos, vereadores, mandatos e atas no SAPL (`coleta/votos_municipais/`, `coleta/vereadores_api/`, `coleta/cadastros/mandatos_sapl.py`, `coleta/atas/`) | 5 s; os SAPL hospedados pelo Interlegis pedem 60 s no `Crawl-delay`; depois de erro de rede, 15 s; depois de 503, 60 s; 429 para a câmara | um pedido por vez em cada câmara, de 5 a 60 câmaras em paralelo conforme o coletor |
| assembleias por API própria (`coleta/assembleias_api.py`, `coleta/indices/api_estaduais.py`, `coleta/estadual/sapl_baixar.py`) | 1 s; ALEPE 1,5 s; ALEP 10 s no portal de transparência e 2 s no servidor das planilhas | uma casa por vez |
| assembleias pela página oficial (`coleta/indices/assembleias/`) | 2 s; 3 s nos diários e atas em PDF de MA, MS, MT e PA | sequencial |
| API de dados abertos da Câmara (`coleta/indices/camara*.py`, `coleta/discursos/camara.py`, `coleta/pec/`, `coleta/tramitacao/camara.py`, `coleta/ceap/conferir.py`) | 0,3 a 1 s | sequencial |
| páginas de www.camara.leg.br | 1,5 s; 10 s na leitura de orientação de bancada (`coleta/fidelidade_camara.py`) | sequencial |
| API de dados abertos do Senado (`coleta/senado_votos/`, `coleta/indices/senado*.py`, `coleta/discursos/senado.py`, `coleta/pec/coletar_senado.py`) | 1 a 2 s; 10 s nas páginas antigas de www25.senado.leg.br | sequencial |
| TSE, Portal da Transparência e serviços administrativos do Senado (`coleta/fontes_federais/`) | 3 s, 3 s e 2 s | sequencial |
| gerador do portal (`portal/gerador/`) | 0,5 s na Câmara, 2 s no Senado | sequencial |
| atas em PDF de Goiânia (`legis/gabarito.py`) | `atas.pausa_s` do YAML da casa | sequencial |

Os arquivos anuais grandes da Câmara (votações, votos, orientações) são poucos e baixados um depois do outro, sem espera adicional.

| fonte | o que vem | coletor |
|---|---|---|
| SAPL de cada câmara (API REST do Interlegis) | sessões, votações nominais e voto por vereador, parlamentares, mandatos, matérias e tramitação, atas em PDF | `coleta/sapl_nacional.py`, `coleta/votos_municipais/`, `coleta/vereadores_api/`, `coleta/cadastros/mandatos_sapl.py`, `coleta/atas/` |
| Dados abertos da Câmara dos Deputados | arquivos anuais de votações, votos, orientações e discursos; API v2 de proposições, autores e tramitações; cota parlamentar | `coleta/congresso.py`, `coleta/discursos/camara.py`, `coleta/pec/coletar.py`, `coleta/tramitacao/camara.py`, `coleta/ceap/` |
| Escriba (notas taquigráficas da Câmara) | texto taquigráfico por trecho de 4 minutos, com o link do áudio oficial do mesmo trecho | `pesquisa/scripts/benchmark_camara.py` |
| Dados abertos do Senado | senadores, votações nominais desde 1991, pronunciamentos com texto integral, notas taquigráficas por quarto, áudio | `coleta/senado.py`, `coleta/senado_votos/`, `coleta/discursos/senado.py`, `coleta/pec/coletar_senado.py`, `pesquisa/scripts/benchmark_senado.py` |
| Assembleias legislativas | as que usam SAPL pela mesma API; ALEPE e ALRN por API própria; as demais pela página oficial, uma por UF | `coleta/assembleias.py`, `coleta/assembleias_api.py`, `coleta/indices/assembleias/<uf>.py`, `coleta/estadual/` |
| TSE (dados abertos) | candidaturas, eleitos e bens declarados | `coleta/tse/eleitos_municipais.py`, `coleta/fontes_federais/tse.py` |
| Portal da Transparência e serviços administrativos do Senado | emendas parlamentares, cota e viagens de senadores | `coleta/fontes_federais/emendas.py`, `coleta/fontes_federais/senado_adm.py` |
| IBGE | lista de municípios e distritos (toponímia independente de transcrição) | `legis/censo.py`, `legis/novo_cadastro.py` |
| Vídeo das sessões | canal da câmara no YouTube ou arquivo publicado no site da própria câmara | `legis/ingestao.py`, `legis/ingestao_casa.py` |

## Descoberta das câmaras com SAPL

`coleta/sapl_nacional.py descobrir` parte dos 5.571 municípios e testa `sapl.<slug>.<uf>.leg.br`: DNS primeiro, depois `robots.txt` e uma chamada de API com o esquema conferido. Em 10/11/2026 eram 1.190 municípios com SAPL achado. "Não achado no padrão" não é "sem SAPL": a câmara pode ter o sistema em outro endereço, e a descoberta mede a precisão da regra, não o recall.

Quase todos os SAPL ficam em poucos servidores do Interlegis (897 de 913 em dois endereços IP na primeira descoberta). A concorrência é limitada também por IP, a 12 câmaras ao mesmo tempo: cada câmara recebe no máximo um pedido por minuto, e um servidor físico que hospede muitas câmaras recebe até 12 pedidos por minuto.

## O que cada fonte não dá

O SAPL só tem o que a câmara cadastrou; votação simbólica aparece sem voto individual e é contada, não listada. Algumas câmaras registram reunião de comissão ou audiência como "sessão plenária"; o coletor exclui pelo tipo de sessão e lista as exclusões por câmara. A Câmara dos Deputados não publica o vídeo de cada discurso; o link vai para o registro de dados abertos do dia. Parte das assembleias não tem API e exige leitura de página, com cobertura desigual por UF. O portal do TSE bloqueia acesso programático a alguns arquivos; o coletor não contorna o bloqueio, e esses arquivos são baixados à mão. A ingestão do YouTube usa o yt-dlp e tenta, em ordem, os clientes de reprodução listados no YAML da casa (`ingestao.clientes`); se todos recebem 403, a ingestão para e registra o dia. Desde a ingestão histórica de agosto de 2026 a máquina de coleta recebe 403; a ingestão corrente é de uma sessão por vez, e as câmaras que publicam o áudio no próprio site são baixadas de lá.
