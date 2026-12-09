COMPOSE := docker compose -f docker-compose.yml
UNIT_DIR := $(HOME)/.config/systemd/user
UV := $(shell command -v uv)

.PHONY: help start stop restart recreate logs poll triage import-wl shell \
        service-install service-uninstall service-start service-stop service-restart service-status service-logs \
        ai-on ai-off ai-status test frontend frontend-dev typecheck

help:
	@echo "Docker:  start stop restart recreate logs poll triage import-wl shell"
	@echo "systemd: service-install service-uninstall service-start service-stop service-restart service-status service-logs"
	@echo "AI:      ai-off ai-on ai-status   (kill switch; same as the button in the UI)"
	@echo "Dev:     test   (pytest, no network) · frontend (build the React UI) · frontend-dev (Vite on :5173) · typecheck"
	@echo "Run only ONE of Docker / systemd / 'uv run yttriage run': they share port 8792 and data/."

# ── Docker ──
start:
	$(COMPOSE) up -d --build

stop:
	$(COMPOSE) down

# Pick up Python code changes (source is bind-mounted)
restart:
	$(COMPOSE) restart app

recreate:
	$(COMPOSE) down
	$(COMPOSE) up -d --force-recreate --build

logs:
	$(COMPOSE) logs -f app

poll:
	$(COMPOSE) exec app yttriage poll

triage:
	$(COMPOSE) exec app yttriage triage

import-wl:
	$(COMPOSE) exec app yttriage import-wl

shell:
	$(COMPOSE) exec app bash

# ── systemd user service (native, no Docker) ──
service-install:
	@test -n "$(UV)" || { echo "uv not found on PATH"; exit 1; }
	mkdir -p $(UNIT_DIR)
	sed -e 's#@DIR@#$(CURDIR)#g' -e 's#@UV@#$(UV)#g' yt-triage.service > $(UNIT_DIR)/yt-triage.service
	systemctl --user daemon-reload
	systemctl --user enable --now yt-triage
	@echo "Installed. Status: make service-status   (start without login: sudo loginctl enable-linger $$USER)"

service-uninstall:
	-systemctl --user disable --now yt-triage
	rm -f $(UNIT_DIR)/yt-triage.service
	systemctl --user daemon-reload

service-start:
	systemctl --user start yt-triage

service-stop:
	systemctl --user stop yt-triage

service-restart:
	systemctl --user restart yt-triage

service-status:
	systemctl --user status yt-triage --no-pager

service-logs:
	journalctl --user -u yt-triage -f

# ── AI kill switch (works for any of the run modes: they share data/) ──
ai-off:
	$(UV) run yttriage ai off

ai-on:
	$(UV) run yttriage ai on

ai-status:
	$(UV) run yttriage ai status

# ── Dev ──
test:
	uv run --dev pytest -q tests

# React UI (frontend/) -> frontend/dist on disk, built in a throwaway Node container (no Node needed on the host).
# The app container mounts frontend/dist, so a browser reload shows the new build: no image rebuild, no restart.
frontend:
	$(COMPOSE) run --rm frontend

# Hot-reloading UI on http://localhost:5173 that talks to the running server on :8792 (needs Node on the host)
frontend-dev:
	cd frontend && npm install && npm run dev

typecheck:
	cd frontend && npm run typecheck
