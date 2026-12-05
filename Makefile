.PHONY: run test bench install local

# One command: build the image, run all tests, run the benchmark, write out/ (Docker required)
run:
	docker build -t yubi-mm .
	docker run --rm -v "$(CURDIR)/out:/app/out" yubi-mm

# Without Docker (Python 3.11 or 3.12)
install:
	python -m pip install --require-hashes -r requirements.lock
	python -m pip install --no-deps -e .

test:
	python -m pytest -q

local: test
	python -m mm all --budget-s 150 --out out

bench:
	python -m mm bench --seeds 20 --duration 60 --out out
