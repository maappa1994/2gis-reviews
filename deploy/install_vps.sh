#!/usr/bin/env bash
# Установка сборщика отзывов 2ГИС на Linux VPS.
# Изолированно: /opt/2gis_reviews, отдельный cron, только один location
# в веб-сервере. Конфигурация CRM не изменяется.
#
# Запуск от root:
#   DOMAIN=crm.example.ru bash deploy/install_vps.sh
set -euo pipefail

APP_DIR="/opt/2gis_reviews"
SOURCE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DOMAIN="${DOMAIN:-}"
PYTHON_BIN="$(command -v python3 || true)"

say() { printf '\n\033[1;32m==> %s\033[0m\n' "$*"; }
warn() { printf '\n\033[1;33m[!] %s\033[0m\n' "$*"; }

if [[ "${EUID}" -ne 0 ]]; then
  echo "Запустите от root: sudo DOMAIN=crm.example.ru bash deploy/install_vps.sh" >&2
  exit 1
fi

if [[ -z "${PYTHON_BIN}" ]]; then
  echo "python3 не найден. Установите: apt-get update && apt-get install -y python3" >&2
  exit 1
fi

if [[ ! -f "${SOURCE_DIR}/fetch_reviews.py" ]]; then
  echo "Не найден ${SOURCE_DIR}/fetch_reviews.py" >&2
  exit 1
fi

if ! id www-data >/dev/null 2>&1; then
  echo "Пользователь www-data не найден. Установите nginx/caddy или создайте www-data." >&2
  exit 1
fi

say "Каталог ${APP_DIR}"
install -d -m 0755 -o www-data -g www-data "${APP_DIR}"
install -m 0755 -o www-data -g www-data "${SOURCE_DIR}/fetch_reviews.py" "${APP_DIR}/fetch_reviews.py"
: > "${APP_DIR}/fetch.log"
chown www-data:www-data "${APP_DIR}/fetch.log"
chmod 0644 "${APP_DIR}/fetch.log"
if [[ -f "${SOURCE_DIR}/reviews.json" ]]; then
  install -m 0644 -o www-data -g www-data "${SOURCE_DIR}/reviews.json" "${APP_DIR}/reviews.json"
fi

say "Первичный сбор отзывов"
if ! runuser -u www-data -- "${PYTHON_BIN}" "${APP_DIR}/fetch_reviews.py" \
  --output "${APP_DIR}/reviews.json"; then
  echo "Сбор не удался. Проверьте доступ к public-api.reviews.2gis.com." >&2
  exit 1
fi

runuser -u www-data -- "${PYTHON_BIN}" - "${APP_DIR}/reviews.json" <<'PY'
import json, sys
from pathlib import Path
p = Path(sys.argv[1])
data = json.loads(p.read_text(encoding="utf-8"))
reviews = data.get("reviews") or []
if not reviews:
    raise SystemExit("reviews.json пуст")
print(f"OK: {len(reviews)} отзывов, рейтинг {data.get('rating')}, всего {data.get('total_count')}")
PY

say "Cron: каждый день в 04:00"
cat > /etc/cron.d/2gis-reviews <<EOF
SHELL=/bin/bash
PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
MAILTO=""
0 4 * * * www-data ${PYTHON_BIN} ${APP_DIR}/fetch_reviews.py --output ${APP_DIR}/reviews.json >> ${APP_DIR}/fetch.log 2>&1
EOF
chmod 0644 /etc/cron.d/2gis-reviews
chown root:root /etc/cron.d/2gis-reviews
echo "Создан /etc/cron.d/2gis-reviews"

say "Веб-сервер"
WEBSERVER="none"
if systemctl is-active --quiet nginx 2>/dev/null; then
  WEBSERVER="nginx"
elif systemctl is-active --quiet caddy 2>/dev/null; then
  WEBSERVER="caddy"
fi

if [[ "${WEBSERVER}" == "nginx" ]]; then
  install -d -m 0755 /etc/nginx/snippets
  install -m 0644 "${SOURCE_DIR}/deploy/nginx-2gis-reviews.conf" /etc/nginx/snippets/2gis-reviews.conf
  if grep -Rqs '2gis-reviews.conf' /etc/nginx/nginx.conf /etc/nginx/conf.d /etc/nginx/sites-enabled 2>/dev/null; then
    echo "Snippet уже подключён, проверяю конфиг и перезагружаю nginx..."
    if nginx -t; then
      systemctl reload nginx
      echo "nginx перезагружен без простоя."
    else
      warn "nginx -t не прошёл. Конфиг НЕ перезагружен. Исправьте ошибку вручную."
    fi
  else
    echo "Добавьте внутрь server { ... } вашего сайта:"
    echo "    include /etc/nginx/snippets/2gis-reviews.conf;"
    echo "Затем: nginx -t && systemctl reload nginx"
  fi
elif [[ "${WEBSERVER}" == "caddy" ]]; then
  install -d -m 0755 /etc/caddy
  install -m 0644 "${SOURCE_DIR}/deploy/caddy-2gis-reviews.caddy" /etc/caddy/2gis-reviews.caddy
  if grep -q '2gis-reviews.caddy' /etc/caddy/Caddyfile 2>/dev/null; then
    echo "Snippet уже подключён, проверяю конфиг и перезагружаю Caddy..."
    if caddy validate --config /etc/caddy/Caddyfile; then
      systemctl reload caddy
      echo "Caddy перезагружен без простоя."
    else
      warn "Caddy validate не прошёл. Конфиг НЕ перезагружен."
    fi
  else
    echo "Добавьте внутрь site-блока /etc/caddy/Caddyfile (до reverse_proxy):"
    echo "    import /etc/caddy/2gis-reviews.caddy"
    echo "Затем: caddy validate --config /etc/caddy/Caddyfile && systemctl reload caddy"
  fi
else
  warn "Активный nginx/caddy не найден. Snippet лежит в ${SOURCE_DIR}/deploy/."
fi

if [[ -z "${DOMAIN}" ]]; then
  DOMAIN="$(hostname -f 2>/dev/null || true)"
fi
if [[ -z "${DOMAIN}" || "${DOMAIN}" == "localhost" || "${DOMAIN}" == localhost.* ]]; then
  DOMAIN="$(curl -4 -s --max-time 5 https://ifconfig.me 2>/dev/null || true)"
fi
if [[ -n "${DOMAIN}" ]]; then
  echo
  echo "Публичный адрес после подключения:"
  echo "    https://${DOMAIN}/2gis-reviews/reviews.json"
fi

say "Готово"
echo "Проверка JSON:  ${APP_DIR}/reviews.json"
echo "Лог cron:       ${APP_DIR}/fetch.log"
echo "Расписание:     cat /etc/cron.d/2gis-reviews"
echo "Таймзона:       $(timedatectl show -p Timezone --value 2>/dev/null || echo 'проверьте вручную')"
