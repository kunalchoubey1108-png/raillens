.PHONY: up down verify test logs

up:      ## build and start everything
	docker compose build booking  # one build: every app service shares this image
	docker compose up -d
	@echo "Chaos page: http://localhost:8088   Grafana: http://localhost:3300"

down:    ## stop and remove containers
	docker compose down

verify:  ## end-to-end check of the running stack (about 5 minutes)
	python3 scripts/verify.py

test:    ## unit tests (needs uv)
	cd app && PYTHONPATH=. uv run --no-project --python 3.12 --with pytest --with-requirements requirements.txt pytest -q

logs:
	docker compose logs -f --tail=50 booking payment ticket control
