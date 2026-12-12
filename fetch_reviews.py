#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Сборщик отзывов 2ГИС для виджета на Tilda.

Изолированный скрипт: не использует базу и настройки CRM.
Зависимости — только стандартная библиотека Python 3.9+.

Что делает:
  1. Забирает отзывы филиала через публичный web-API 2ГИС.
  2. При 401/403 автоматически переходит на разбор HTML/JSON-state страницы.
  3. Оставляет только отзывы с оценкой 4–5 и непустым текстом.
  4. Атомарно пишет reviews.json для отдачи через nginx/Caddy.

Запуск:
  python3 fetch_reviews.py --output /opt/2gis_reviews/reviews.json
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import re
import statistics
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable

# Публичный ID карточки филиала на 2gis.ru.
# В задаче был указан 70000001041194744 — это ID организации (карточки с
# отзывами у него нет). Публичная карточка филиала: ...745:
# https://2gis.ru/yakutsk/firm/70000001041194745/tab/reviews
DEFAULT_BRANCH_ID = "70000001041194745"
LEGACY_ORG_ID = "70000001041194744"
BRANCH_ALIASES = {LEGACY_ORG_ID: DEFAULT_BRANCH_ID}

DEFAULT_API_KEY = "37c04fe6-a560-4549-b459-02309cf643ad"
CITY_SLUG = "yakutsk"
API_HOST = "https://public-api.reviews.2gis.com"
WEB_HOST = "https://2gis.ru"
PAGE_LIMIT = 50
MAX_PAGES = 20

# Отзывы, скрытые из виджета вручную (ID отзыва в 2ГИС).
# 269768414 — Сергей Горшенев, 18.08.2026: скрыт по требованию заказчика.
# Закреплённые отзывы: попадают в начало ленты в виджете и на странице отзывов.
PINNED_REVIEW_IDS = {
    "264338285",  # Анастасия Васильченко, 03.08.2026 — закреплён по решению заказчика
}
EXCLUDED_REVIEW_IDS = {
    "269768414",
}

# Ручные правки текстов: 2ГИС иногда отдаёт склеенные фрагменты (ошибка на их стороне).
# Ключ — id отзыва, значение — исправленный текст.
TEXT_FIXES = {
    # Андрей Иванов, «Рыбалка на Вилюе»: в API приехали склейки
    # «ВилюеВилле», «замечателтнаязамечательная», «отловилисьотловились»,
    # «саиогосамого», «жтэто». Правим только эти места, авторские опечатки оставляем.
    "258609992": (
        "Рыбалка на Вилюе замечательная, отловились все . Клюет как из пулемета.\n"
        "Организация самого тура тоже на высоте , все комфортно и безопасено , "
        "на сколько же это можно сделать в полевых условиях глухой тайги"
    ),
}

FIELDS = ",".join(
    (
        "meta.providers",
        "meta.branch_rating",
        "meta.branch_reviews_count",
        "meta.total_count",
        "reviews.hiding_reason",
        "reviews.is_verified",
    )
)

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)

LOG = logging.getLogger("2gis-reviews")


class SourceError(RuntimeError):
    """Источник недоступен или вернул неожиданный формат."""


def request_bytes(url: str, *, accept: str, timeout: int = 30) -> bytes:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": accept,
            "Accept-Language": "ru-RU,ru;q=0.9,en;q=0.8",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def request_json(url: str, *, timeout: int = 30) -> dict[str, Any]:
    raw = request_bytes(url, accept="application/json", timeout=timeout)
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise SourceError(f"API вернул не JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise SourceError("API вернул JSON неожиданного типа")
    return data


def build_api_url(branch_id: str, api_key: str, *, next_link: str | None = None) -> str:
    if next_link:
        return next_link
    query = urllib.parse.urlencode(
        {
            "limit": PAGE_LIMIT,
            "is_advertiser": "false",
            "fields": FIELDS,
            "without_my_first_review": "false",
            "rated": "true",
            "sort_by": "date_edited",
            "key": api_key,
            "locale": "ru_RU",
        }
    )
    return f"{API_HOST}/2.0/branches/{branch_id}/reviews?{query}"


def api_get_with_retry(url: str, attempts: int = 3) -> dict[str, Any]:
    last_exc: Exception | None = None
    for attempt in range(1, attempts + 1):
        try:
            return request_json(url)
        except urllib.error.HTTPError as exc:
            if exc.code in (401, 403):
                raise SourceError(f"API 2ГИС отклонил ключ: HTTP {exc.code}") from exc
            if exc.code < 500:
                raise SourceError(f"API 2ГИС вернул HTTP {exc.code}") from exc
            last_exc = exc
        except (urllib.error.URLError, TimeoutError, SourceError) as exc:
            last_exc = exc
        if attempt < attempts:
            delay = 2 ** (attempt - 1)
            LOG.warning("Повтор %s/%s через %s с: %s", attempt, attempts, delay, last_exc)
            time.sleep(delay)
    raise SourceError(f"Не удалось получить данные API: {last_exc}")


def fetch_api_reviews(branch_id: str, api_key: str) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    reviews: list[dict[str, Any]] = []
    meta: dict[str, Any] = {}
    url = build_api_url(branch_id, api_key)
    seen_ids: set[str] = set()

    for page in range(1, MAX_PAGES + 1):
        LOG.info("API: страница %s", page)
        payload = api_get_with_retry(url)
        if page == 1:
            meta = payload.get("meta") or {}
            if meta.get("code") not in (None, 200):
                raise SourceError(f"API 2ГИС: {meta.get('message') or meta.get('code')}")
        page_reviews = payload.get("reviews") or []
        if not isinstance(page_reviews, list):
            raise SourceError("Поле reviews имеет неожиданный тип")
        for item in page_reviews:
            if isinstance(item, dict):
                rid = str(item.get("id", ""))
                if rid and rid not in seen_ids:
                    seen_ids.add(rid)
                    reviews.append(item)
        next_link = (payload.get("meta") or {}).get("next_link")
        if not next_link or not page_reviews:
            break
        if next_link.startswith("/"):
            next_link = API_HOST + next_link
        url = next_link
    else:
        LOG.warning("Достигнут предохранитель MAX_PAGES=%s", MAX_PAGES)

    if not meta:
        raise SourceError("API не вернул meta")
    return reviews, meta


def _find_review_lists(node: Any, depth: int = 0) -> Iterable[list[dict[str, Any]]]:
    """Ищет в JSON-state массивы, похожие на список отзывов 2ГИС."""
    if depth > 12 or node is None:
        return
    if isinstance(node, list):
        if node and all(isinstance(x, dict) for x in node):
            first = node[0]
            if {"id", "rating", "text"} <= set(first):
                yield node  # type: ignore[misc]
        for item in node:
            yield from _find_review_lists(item, depth + 1)
    elif isinstance(node, dict):
        for value in node.values():
            yield from _find_review_lists(value, depth + 1)


def _extract_balanced_json(html: str, marker: str) -> list[Any]:
    """Достаёт JSON-объекты после marker (window.__STATE__ = {...})."""
    result: list[Any] = []
    for match in re.finditer(re.escape(marker), html):
        start = html.find("{", match.end())
        if start < 0:
            continue
        depth = 0
        in_string = False
        escaped = False
        for pos in range(start, min(len(html), start + 8_000_000)):
            ch = html[pos]
            if in_string:
                if escaped:
                    escaped = False
                elif ch == "\\":
                    escaped = True
                elif ch == '"':
                    in_string = False
                continue
            if ch == '"':
                in_string = True
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    try:
                        result.append(json.loads(html[start : pos + 1]))
                    except json.JSONDecodeError:
                        pass
                    break
    return result


def fetch_html_reviews(branch_id: str) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Fallback: разбор HTML/JSON-state публичной страницы отзывов."""
    web_url = f"{WEB_HOST}/{CITY_SLUG}/firm/{branch_id}/tab/reviews"
    LOG.warning("Fallback на HTML-страницу: %s", web_url)
    try:
        raw = request_bytes(web_url, accept="text/html,application/xhtml+xml", timeout=40)
    except urllib.error.HTTPError as exc:
        raise SourceError(f"HTML-страница вернула HTTP {exc.code}") from exc
    except (urllib.error.URLError, TimeoutError) as exc:
        raise SourceError(f"HTML-страница недоступна: {exc}") from exc

    try:
        html = raw.decode("utf-8")
    except UnicodeDecodeError:
        html = raw.decode("cp1251", errors="replace")

    if "js-challenge" in html or "servicepipe" in html or "id_captcha_frame_div" in html:
        raise SourceError(
            "2ГИС вернул антибот-страницу вместо отзывов; "
            "HTML-fallback заблокирован, нужен рабочий API-ключ"
        )

    candidates: list[Any] = []
    next_data = re.search(
        r'<script[^>]+id=["\']__NEXT_DATA__["\'][^>]*>(.*?)</script>',
        html,
        re.S | re.I,
    )
    if next_data:
        try:
            candidates.append(json.loads(next_data.group(1)))
        except json.JSONDecodeError:
            pass
    candidates.extend(_extract_balanced_json(html, "window.__INITIAL_STATE__"))
    candidates.extend(_extract_balanced_json(html, "window.__PRELOADED_STATE__"))
    candidates.extend(_extract_balanced_json(html, "window.initialState"))

    reviews: list[dict[str, Any]] = []
    seen: set[str] = set()
    for candidate in candidates:
        for review_list in _find_review_lists(candidate):
            for item in review_list:
                rid = str(item.get("id", ""))
                if rid and rid not in seen:
                    seen.add(rid)
                    reviews.append(item)
            if reviews:
                break
        if reviews:
            break

    if not reviews:
        raise SourceError(
            "HTML-fallback не нашёл отзывы: 2ГИС отдаёт состояние через JS/антибот"
        )

    ratings = [float(r.get("rating") or 0) for r in reviews if r.get("rating")]
    meta = {
        "branch_rating": round(statistics.mean(ratings), 1) if ratings else None,
        "branch_reviews_count": len(reviews),
        "total_count": len(reviews),
        "code": 200,
        "providers": [],
    }
    return reviews, meta


def text_value(value: Any) -> str:
    if value is None:
        return ""
    return re.sub(r"\r\n?", "\n", str(value)).strip()


DUP_WORD_RE = re.compile(r"\b([А-Яа-яЁёA-Za-z]{4,})\1\b")


def clean_duplicates(text: str) -> str:
    """Склеенные подряд одинаковые слова («отловилисьотловились») → одно."""
    return DUP_WORD_RE.sub(r"\1", text)


def parse_iso_date(value: Any) -> str:
    if not value:
        return ""
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return dt.strftime("%d.%m.%Y")
    except ValueError:
        return ""


def avatar_url(user: dict[str, Any]) -> str | None:
    previews = user.get("photo_preview_urls") or {}
    if not isinstance(previews, dict):
        return None
    for size in ("64x64", "320x", "640x", "url"):
        url = previews.get(size)
        if isinstance(url, str) and url.startswith("http"):
            return url.replace("http://", "https://", 1)
    return None


def normalize_review(item: dict[str, Any]) -> dict[str, Any] | None:
    review_id = str(item.get("id", ""))
    if review_id in EXCLUDED_REVIEW_IDS:
        return None
    rating = item.get("rating")
    try:
        rating_int = int(rating)
    except (TypeError, ValueError):
        return None
    if rating_int not in (4, 5):
        return None
    text = text_value(item.get("text"))
    if not text:
        return None
    text = clean_duplicates(TEXT_FIXES.get(str(item.get("id")), text))
    if item.get("is_hidden") or item.get("hiding_reason"):
        return None

    user = item.get("user") or {}
    if not isinstance(user, dict):
        user = {}
    author = text_value(user.get("name")) or text_value(user.get("first_name")) or "Гость 2ГИС"

    answer = item.get("official_answer")
    answer_text = None
    if isinstance(answer, dict):
        answer_text = text_value(answer.get("text")) or None

    return {
        "id": str(item.get("id", "")),
        "pinned": str(item.get("id", "")) in PINNED_REVIEW_IDS,
        "author": author,
        "avatar": avatar_url(user),
        "rating": rating_int,
        "date": parse_iso_date(item.get("date_created") or item.get("date_edited")),
        "text": text,
        "official_answer": answer_text,
    }


def build_dataset(
    branch_id: str, reviews_raw: list[dict[str, Any]], meta: dict[str, Any]
) -> dict[str, Any]:
    normalized = [r for r in (normalize_review(x) for x in reviews_raw) if r]
    # Свежие сверху; при равной дате — по id.
    # Закреплённые — первыми, дальше свежие сверху.\n    normalized.sort(key=lambda x: (x.get("pinned", False), x["date"][6:10], x["date"][3:5], x["date"][0:2], x["id"]), reverse=True)

    # Счётчик в виджете — фактическое число отзывов в выдаче после фильтра
    # 4–5★ и ручных исключений. Рейтинг остаётся рейтингом карточки 2ГИС.
    total_count = len(normalized)

    rating = meta.get("branch_rating")
    try:
        rating = float(rating)
    except (TypeError, ValueError):
        vals = [x["rating"] for x in normalized]
        rating = round(statistics.mean(vals), 1) if vals else 0.0

    return {
        "rating": round(float(rating), 1),
        "total_count": total_count,
        "updated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "reviews": normalized,
    }


def write_atomic(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".reviews-", suffix=".json", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
        os.chmod(tmp_name, 0o644)
        os.replace(tmp_name, path)
    finally:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)


def resolve_branch_id(value: str) -> str:
    return BRANCH_ALIASES.get(value.strip(), value.strip())


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Сборщик отзывов 2ГИС")
    parser.add_argument(
        "--output",
        default=os.environ.get("REVIEWS_OUTPUT", str(Path(__file__).with_name("reviews.json"))),
        help="путь к reviews.json",
    )
    parser.add_argument(
        "--branch-id",
        default=os.environ.get("TWOGIS_BRANCH_ID", DEFAULT_BRANCH_ID),
        help="ID филиала 2ГИС",
    )
    parser.add_argument(
        "--api-key",
        default=os.environ.get("TWOGIS_API_KEY", DEFAULT_API_KEY),
        help="публичный web-ключ 2ГИС",
    )
    parser.add_argument("--verbose", action="store_true", help="подробный лог")
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        stream=sys.stderr,
    )

    branch_id = resolve_branch_id(args.branch_id)
    if branch_id != args.branch_id:
        LOG.info(
            "ID %s — это организация без карточки отзывов; использую филиал %s",
            args.branch_id,
            branch_id,
        )

    source = "api"
    try:
        raw_reviews, meta = fetch_api_reviews(branch_id, args.api_key)
        if int(meta.get("total_count") or 0) == 0:
            raise SourceError("API вернул 0 отзывов (проверьте ID филиала)")
    except SourceError as exc:
        LOG.warning("API недоступен: %s", exc)
        raw_reviews, meta = fetch_html_reviews(branch_id)
        source = "html-fallback"

    dataset = build_dataset(branch_id, raw_reviews, meta)
    if not dataset["reviews"]:
        raise SystemExit("Ошибка: после фильтра 4–5★ с текстом список пуст")

    output = Path(args.output)
    write_atomic(output, dataset)
    LOG.info(
        "Готово (%s): %s отзывов в JSON, счётчик виджета %s, рейтинг %.1f, файл %s",
        source,
        len(dataset["reviews"]),
        dataset["total_count"],
        dataset["rating"],
        output,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
