PY ?= python3

.PHONY: ajuda instalar teste teste-rede reproduzir verificar dicionario

ajuda:
	@echo "make instalar     instala o núcleo e as dependências da suíte"
	@echo "make teste        roda a suíte sem rede"
	@echo "make teste-rede   roda só os testes que usam a rede"
	@echo "make reproduzir   recalcula os números da pesquisa (nível A)"
	@echo "make verificar    varre o repositório atrás de dado pessoal, token, log e caminho de usuário"
	@echo "make dicionario   regera dados/DICIONARIO.md a partir do empacotador"

instalar:
	$(PY) -m pip install -r requirements-dev.txt

teste:
	$(PY) -m pytest

teste-rede:
	$(PY) -m pytest -m rede

reproduzir:
	$(PY) pesquisa/reproduzir.py

verificar:
	$(PY) scripts/verificar_publico.py

dicionario:
	$(PY) scripts/gerar_dicionario.py
