"""clipboard.py -- Ctrl+V (Cmd+V, Shift+Insert) for the game's own text fields."""
from __future__ import annotations

import pygame


def is_paste(event) -> bool:
    if event.type != pygame.KEYDOWN:
        return False
    mod = getattr(event, "mod", 0)
    if event.key == pygame.K_INSERT:
        return bool(mod & pygame.KMOD_SHIFT)
    # not with Alt: AltGr reads as Ctrl+Alt on Windows and types real characters
    return (event.key == pygame.K_v and bool(mod & (pygame.KMOD_CTRL | pygame.KMOD_META))
            and not mod & pygame.KMOD_ALT)


def get_text() -> str:
    """The clipboard as text with "\\n" line ends, or "" (never raises)."""
    try:
        if hasattr(pygame.scrap, "get_text"):            # pygame-ce
            text = pygame.scrap.get_text()
        else:                                            # classic pygame
            pygame.scrap.init()
            raw = pygame.scrap.get(pygame.SCRAP_TEXT) or b""
            text = raw.decode("utf-8", "ignore")
    except Exception:
        return ""
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\t", " ")
    return "".join(c for c in text if c == "\n" or c.isprintable())


def get_line() -> str:
    """The clipboard squeezed onto one line, for single-line fields."""
    return " ".join(part.strip() for part in get_text().split("\n") if part.strip())
