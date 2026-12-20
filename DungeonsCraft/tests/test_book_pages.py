"""Book editor: the Add Page button costs 1 paper per page actually added."""
import types

import pygame
import pytest

from dungeonscraft.gameplay import books
from dungeonscraft.ui.book_ui import BookUI


class _Inv:
    def __init__(self, paper: int):
        self.paper = paper

    def count_item(self, name: str) -> int:
        return self.paper if name == "paper" else 0

    def remove_items_by_name(self, name: str, count: int) -> int:
        take = min(count, self.paper) if name == "paper" else 0
        self.paper -= take
        return take

    def add_item(self, name: str, count: int) -> int:
        if name == "paper":
            self.paper += count
        return 0


class _Panel:
    def __init__(self, paper: int):
        self.inv_system = _Inv(paper)
        self.settings = types.SimpleNamespace(player_name="Tester")
        self._selected_slot = 0
        self.sound = None
        self.screen = pygame.display.get_surface()
        self.ui = types.SimpleNamespace(font=pygame.font.Font(None, 18),
                                        font_small=pygame.font.Font(None, 14))

    def _close_inventory(self):
        pass

    def _add_item(self, *a):
        return 0

    def _toss_item_in_front(self, *a):
        pass


@pytest.fixture(autouse=True)
def _clean_books():
    books.clear()
    yield
    books.clear()


def test_add_page_button_takes_one_paper_and_appends_exactly_one_page():
    gp = _Panel(paper=2)
    name = books.create(["hello"])
    ui = BookUI(gp)
    ui.open_edit(name)

    lay = ui._layout(*gp.screen.get_size())
    ui._on_click(lay["buttons"]["add_page"].center)

    assert ui.pages == ["hello", ""]
    assert ui.page == 1
    assert gp.inv_system.paper == 1
    assert books.get(name)["pages"] == ["hello"]      # saved only on Done

    ui._type("world")
    ui._commit()
    assert gp.inv_system.paper == 1
    assert books.get(name)["pages"] == ["hello", "world"]


def test_add_page_without_paper_adds_nothing_and_warns():
    gp = _Panel(paper=0)
    name = books.create(["hello"])
    ui = BookUI(gp)
    ui.open_edit(name)

    lay = ui._layout(*gp.screen.get_size())
    ui._on_click(lay["buttons"]["add_page"].center)

    assert ui.pages == ["hello"]
    assert ui._notice_until > 0
    assert gp.inv_system.paper == 0


def test_flip_arrows_never_create_hidden_blank_pages_or_take_paper():
    gp = _Panel(paper=3)
    name = books.create(["hello"])
    ui = BookUI(gp)
    ui.open_edit(name)

    assert not ui._has_next()
    ui._flip(1)
    assert ui.pages == ["hello"]
    assert ui.page == 0
    assert gp.inv_system.paper == 3


def test_blank_added_page_is_kept_on_done():
    gp = _Panel(paper=2)
    name = books.create(["hello"])
    ui = BookUI(gp)
    ui.open_edit(name)
    ui._add_page()
    assert gp.inv_system.paper == 1

    ui._commit()                                      # blank page stays; paper is not refunded
    assert gp.inv_system.paper == 1
    assert books.get(name)["pages"] == ["hello", ""]


def test_old_ways_never_create_pages_or_take_paper():
    gp = _Panel(paper=3)
    name = books.create(["hello"])
    ui = BookUI(gp)
    ui.open_edit(name)

    # typing past a full page just warns; it must not insert a page or spend paper
    ui._fits = lambda _text: False
    ui._type("x")
    assert ui.pages == ["hello"] and ui.page == 0 and gp.inv_system.paper == 3
    assert ui._notice_text

    # clicking the blank right-hand page also must not create a page
    lay = ui._layout(*gp.screen.get_size())
    ui._on_click(lay["right"].center)
    assert ui.pages == ["hello"] and ui.page == 0 and gp.inv_system.paper == 3


def test_deleting_added_page_refunds_paper():
    gp = _Panel(paper=2)
    name = books.create(["hello"])
    ui = BookUI(gp)
    ui.open_edit(name)
    ui._add_page()
    assert ui.page == 1 and gp.inv_system.paper == 1

    ui._backspace()
    assert ui.pages == ["hello"]
    assert gp.inv_system.paper == 2
