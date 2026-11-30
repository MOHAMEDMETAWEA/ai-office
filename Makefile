PY ?= python3
demo:      ## offline demo at http://127.0.0.1:8000
	LLM_PROVIDER=mock MOCK_DELAY=0.8 $(PY) -m office.server
test:      ## all tests (UI tests need: pip install playwright && playwright install chromium)
	$(PY) -m unittest discover -s tests -t .
test-fast: ## backend + API tests only
	$(PY) -m unittest tests.test_backend tests.test_server tests.test_openrouter
.PHONY: demo test test-fast
