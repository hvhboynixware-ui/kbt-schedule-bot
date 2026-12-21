#!/usr/bin/env bash
set -euo pipefail

APP_DIR="/opt/kbt-bot"

echo "==> Подготовка директорий и прав в ${APP_DIR}..."
mkdir -p "${APP_DIR}/data/uploads"
chmod 700 "${APP_DIR}/data"

if [ ! -f "${APP_DIR}/.env" ]; then
  if [ -f "${APP_DIR}/.env.vps" ]; then
    cp "${APP_DIR}/.env.vps" "${APP_DIR}/.env"
    echo "==> Создан .env из .env.vps — впиши BOT_TOKEN, ADMIN_IDS и MINIAPP_URL!"
  else
    cp "${APP_DIR}/.env.example" "${APP_DIR}/.env"
    echo "==> Создан .env из .env.example — впиши BOT_TOKEN, ADMIN_IDS и MINIAPP_URL!"
  fi
fi
chmod 600 "${APP_DIR}/.env"

if grep -q "^ALLOW_DEV_AUTH=true" "${APP_DIR}/.env"; then
  echo "ОШИБКА: В .env включён ALLOW_DEV_AUTH=true! На VPS обязательно поставь ALLOW_DEV_AUTH=false."
  exit 1
fi

if command -v docker >/dev/null 2>&1 && docker compose version >/dev/null 2>&1; then
  echo "==> Запуск через Docker Compose..."
  cd "${APP_DIR}"
  docker compose up -d --build
  docker compose ps
else
  echo "==> Docker не найден — настройка Python venv + systemd..."
  cd "${APP_DIR}"
  python3 -m venv .venv
  ./.venv/bin/pip install --upgrade pip
  ./.venv/bin/pip install -r requirements.txt
  chown -R www-data:www-data "${APP_DIR}/data"
  cp "${APP_DIR}/deploy/kbt-bot.service" /etc/systemd/system/kbt-bot.service
  systemctl daemon-reload
  systemctl enable --now kbt-bot
  systemctl status kbt-bot --no-pager
fi
