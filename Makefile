PYTHON := $(shell if [ -x .venv/bin/python ]; then echo .venv/bin/python; else echo python3; fi)

.PHONY: run test benchmark serve docker-build docker-run check-words

run:
	$(PYTHON) -m src.main run

test:
	$(PYTHON) -m pytest -v

benchmark:
	$(PYTHON) -m src.main benchmark

serve:
	$(PYTHON) -m src.main serve

docker-build:
	docker build --no-cache -t yubi-p5-pms .

docker-run:
	docker build -t yubi-p5-pms .
	docker run --rm yubi-p5-pms

check-words:
	@$(PYTHON) -c "import sys; words=len(open('SUBMISSION.md', encoding='utf-8').read().split()); print(f'SUBMISSION.md word count: {words}/800'); sys.exit(1 if words > 800 else 0)"
