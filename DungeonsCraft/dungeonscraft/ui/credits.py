"""credits.py -- DungeonsCraft
Who made what. Edit CREDITS below to add or change a line; the Credits screen in
menu.py (main menu + pause menu) draws it, centred and scrollable.

Each section is (heading, [lines]).  A line may be plain text.
"""

GAME_TITLE = "DungeonsCraft"

CREDITS = [
    ("Programming", [
        "Claude (Anthropic)",
        "Youssef GRAA",
    ]),
    ("Pixel Art & Assets", [
        "Youssef GRAA (PixelVearn)",
        "Claude (Anthropic)",
    ]),
    ("Music", [
        "Arcade Composer - app.arcadecomposer.com",
    ]),
    ("Sound Effects", [
        "ElevenLabs - elevenlabs.io",
        "Pixabay - pixabay.com",
        "Zapsplat - zapsplat.com",
        "Claude (Anthropic)",
    ]),
    ("Font", [
        "x12y16pxMaruMonica",
    ]),
    ("Built With", [
        "Python",
        "pygame",
    ]),
]

# Shown at the very top of the roll the first time you come home after killing Vearn (like Minecraft's
# End poem + credits).  Same (heading, [lines]) format as CREDITS, but menu.py draws it as a big framed
# crimson-and-gold "VICTORY" banner (see Menu._victory_banner) so it stands out from the normal credits.
VICTORY = [
    ("Vearn, King of Netherfall, has fallen", [
        "Netherfall is quiet at last.",
        "You are going home.",
    ]),
]

THANKS = "Thanks for playing!"