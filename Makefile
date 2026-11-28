.PHONY: test ingest build train app serve demo

test:
	pytest -v

ingest:
	python3 scripts/ingest.py --workers 12

build:
	python3 scripts/build_dataset.py

train:
	python3 scripts/train_models.py

app:
	pinpointer app demo/esp32_wroom_32_67c7c4b729df48c2.kicad_sch

serve:
	pinpointer serve demo/sample_esp32_audio.kicad_sch

lint:
	ruff check src tests
