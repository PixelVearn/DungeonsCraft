from pathlib import Path
from dungeonscraft.paths import ROOT, ASSETS_DIR
import sys
import pygame

from dungeonscraft.game.game_panel        import GamePanel
from dungeonscraft.ui.menu              import Menu
from dungeonscraft.game.save_manager      import SaveManager
from dungeonscraft.core.settings_manager  import SettingsManager

PROJECT_DIR = ROOT


def main():
    pygame.init()
    pygame.mixer.init()

    # Window/taskbar icon -- separate from the .exe's own icon (set via PyInstaller's
    # --icon flag): pygame always shows its own default icon unless told otherwise, so
    # this has to be set explicitly, before set_mode() so it's in place when the window
    # first appears.
    try:
        pygame.display.set_icon(pygame.image.load(str(ASSETS_DIR / "icon_player.png")))
    except (pygame.error, FileNotFoundError):
        pass

    settings    = SettingsManager(PROJECT_DIR)
    save_mgr    = SaveManager(PROJECT_DIR)

    # Apply fullscreen preference on startup
    base_tile   = 16
    scale       = settings.display_scale
    tile_size   = base_tile * scale
    sw          = tile_size * 20
    sh          = tile_size * 14

    if settings.fullscreen:
        # (0, 0) = let pygame/OS use the full native resolution
        screen = pygame.display.set_mode((0, 0), pygame.FULLSCREEN)
    else:
        screen = pygame.display.set_mode((sw, sh))
    pygame.display.set_caption("DungeonsCraft")

    clock  = pygame.time.Clock()
    # Build game panel first so we can pass its sound manager to Menu
    gp = GamePanel(PROJECT_DIR, screen=screen, settings=settings,
                   save_manager=save_mgr, clock=clock)
    menu   = Menu(screen, save_mgr, settings, PROJECT_DIR / "assets" / "sound", clock,
                  sound_manager=gp.sound,
                  input_manager=gp.input_manager)
    # Attach game_panel to save_manager so atexit can flush live position
    save_mgr.attach(gp)

    while True:
        # ── Main menu ────────────────────────────────────────────────
        result = menu.run_main_menu()

        # The Settings screen (reachable from here) can change display
        # scale — apply it to the live, never-recreated GamePanel now,
        # regardless of which main-menu action was ultimately chosen.
        if settings.display_scale != gp.display_scale:
            gp.apply_display_scale(settings.display_scale)
            menu.set_input_manager(gp.input_manager)   # apply_display_scale swapped in a new one

        if result["action"] == "quit":
            break

        elif result["action"] == "new_game":
            if not menu.ask_keyboard_layout():
                continue                      # Esc: back to the menu, nothing created or erased
            # create_world() ends the previous session, builds the world (wiping every trace of the
            # old one), erases the slot's old files, activates the slot and writes the first save.
            if not save_mgr.create_world(result["slot"], gp,
                                         name=result.get("world_name", ""),
                                         seed=result.get("seed")):
                menu.show_message("Could not create the world",
                                  [save_mgr.last_error or "Unknown error."])
                continue

        elif result["action"] == "load_autosave":
            # Legacy: an old shared autosave.json with no numbered slot behind it.  Adopt it into a
            # FREE slot (never overwrite one) and carry on from there.
            slot = save_mgr.first_free_slot()
            if slot is None:
                menu.show_message("No free slot",
                                  ["Delete a world first, then Continue to adopt the old autosave."])
                continue
            if not save_mgr.load_autosave(gp):
                menu.show_message("Could not load the autosave", [save_mgr.last_error or "Unknown error."])
                continue
            gp._world_name = gp._world_name or f"World {slot + 1}"
            save_mgr.save(slot, gp)             # also makes it the active slot
            gp._current_slot = slot

        elif result["action"] == "load_game":
            if not save_mgr.load(result["slot"], gp):
                # The save file is left exactly as it was: never turn a failed load into a new game.
                menu.show_message("Could not load the world",
                                  [save_mgr.last_error or "Unknown error.",
                                   "The save file was not changed. Open Worlds to restore or delete it."])
                continue
            if save_mgr.last_notice:
                menu.show_message("Heads up", [save_mgr.last_notice])
        else:
            continue

        # ── Start music for the correct zone, then run ──────────────
        # (menu.stop_music() killed it; restart here based on saved depth)
        depth = getattr(gp.world_state, "player_depth", 0) if hasattr(gp, "world_state") else 0
        if depth == 0:
            gp.sound.play_music()
        else:
            gp.sound.play_cave_music()

        active_slot = save_mgr.active_slot()
        loop_result = gp.run(menu=menu, current_slot=active_slot if active_slot is not None else 0)

        # Back at the main menu (or quitting): no slot is active any more, so nothing
        # (autosave timer, exit handler) can write this world into a slot by accident.
        save_mgr.end_session()

        if loop_result == "quit":
            break
        # loop_result == "main_menu" → loop back to main menu

    pygame.quit()
    sys.exit()