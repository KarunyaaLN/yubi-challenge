.PHONY: run test bench

run:
	docker build -t yubi-mm .
	docker run --rm -v "$(CURDIR)/out:/app/out" yubi-mm

test:
	pytest -q

bench:
	PYTHONPATH=src python -m mm bench --seeds 20 --duration 60 --out out
