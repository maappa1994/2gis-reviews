# 2GIS reviews → Tilda widget

Публичный JSON с отзывами филиала **инЯкутия** (Якутск) в 2ГИС и готовый
виджет для Tilda (блок T123).

- **JSON (Amvera):** <https://inyakutia-2gis-reviews-inyakutia.msk1.amvera.tech/reviews.json>
- **Резервный JSON (GitHub RAW):** <https://raw.githubusercontent.com/maappa1994/2gis-reviews/main/reviews.json>
- **Карточка 2ГИС:** <https://2gis.ru/yakutsk/firm/70000001041194745/tab/reviews>
- **Обновление:** каждый день в **04:00 Asia/Yakutsk** — в сервисе Amvera и резервно в GitHub Actions.
- **CORS:** `Access-Control-Allow-Origin: *`.
- **Кэш:** `max-age=300` у Amvera и GitHub RAW.

## Что внутри

| Файл | Назначение |
|---|---|
| `fetch_reviews.py` | Сборщик на стандартной библиотеке Python 3.9+ |
| `reviews.json` | Готовые данные для виджета |
| `output_widget.html` | Самодостаточный HTML/CSS/JS для Tilda T123 |
| `widget_template.html` | Шаблон виджета |
| `build_widget.py` | Сборка `output_widget.html` с актуальным fallback |
| `.github/workflows/update-reviews.yml` | Ежедневное автообновление |

## Формат JSON

```json
{
  "rating": 5.0,
  "total_count": 83,
  "updated_at": "2026-12-13T01:21:45+09:00",
  "reviews": [
    {
      "id": "264338285",
      "author": "Имя",
      "avatar": "https://... или null",
      "rating": 5,
      "date": "18.08.2026",
      "text": "Текст отзыва",
      "official_answer": "Ответ компании или null"
    }
  ]
}
```

В `reviews` попадают только отзывы с оценкой **4–5** и непустым текстом.
`total_count` — число отзывов в выдаче после фильтра и ручных исключений,
`rating` — рейтинг карточки 2ГИС.

Один отзыв (ID `269768414`, Сергей Горшенев) скрыт из виджета по требованию
заказчика. Чтобы скрыть ещё один отзыв, добавьте его ID в
`EXCLUDED_REVIEW_IDS` в `fetch_reviews.py`.

## Важно про ID

В исходной задаче указан `70000001041194744` — это **ID организации**, у него
нет публичной карточки с отзывами (2ГИС возвращает `0` отзывов и 404 на
странице). Публичная карточка **филиала** — `70000001041194745`:

<https://2gis.ru/yakutsk/firm/70000001041194745/tab/reviews>

Скрипт по умолчанию использует правильный ID филиала. Старый ID можно передать
явно — он автоматически заменяется на ID филиала.

## Запуск вручную

```bash
python3 fetch_reviews.py --output reviews.json --verbose
python3 build_widget.py
```

Скрипт использует публичный web-ключ 2ГИС. Если API отвечает 401/403, он
автоматически пробует разобрать HTML/JSON-state страницы отзывов. При
антибот-защите 2ГИС fallback завершится понятной ошибкой, а не запишет пустой
файл: старый `reviews.json` при этом не перезаписывается.

## Установка виджета в Tilda

1. Откройте страницу в Tilda и добавьте блок **T123** (HTML-код).
2. Скопируйте всё содержимое `output_widget.html` в блок.
3. Сохраните и опубликуйте страницу.
4. Виджет сам загрузит JSON по адресу из константы `DATA_URL`.

Колесо мыши над лентой листает отзывы горизонтально; на краях ленты
прокрутка возвращается странице.

Если нужно поменять адрес данных, отредактируйте `DATA_URL` в
`widget_template.html` и пересоберите `output_widget.html`.

## Amvera

Отдельный проект **`inyakutia-2gis-reviews`**, регион `msk1`, тариф «Начальный».
CRM не затронута: это самостоятельный сервис со своим доменом и постоянным томом.

- JSON: <https://inyakutia-2gis-reviews-inyakutia.msk1.amvera.tech/reviews.json>
- Health: <https://inyakutia-2gis-reviews-inyakutia.msk1.amvera.tech/healthz>
- Внутреннее обновление: каждый день в **04:00 Asia/Yakutsk**.
- Данные: `/data/reviews.json`; при старте сервис сразу обновляет их из 2ГИС.

Исходники сервиса — в локальном каталоге `amvera_app/` (в GitHub не публикуются,
чтобы не дублировать сборщик).

## Свой VPS

В каталоге `deploy/` лежит готовый комплект для отдельного размещения на
Linux VPS: установщик, snippet для nginx, snippet для Caddy и cron на 04:00.
Он не изменяет конфигурацию CRM — только добавляет один `location` для
`/2gis-reviews/reviews.json`. Подробности: [`deploy/README.md`](deploy/README.md).
