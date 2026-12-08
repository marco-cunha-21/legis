# Como contribuir

## Ambiente

```bash
python -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt     # núcleo + PDF + planilhas + medição + pytest
python -m pytest                        # sem rede; o que depende de pacote ou dado ausente pula com motivo
```

Os extras `asr` e `diarizacao` (faster-whisper, torch, pyannote) são pesados e só fazem falta para transcrever ou diarizar. As versões exatas usadas nas medições estão em `versoes-da-medicao.txt`: trocar a versão do faster-whisper muda a transcrição, então medições feitas com versões diferentes não se comparam.

Testes que precisam de rede levam a marca `rede` e ficam fora da suíte padrão (`python -m pytest -m rede` para rodá-los).

## Adicionar uma casa

Uma casa nova é um arquivo em `dados/cidades/<slug>.yaml`: cadastro, cargos datados, formulações do rito e fonte de ingestão. Nenhuma linha muda em `legis/`; se precisar mudar, é defeito de arquitetura e deve ser corrigido na origem. O passo a passo está em [docs/adicionar-uma-casa.md](docs/adicionar-uma-casa.md).

## Regras que um pull request não pode quebrar

As invariantes estão em [docs/invariantes.md](docs/invariantes.md). As que mais pesam numa mudança:

- falante é sempre um id do cadastro ou `desconhecido`, nunca texto livre vindo do reconhecimento de fala;
- nome disputado entre duas pessoas é vetado, não desempatado;
- comparação entre configurações usa as duas rodadas no mesmo commit e informa remoções e substituições separadas;
- a referência humana não muda durante uma comparação;
- regra nova de detecção vem com um teste em que ela dispara (controle positivo) e um em que ela não pode disparar.

## Commits

Assunto no imperativo, em inglês, até 72 caracteres, sem ponto final. O corpo explica o porquê e, quando houver, o número que motivou a mudança. Um assunto por commit, com a suíte verde.

## Erros e pedidos

Erro de atribuição de fala e dado pessoal exposto têm prioridade sobre qualquer outra coisa; ver [SECURITY.md](SECURITY.md). Para o resto, abra uma issue com o link da página ou o caminho do arquivo e o que era esperado.
