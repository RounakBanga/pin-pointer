.PHONY: test ingest build train serve demo

test:
	pytest -v

ingest:
	python3 scripts/ingest.py --workers 12

build:
	python3 scripts/build_dataset.py

train:
	python3 scripts/train_models.py

serve:
	pinpointer serve demo/sample.kicad_sch

lint:
	ruff check src tests
