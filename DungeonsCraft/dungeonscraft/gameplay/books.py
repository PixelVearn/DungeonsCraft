"""
books.py
--------
Written books, Minecraft-style.

The inventory only knows "item name + count", so a book that carries its own
text cannot be a plain stackable item. Instead every written book is a UNIQUE
item named ``written_book_<id>`` (never stacks) and its text lives here, in a
small registry keyed by that id. The registry is saved with the world (see
save_manager.py, key "written_books").

Life of a book
    1. A plain ``book`` (3 paper + 1 leather) is right-clicked on a LECTERN.
       The book editor opens (ui/book_ui.py).
    2. "Done" turns it into an *unsigned* written book (a draft). It can be
       re-opened and edited, but only at a lectern.
    3. "Sign" asks for a title, then locks the book for good.
    4. A written book (signed or not) can be READ anywhere: just right-click
       while holding it. No lectern needed.

This module has no imports on purpose, so crafting.py / ui.py can use it
without any risk of circular imports.
"""
from __future__ import annotations

PREFIX = "written_book_"

# Limits (the editor enforces them; they are generous compared to a sign).
PAGE_LINES = 10          # wrapped text lines that fit on one page
MAX_PAGES = 50
MAX_TITLE = 16
DEFAULT_AUTHOR = "Adventurer"

# id -> {"title": str, "author": str, "pages": [str, ...], "signed": bool}
REGISTRY: dict[int, dict] = {}
_next_id: int = 1


# ── item-name helpers ────────────────────────────────────────────────────────

def is_book(name) -> bool:
    """True for a ``written_book_<id>`` item name (signed or not)."""
    return isinstance(name, str) and name.startswith(PREFIX) and book_id(name) is not None


def book_id(name) -> int | None:
    if not isinstance(name, str) or not name.startswith(PREFIX):
        return None
    tail = name[len(PREFIX):]
    return int(tail) if tail.isdigit() else None


def item_name(bid: int) -> str:
    return f"{PREFIX}{bid}"


def get(name) -> dict | None:
    """The registry entry behind an item name, or None."""
    bid = book_id(name)
    return REGISTRY.get(bid) if bid is not None else None


def is_signed(name) -> bool:
    b = get(name)
    return bool(b and b.get("signed"))


# ── display text (used by the tooltip / held-item hint in ui.py) ─────────────

def display_name(name: str) -> str:
    b = get(name)
    if b is None:
        return "Written Book"
    if b.get("signed"):
        return b.get("title") or "Written Book"
    return "Unsigned Book"


def use_hint(name: str) -> str:
    if is_signed(name):
        return "RMB: Read"
    return "RMB: Read  |  RMB on a lectern: Write"


# ── creating / updating ──────────────────────────────────────────────────────

def clean_pages(pages) -> list[str]:
    out = [str(p).rstrip() for p in (pages or [])]
    while len(out) > 1 and not out[-1].strip():      # drop empty trailing pages
        out.pop()
    return out or [""]


def create(pages, signed: bool = False, title: str = "", author: str = DEFAULT_AUTHOR) -> str:
    """Register a new book and return its unique item name."""
    global _next_id
    bid = _next_id
    _next_id += 1
    REGISTRY[bid] = {
        "title": title[:MAX_TITLE] if signed else "",
        "author": author,
        "pages": clean_pages(pages),
        "signed": bool(signed),
    }
    return item_name(bid)


def update(name: str, pages, signed: bool | None = None, title: str | None = None,
           author: str | None = None) -> bool:
    """Rewrite an existing book. A signed book can never be changed again."""
    b = get(name)
    if b is None or b.get("signed"):
        return False
    b["pages"] = clean_pages(pages)
    if signed:
        b["signed"] = True
        b["title"] = (title or "").strip()[:MAX_TITLE]
        if author:
            b["author"] = author
    return True


# ── save / load / reset ──────────────────────────────────────────────────────

def clear() -> None:
    """Forget every book (new game / before loading a save)."""
    global _next_id
    REGISTRY.clear()
    _next_id = 1


def serialize() -> dict:
    return {
        "next_id": _next_id,
        "books": {str(bid): dict(b) for bid, b in REGISTRY.items()},
    }


def load(data) -> None:
    """Replace the registry with saved data. Missing/garbled data = no books."""
    global _next_id
    clear()
    if not isinstance(data, dict):
        return
    for key, b in (data.get("books") or {}).items():
        try:
            bid = int(key)
            REGISTRY[bid] = {
                "title": str(b.get("title", ""))[:MAX_TITLE],
                "author": str(b.get("author", DEFAULT_AUTHOR)),
                "pages": clean_pages(b.get("pages")),
                "signed": bool(b.get("signed", False)),
            }
        except (ValueError, AttributeError, TypeError):
            continue
    try:
        _next_id = max(int(data.get("next_id", 1)), (max(REGISTRY) + 1) if REGISTRY else 1)
    except (ValueError, TypeError):
        _next_id = (max(REGISTRY) + 1) if REGISTRY else 1
