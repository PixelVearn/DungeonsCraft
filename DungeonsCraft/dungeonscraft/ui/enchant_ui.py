"""enchant_ui.py -- the Enchanting Table screen: turn a Book + ingredients into a spell tome."""
from __future__ import annotations

import pygame

from dungeonscraft.gameplay import magic

W, HEADER, ROW = 580, 56, 66


class EnchantUI:
    def __init__(self, gp):
        self.gp = gp
        self.open = False
        self._buttons: list = []          # (screen rect, tome)
        self._panel = pygame.Rect(0, 0, 0, 0)

    def reset(self) -> None:
        self.open = False
        self._buttons = []

    close = reset

    def open_table(self) -> None:
        gp = self.gp
        gp._close_inventory()
        gp.chest_open = gp.crafting_table_open = gp.anvil_open = gp.furnace_open = False
        self.open = True
        gp.sound.play_open_inventory()

    def _have(self, item: str) -> int:
        return self.gp.inv_system.count_item(item)

    def can_enchant(self, tome: str) -> bool:
        return all(self._have(i) >= n for i, n in magic.ingredients(tome).items())

    def enchant(self, tome: str) -> bool:
        if not self.can_enchant(tome):
            return False
        gp = self.gp
        for item, n in magic.ingredients(tome).items():
            gp.inv_system.remove_items_by_name(item, n)
        gp._anvil_return_item(tome, 1)      # own slot; dropped at your feet if the bag is full
        gp.sound.play_spell("enchant")
        return True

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
                for rect, tome in self._buttons:
                    if rect.collidepoint(event.pos):
                        self.enchant(tome)
            return True
        return event.type in (pygame.KEYUP, pygame.MOUSEBUTTONUP, pygame.MOUSEWHEEL, pygame.TEXTINPUT)

    def draw(self, screen, sw: int, sh: int) -> None:
        ui = self.gp.ui
        font = ui.font_small
        shade = pygame.Surface((sw, sh), pygame.SRCALPHA)
        shade.fill((0, 0, 0, 150))
        screen.blit(shade, (0, 0))
        panel = self._panel = pygame.Rect(0, 0, W, HEADER + ROW * len(magic.SPELLS) + 10)
        panel.center = (sw // 2, sh // 2)
        pygame.draw.rect(screen, (30, 20, 46), panel, border_radius=8)
        pygame.draw.rect(screen, (122, 70, 176), panel, 3, border_radius=8)

        def text(value, pos, colour=(235, 230, 255)):
            img = font.render(value, True, colour)
            screen.blit(img, pos)
            return img.get_width()

        screen.blit(ui._get_item_image("enchanting_table"), (panel.x + 14, panel.y + 10))
        text("Enchanting Table", (panel.x + 66, panel.y + 12))
        text("Esc / E to close", (panel.x + 66, panel.y + 30), (160, 150, 185))

        self._buttons = []
        mouse = pygame.mouse.get_pos()
        for i, (tome, spec) in enumerate(magic.SPELLS.items()):
            name, level, energy, _cd, uses = spec[:5]
            row = pygame.Rect(panel.x + 10, panel.y + HEADER + i * ROW, W - 20, ROW - 6)
            pygame.draw.rect(screen, (46, 32, 68), row, border_radius=6)
            screen.blit(ui._get_item_image(tome), (row.x + 10, row.y + 10))
            text(name, (row.x + 66, row.y + 8), spec[6])
            text(f"Lv {level}  |  {energy} energy  |  {uses} casts", (row.x + 200, row.y + 8), (170, 160, 200))
            x = row.x + 66
            for item, n in magic.ingredients(tome).items():
                icon = pygame.transform.scale(ui._get_item_image(item), (24, 24))
                screen.blit(icon, (x, row.y + 29))
                have = self._have(item)
                x += 28 + text(f"{min(have, n)}/{n}", (x + 27, row.y + 34),
                               (130, 230, 130) if have >= n else (235, 110, 110)) + 18
            ok = self.can_enchant(tome)
            button = pygame.Rect(row.right - 104, row.y + 15, 94, 30)
            colour = ((146, 92, 204) if button.collidepoint(mouse) else (110, 62, 160)) if ok else (64, 56, 76)
            pygame.draw.rect(screen, colour, button, border_radius=5)
            label = font.render("Enchant", True, (255, 255, 255) if ok else (130, 122, 145))
            screen.blit(label, label.get_rect(center=button.center))
            self._buttons.append((button, tome))
