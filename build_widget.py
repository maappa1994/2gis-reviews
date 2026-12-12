#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Собирает единый output_widget.html из шаблона и reviews.json."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

DATA_URL = "https://inyakutia-2gis-reviews-inyakutia.msk1.amvera.tech/reviews.json"
DATA_URL_FALLBACK = "https://raw.githubusercontent.com/maappa1994/2gis-reviews/main/reviews.json"
HERE = Path(__file__).resolve().parent


def js_json(value: object) -> str:
    text = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    # Безопасная вставка JSON внутрь <script>.
    return (
        text.replace("</", "<\\/")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--data", default=str(HERE / "reviews.json"))
    parser.add_argument("--template", default=str(HERE / "widget_template.html"))
    parser.add_argument("--output", default=str(HERE / "output_widget.html"))
    parser.add_argument("--fallback-count", type=int, default=12)
    parser.add_argument("--data-url", default=DATA_URL)
    parser.add_argument("--data-url-fallback", default=DATA_URL_FALLBACK)
    args = parser.parse_args()

    dataset = json.loads(Path(args.data).read_text(encoding="utf-8"))
    fallback = dict(dataset)
    fallback["reviews"] = (dataset.get("reviews") or [])[: max(1, args.fallback_count)]

    template = Path(args.template).read_text(encoding="utf-8")
    html = (
        template.replace("__DATA_URL__", args.data_url)
        .replace("__DATA_URL_FALLBACK__", args.data_url_fallback)
        .replace("__FALLBACK_DATA__", js_json(fallback))
    )
    Path(args.output).write_text(html, encoding="utf-8")
    print(f"OK: {args.output} ({len(html):,} chars), fallback={len(fallback['reviews'])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
