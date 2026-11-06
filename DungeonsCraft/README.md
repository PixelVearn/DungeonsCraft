# DungeonsCraft

A 2D dungeon crawler game built with Pygame featuring procedural world generation.

## Features

- **Player**: Move with WASD or arrow keys, attack with Space, interact with X
- **Monsters**: three kinds, all using A* pathfinding, each with its own walk, attack and death animations
  - **Slime** - hurts you just by touching you
  - **Undead** - always hostile; fights with a telegraphed weapon swing, lines itself up with you before striking and fans out around you in a group
  - **Elf** - peaceful (like a Minecraft piglin) until you hit one; then it fights back and every elf that can see it get hurt joins in
- **Anvil**: crafts iron/gold tools and armor, and **repairs** them like Minecraft's anvil - put a damaged iron/gold tool or armor piece in the grid with its ingots (iron gear takes iron ingots, gold gear takes gold ingots; each ingot restores 1/4 of the item's durability and only the ingots actually needed are used), or put two of the same item together to merge their durability (+12% bonus)
- **Procedural Generation**: Zone-based outdoor map generation with seeded RNG for reproducible worlds
- **Biomes**: Open fields, dense forests, water bodies, and rocky terrain
- **Maps**: Outdoor world, house interior, and cave dungeon
- **Inventory**: Collect coins, keys, and potions; use potions with 1
- **Victory**: Find the Blue Heart in the cave to win
- **Lava**: Minecraft-style lava (see [Lava](#lava) below)

## Requirements

- Python 3.10+
- pygame-ce >= 2.5.0
- python-docx >= 1.1.0 (for generating the code rapport)

## Installation

```bash
pip install -r requirements.txt
```

## How to Run

```bash
python main.py
```

## Controls

| Key | Action |
|-----|--------|
| WASD / Arrows | Move |
| Shift | Run |
| Space | Attack |
| X | Interact (chest, door, house) |
| E | Inventory |
| 1 | Use potion |
| P | Pause |
| R | Restart (after game over / victory) |
| ESC | Quit |

## Lava

Lava follows Minecraft's rules, flattened to 2D (all of it lives in `dungeonscraft/liquids/lava.py`):

- **Where it is**: in dungeons (more and bigger pools on Level 2 than Level 1) and, rarely, in desert chunks of the overworld. Never in villages or near the spawn.
- **Flow**: a lava source flows into dug holes, slowly (one tile per 1.5 s) and at most 3 tiles. There is no infinite lava.
- **Water + lava**: water on a lava source makes **obsidian** (needs an iron pickaxe to mine); water on flowing lava makes cobblestone.
- **Danger**: lava hurts every 0.5 s, slows you down and sets you on fire (water puts you out). Items dropped into it burn up. Mobs path around it. It sets nearby trees, doors, fences and plants on fire (never chests).
- **Buckets**: an empty bucket scoops a lava source; a lava bucket pours into a hole.
- **Fire Resistance**: brew a potion from obsidian in the cauldron to become immune.
- **Light and sound**: lava glows orange (light level 15) and stops monsters spawning beside it. A bubbling loop gets louder as you approach.
- Tuning numbers (damage, speed, burn time) are constants at the top of `lava.py`; how common pools are is set at the top of `worldgen/lava_gen.py`.

## Project Structure

```
DungeonsCraft/
├── main.py                  Launcher (python main.py)
├── assets/                  Read-only game data: tiles, sound, animation, monster, animal, npc,
│                            player, objects, font
├── saves/                   Runtime data: save slots, settings.json, maps/seed.txt
├── tests/                   pytest suite (lava rules, world generation, full-game boot)
├── tools/                   make_lava_sounds.py (regenerates the lava sound effects)
└── dungeonscraft/           The game, as a package
    ├── app.py               Menu -> game session loop (what main.py runs)
    ├── paths.py             ROOT / ASSETS_DIR / SAVES_DIR: the only place that knows where files live
    ├── core/                camera, fonts, image_loader, input_manager, key_handler, settings_manager
    ├── audio/               sound_manager (music, effects, positional sound, fire + lava ambience)
    ├── game/                game_panel (the main loop and most game logic), save_manager
    ├── worldgen/            seed_generator, seed_manager, map_generator (overworld), dungeon_generator,
    │                        village_generator, world_generator, lava_gen, map_fixer, map_loader
    ├── world/               world_map (tiles, collisions, drawing), world_state (chunks), object_registry,
    │                        plants, chest_loot, breakables, event_handler (stairs between levels)
    ├── rendering/           tileset, wall_autotile, shore_autotile, lighting, particles, shadow
    ├── liquids/             water, lava, swim
    ├── entities/            entity, player, monster, melee_monster, slime_monster, undead_monster,
    │                        sheep, cow, villager_elf, monster_registry, asset_setter, pathfinding, traffic
    ├── gameplay/            crafting, trading, item_drops, anvil_repair, slot_rules, nomads,
    │                        village_manager, inventory
    └── ui/                  ui (HUD), menu, standing_ui, trade_ui, debug_overlay (F3)
```

Imports are absolute, e.g. `from dungeonscraft.liquids import lava`. To add a monster, register it in
`entities/monster_registry.py`.

## Development

```bash
pip install -r requirements-dev.txt
python -m pytest            # ~10 s, runs headless (no window or sound card needed)
```

`python -m dungeonscraft` also starts the game.
