from pathlib import Path
from dungeonscraft.paths import ROOT
import sys
import pygame

from dungeonscraft.game.game_panel        import GamePanel
from dungeonscraft.rendering.lighting          import DayNightClock
from dungeonscraft.ui.menu              import Menu
from dungeonscraft.game.save_manager      import SaveManager
from dungeonscraft.core.settings_manager  import SettingsManager

PROJECT_DIR = ROOT


def main():
    pygame.init()
    pygame.mixer.init()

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

        if result["action"] == "quit":
            break

        elif result["action"] == "new_game":
            slot = result["slot"]
            seed = result["seed"]   # None = random
            gp.new_seed_restart(seed=seed)
            gp._playtime   = DayNightClock.START_TIME
            gp._real_playtime = 0.0
            gp._world_name = result.get("world_name", f"World {slot+1}")
            # This slot is now the active session — autosave/manual-save
            # both target it from here on, and Continue will resume it.
            save_mgr.set_active_slot(slot)

        elif result["action"] == "load_autosave":
            # Legacy fallback only — normal Continue now goes through
            # load_game below via save_mgr.resolve_continue_slot().
            # Reached only if an old shared autosave.json still exists
            # with no numbered slot to point at (migration didn't run).
            slot = None
            ok = save_mgr.load_autosave(gp)
            if not ok:
                gp.new_seed_restart()
                gp._playtime = DayNightClock.START_TIME
                gp._real_playtime = 0.0
                slot = 0
                save_mgr.set_active_slot(slot)
            result["slot"] = slot if slot is not None else save_mgr.active_slot()

        elif result["action"] == "load_game":
            slot = result["slot"]
            ok   = save_mgr.load(slot, gp)  # load() already calls set_active_slot() on success
            if not ok:
                # Save was corrupt — fall back to new game, still in this slot
                gp.new_seed_restart()
                gp._playtime = DayNightClock.START_TIME
                gp._real_playtime = 0.0
                save_mgr.set_active_slot(slot)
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

        if loop_result == "quit":
            break
        # loop_result == "main_menu" → loop back to main menu

    pygame.quit()
    sys.exit()
