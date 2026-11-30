"""Справочник субъектов и федеральных округов. Совпадает с миграцией 002."""

from __future__ import annotations

from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

FEDERAL_DISTRICTS: dict[str, str] = {
    "Москва": "ЦФО",
    "Московская область": "ЦФО",
    "Санкт-Петербург": "СЗФО",
    "Калининградская область": "СЗФО",
    "Республика Татарстан": "ПФО",
    "Нижегородская область": "ПФО",
    "Свердловская область": "УФО",
    "Челябинская область": "УФО",
    "Новосибирская область": "СФО",
    "Красноярский край": "СФО",
    "Краснодарский край": "ЮФО",
    "Ростовская область": "ЮФО",
    "Приморский край": "ДФО",
    "Хабаровский край": "ДФО",
}

DISTRICT_TIMEZONES = {
    "ЦФО": "Europe/Moscow",
    "СЗФО": "Europe/Moscow",
    "ЮФО": "Europe/Moscow",
    "ПФО": "Europe/Moscow",
    "УФО": "Asia/Yekaterinburg",
    "СФО": "Asia/Novosibirsk",
    "ДФО": "Asia/Vladivostok",
}


def federal_district(region: str) -> str:
    return FEDERAL_DISTRICTS.get(region, "НЕ ОПРЕДЕЛЁН")


def timezone_for_region(region: str) -> str:
    return DISTRICT_TIMEZONES.get(federal_district(region), "Europe/Moscow")


def assert_timezone(name: str) -> str:
    try:
        ZoneInfo(name)
    except ZoneInfoNotFoundError as exc:
        raise ValueError(f"Неизвестный часовой пояс: {name}") from exc
    return name
