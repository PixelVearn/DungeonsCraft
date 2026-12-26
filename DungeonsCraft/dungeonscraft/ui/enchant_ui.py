"""enchant_ui.py -- the Enchanting Table: pick a spell family, then enchant (I) or upgrade (II, III)."""
from __future__ import annotations

import math

import pygame

from dungeonscraft.gameplay import magic

W, H = 600, 428
GOLD, TEXT, DIM = (255, 214, 90), (240, 232, 214), (158, 142, 122)
GOOD, BAD = (130, 220, 120), (230, 110, 100)


class EnchantUI:
    def __init__(self, gp):
        self.gp = gp
        self.open = False
        self.family = "fire_tome"
        self.level = 1
        self._hits: list = []             # (screen rect, action)
        self._panel = pygame.Rect(0, 0, 0, 0)
        self._flash_until = 0

    def reset(self) -> None:
        self.open = False
        self._hits = []
        self._flash_until = 0

    close = reset

    def open_table(self) -> None:
        gp = self.gp
        gp._close_inventory()
        gp.chest_open = gp.crafting_table_open = gp.anvil_open = gp.furnace_open = False
        self.open = True
        self.select(self.family)
        gp.sound.play_open_inventory()

    def _have(self, item: str) -> int:
        off = 1 if self.gp.equipped.get("offhand") == item else 0
        return self.gp.inv_system.count_item(item) + off

    def owned(self, family: str) -> int:
        """Highest book level of this family the player carries (0 = none)."""
        return max((n for n in (1, 2, 3) if self._have(magic.tome_id(family, n))), default=0)

    def select(self, family: str) -> None:
        self.family = family
        self.level = min(3, self.owned(family) + 1)

    def can_enchant(self, tome: str) -> bool:
        return all(self._have(i) >= n for i, n in magic.ingredients(tome).items())

    def enchant(self, tome: str) -> bool:
        if not self.can_enchant(tome):
            return False
        gp = self.gp
        spec, family = magic.SPELLS[tome], magic.family_of(tome)
        previous = magic.tome_id(family, spec.level - 1) if spec.level > 1 else None
        for item, n in magic.ingredients(tome).items():
            if item != previous:
                gp.inv_system.remove_items_by_name(item, n)
        if previous is None:
            gp._anvil_return_item(tome, 1)
        else:
            self._upgrade_in_place(previous, tome)
        gp.sound.play_spell("enchant")
        self._flash_until = pygame.time.get_ticks() + 700
        self.select(family)
        return True

    def _upgrade_in_place(self, old: str, new: str) -> None:
        """The book keeps its slot (held first) and comes out fully repaired."""
        gp = self.gp
        slots = gp._slots
        order = [gp._selected_slot, *range(len(slots))]
        for i in order:
            if slots[i] and slots[i][0] == old:
                slots[i] = (new, 1)
                gp._tool_uses_remaining.pop(i, None)
                return
        gp._armor_equipped_uses_remaining.pop("offhand", None)
        gp.equipped["offhand"] = new

    def handle_event(self, event) -> bool:
        """True when the event was used here (the game must not see it)."""
        if event.type == pygame.KEYDOWN:
            if event.key in (pygame.K_ESCAPE, pygame.K_e):
                self.close()
            return True
        if event.type == pygame.MOUSEBUTTONDOWN:
            if event.button == 1:
                if not self._panel.collidepoint(event.pos):
                    self.close()
                for rect, action in list(self._hits):
                    if rect.collidepoint(event.pos):
                        action()
            return True
        return event.type in (pygame.KEYUP, pygame.MOUSEBUTTONUP, pygame.MOUSEWHEEL, pygame.TEXTINPUT)

    # ── drawing ─────────────────────────────────────────────────────
    def draw(self, screen, sw: int, sh: int) -> None:
        ui, font = self.gp.ui, self.gp.ui.font_small
        shade = pygame.Surface((sw, sh), pygame.SRCALPHA)
        shade.fill((0, 0, 0, 140))
        screen.blit(shade, (0, 0))
        panel = self._panel = pygame.Rect(0, 0, W, H)
        panel.center = (sw // 2, sh // 2)
        mouse = pygame.mouse.get_pos()
        self._hits = []

        def box(rect, fill, edge, width=2):
            pygame.draw.rect(screen, fill, rect)
            pygame.draw.rect(screen, edge, rect, width)

        def text(value, x, y, colour=TEXT, centre=False):
            img = font.render(value, True, colour)
            screen.blit(img, img.get_rect(midtop=(x, y)) if centre else (x, y))

        def icon(name, centre, size):
            img = pygame.transform.scale(ui._get_item_image(name), (size, size))
            screen.blit(img, img.get_rect(center=centre))

        box(panel, (43, 30, 22), (14, 8, 5), 4)
        pygame.draw.rect(screen, (122, 86, 52), panel.inflate(-10, -10), 2)
        colour = magic.FAMILIES[self.family][2]
        text("ENCHANTING TABLE", panel.centerx, panel.y + 14, GOLD, True)

        for i, family in enumerate(magic.FAMILIES):          # family tabs
            tab = pygame.Rect(panel.centerx - (len(magic.FAMILIES) * 68 - 10) // 2 + i * 68, panel.y + 40, 58, 58)
            on = family == self.family
            box(tab, (90, 63, 40) if on or tab.collidepoint(mouse) else (60, 42, 29),
                GOLD if on else (20, 12, 8))
            icon(magic.tome_id(family, max(1, self.owned(family))), tab.center, 40)
            self._hits.append((tab, lambda f=family: self.select(f)))

        text(magic.FAMILIES[self.family][0], panel.centerx, panel.y + 108, colour, True)

        owned = self.owned(self.family)
        for n in (1, 2, 3):                                  # the three levels
            tome = magic.tome_id(self.family, n)
            spec = magic.SPELLS[tome]
            card = pygame.Rect(panel.x + 20 + (n - 1) * 190, panel.y + 132, 180, 158)
            box(card, (70, 50, 34) if n == self.level else (54, 38, 27),
                GOLD if n == self.level else (20, 12, 8))
            icon(tome, (card.centerx, card.y + 32), 48)
            text(f"Level {magic.NUMERALS[n - 1]}" + ("  (owned)" if n == owned else ""),
                 card.centerx, card.y + 62, GOOD if n == owned else TEXT, True)
            words, lines = magic.ABILITIES[spec.kind][n - 1].split(), [""]
            for word in words:
                trial = f"{lines[-1]} {word}".strip()
                if font.size(trial)[0] > card.w - 14:
                    lines.append(word)
                else:
                    lines[-1] = trial
            for row, line in enumerate(lines[:2]):
                text(line, card.centerx, card.y + 82 + row * 16, colour, True)
            power = "" if spec.kind == "shadow" else f"{'Heal' if spec.kind == 'heal' else 'Damage'} {spec.power}   "
            text(f"{power}Energy {spec.energy:g}", card.centerx, card.y + 118, DIM, True)
            text(f"{spec.uses} casts", card.centerx, card.y + 136, DIM, True)
            self._hits.append((card, lambda lv=n: setattr(self, "level", lv)))

        tome = magic.tome_id(self.family, self.level)
        done_already = self.level == owned                   # nothing to pay for a book you hold
        need = {} if done_already else magic.ingredients(tome)
        start = panel.centerx - (len(need) * 70) // 2
        for i, (item, n) in enumerate(need.items()):         # what it costs
            slot = pygame.Rect(start + i * 70 + 8, panel.y + 302, 54, 54)
            have = self._have(item)
            box(slot, (30, 21, 15), GOOD if have >= n else BAD)
            icon(item, (slot.centerx, slot.centery - 5), 34)
            text(f"{min(have, n)}/{n}", slot.centerx, slot.bottom - 17, GOOD if have >= n else BAD, True)

        ok = not done_already and self.can_enchant(tome)
        button = pygame.Rect(panel.centerx - 90, panel.y + 370, 180, 40)
        box(button, ((176, 122, 66) if button.collidepoint(mouse) else (138, 94, 52)) if ok else (72, 60, 50),
            GOLD if ok else (20, 12, 8))
        label = ("MAX LEVEL" if self.level == 3 else "OWNED") if done_already else "ENCHANT" if self.level == 1 else f"UPGRADE TO {magic.NUMERALS[self.level - 1]}"
        text(label, button.centerx, button.centery - font.get_height() // 2, TEXT if ok else DIM, True)
        if ok:
            self._hits.append((button, lambda: self.enchant(tome)))

        left = self._flash_until - pygame.time.get_ticks()
        if left > 0:                                         # rune circle + burst over the new book
            t = 1 - left / 700
            done = self.level - 1 if self.owned(self.family) < 3 else 3
            at = pygame.Vector2(panel.x + 110 + (done - 1) * 190, panel.y + 164)
            for i in range(12):
                arm = pygame.Vector2(1, 0).rotate(i * 30 + t * 200)
                pygame.draw.line(screen, colour, at + arm * (20 + 50 * t), at + arm * (30 + 70 * t), 3)
            pygame.draw.circle(screen, GOLD, at, 30 + 30 * math.sin(t * math.pi), 2)