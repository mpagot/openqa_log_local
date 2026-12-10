.PHONY: all lint ruff format mypy ty docstyle test build tidy lint-strict

all: lint test

lint: ruff format mypy ty

ruff:
	uv run ruff check src/

format:
	uv run ruff format --check src/

mypy:
	uv run mypy --check-untyped-defs src/

ty:
	uv run ty check src/

test:
	uv run pytest --cache-clear || uv run pytest --lf -vv -o log_cli=true -o log_cli_level=10

build:
	uv build

docstyle:
	uv run ruff check --select D src/

doc:
	uv run pdoc --docformat google src/openqa_log_local

tidy:
	uv run ruff format src/
	uv run ruff check --fix src/

lint-strict:
	uv run ruff check --preview \
		--select E,F,D,Q,PL,T100,T2,TD,W,I,ERA,B,SIM,C4,T10,FIX,ISC,ICN,INP,PIE,T20,RSE,RET,SLF,FURB,EXE,BLE,A,DTZ,LOG,G,C90,PERF,PGH,ARG,RUF,ANN,S,FBT,TRY,DOC,YTT,ASYNC,COM,EM,INT,PYI,PT,SLOT,TID,TC,PTH,FLY,NPY,PD,N,PLE,PLR,PLW,FA,UP \
		--ignore D203,PLC1802,D213,PLR0904,DOC201,DOC501,COM812 \
		src/
