"""Личные метки пилотов в лаунчере и стендинге."""

PRESETS = {
    "friend": ("Друг", "Friend", "♥", "#4ade80"),
    "team": ("Команда", "Team", "⚑", "#60a5fa"),
    "rival": ("Соперник", "Rival", "⚔", "#c084fc"),
    "dangerous": ("Опасный", "Dangerous", "⚠", "#fbbf24"),
    "cheater": ("Читер", "Cheater", "⊘", "#f87171"),
    "clean": ("Чистый", "Clean", "✓", "#4ade80"),
    "ace": ("Котлета", "Ace", "★", "#fbbf24"),
}


def driver_identity(driver, account=""):
    name = " ".join(driver.split()) if isinstance(driver, str) else ""
    if not name:
        return "", ""
    account = str(account or "").strip()
    key = "id:" + account if account.isdecimal() and int(account) > 0 else "name:" + name.casefold()
    return key, name


def tag_kind(entry):
    kind = entry.get("kind")
    if isinstance(kind, str) and (kind in PRESETS or kind == "custom"):
        return kind
    tag = entry.get("tag", "").strip().casefold()
    return next((key for key, (ru, en, _, _) in PRESETS.items() if tag in (ru.casefold(), en.casefold())), "custom")


def tag_badge(tag, kind):
    if kind in PRESETS:
        _, _, glyph, color = PRESETS[kind]
        return glyph, color
    return tag, None
