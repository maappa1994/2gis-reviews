# 2ГИС: отзывы для Tilda — установка на VPS

Комплект для отдельного размещения на Linux VPS. **Не затрагивает CRM**:
скрипт живёт в `/opt/2gis_reviews`, веб-сервер только отдаёт один файл
`reviews.json`, cron запускает сборщик раз в сутки.

## 1. Установка

Скопируйте каталог проекта на VPS (например, в `/root/2gis_reviews`) и
запустите от root:

```bash
cd /root/2gis_reviews
DOMAIN=crm.example.ru bash deploy/install_vps.sh
```

Скрипт:

- создаёт `/opt/2gis_reviews` и пользователя `www-data` (если есть);
- копирует `fetch_reviews.py`;
- сразу запускает сборку и проверяет, что JSON не пустой;
- создаёт `/etc/cron.d/2gis-reviews` с запуском в **04:00** по локальному
  времени сервера;
- кладёт готовый snippet для nginx или Caddy;
- **не перезаписывает** конфиг CRM. Если snippet ещё не подключён, печатает
  одну строку, которую нужно добавить в конфиг сайта.

## 2. Подключение к nginx

Добавьте внутрь `server { ... }` сайта:

```nginx
include /etc/nginx/snippets/2gis-reviews.conf;
```

Проверьте и перезагрузите без простоя:

```bash
nginx -t && systemctl reload nginx
```

Проверка:

```bash
curl -i https://crm.example.ru/2gis-reviews/reviews.json
```

Ожидаемые заголовки:

```text
Content-Type: application/json; charset=utf-8
Access-Control-Allow-Origin: *
Cache-Control: public, max-age=300
```

## 3. Подключение к Caddy

Добавьте внутрь site-блока Caddyfile (до `reverse_proxy`):

```caddyfile
import /etc/caddy/2gis-reviews.caddy
```

Проверьте и перезагрузите:

```bash
caddy validate --config /etc/caddy/Caddyfile
systemctl reload caddy
```

## 4. Cron

```bash
cat /etc/cron.d/2gis-reviews
tail -n 20 /opt/2gis_reviews/fetch.log
```

Расписание — `0 4 * * *`, локальная таймзона сервера. На Ubuntu проверьте:

```bash
timedatectl
```

Если сервер не в `Asia/Yakutsk`, либо переведите его в эту зону, либо
измените час в `/etc/cron.d/2gis-reviews`.

## 5. Адрес в виджете

После подключения домена замените `DATA_URL` в `widget_template.html`:

```js
var DATA_URL = "https://crm.example.ru/2gis-reviews/reviews.json";
```

и пересоберите файл:

```bash
python3 build_widget.py
```

Готовый `output_widget.html` вставьте в блок **T123** Tilda.

## Важно

- Никаких зависимостей, кроме Python 3 и стандартной библиотеки.
- Сборщик пишет JSON атомарно: при сбое API старый файл остаётся на месте.
- Права на `/opt/2gis_reviews` — `www-data`, файл JSON — `644`.
- Если на VPS уже работает Caddy в Docker (как в `docker-compose.prod.yml`),
  не меняйте конфиг контейнера CRM: разместите snippet на хостовом nginx/Caddy
  или отдельном виртуальном хосте.
