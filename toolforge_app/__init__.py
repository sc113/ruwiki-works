"""Общая инфраструктура Ruwiki Works."""

from pathlib import Path

# Сохранить импорты toolforge_app и команды фоновых заданий при разделении каталогов.
_root = Path(__file__).resolve().parent.parent
__path__.append(str(_root / "bot-works"))
__path__.append(str(_root / "rules-map"))
