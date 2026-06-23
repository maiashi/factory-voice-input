db-up:
	docker compose up -d postgres
db-down:
	docker compose down postgres
db-log:
	docker compose logs postgres

ollama-up:
	docker compose up -d ollama
ollama-down:
	docker compose down ollama
ollama-log:
	docker compose logs ollama

frontend-up:
	docker compose up -d frontend
frontend-down:
	docker compose down frontend
frontend-log:
	docker compose logs frontend

backend-up:
	docker compose up -d backend
backend-down:
	docker compose down backend
backend-log:
	docker compose logs backend

clean:
	docker compose down -v
build:
	docker compose up -d --build

all-up:
	docker compose up -d
all-down:
	docker compose down

.PHONY: test
test:
	cd backend && .venv/bin/python -m pytest test_main.py -v

