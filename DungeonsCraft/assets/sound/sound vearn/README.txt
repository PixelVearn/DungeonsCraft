DEMON KING / SPELLS / PORTAL - sound effects (WAV, 44.1 kHz stereo 16-bit, like your assets/sound/)
Copy the files from sound/ into your project's assets/sound/.  All of them are synthesised by Claude (listed under "Claude" in your credits).

WHEN TO PLAY
  CASTING
    demon_king_charge.wav        1.1 s   cast frames 1-2 (wind-up + channel) - rising energy, sparkles
    demon_king_cast_release.wav  0.6 s   cast frame 3 (release) - burst; play together with the spell's own sound below
  HELLFIRE ORB (projectile)
    hellfire_orb_launch.wav      0.75 s   the moment the orb is thrown
    hellfire_orb_loop.wav        0.6 s   LOOP while the orb is flying (stop it on impact)
    hellfire_impact.wav          1.1 s   orb hits something / impact frames
  ERUPTION
    eruption_warning.wav         1.2 s   when the red warning circle appears on the ground (~1 s before the pillar)
    eruption_pillar.wav          1.65 s   when the fire pillar appears (pillar frame 1)
  OTHER SPELLS
    summon_sigil.wav             2.1 s   summoning sigil opens (minions appear at the loud 'ping' ~0.9 s in)
    shockwave.wav                1.4 s   shockwave ring (frame 1) - deep boom, ring sweeps outward
  BODY
    demon_king_sword_swing.wav   0.4 s   attack strike frame (frame 2)
    demon_king_hurt.wav          0.6 s   when he takes damage
    demon_king_roar.wav          2.2 s   boss intro / phase change
    demon_king_death.wav         2.9 s   death frame 1 - growl collapses, burns away; the thud lands ~0.9 s in (ash frame)
  PORTAL
    portal_skull_place.wav       0.9 s   a skull is put in a frame
    portal_open.wav              3.3 s   the 12th skull - gate opens (swell, sparkle run, boom at ~2 s: switch frames to 'lit' here)
    portal_hum_loop.wav          2.0 s   LOOP quietly near the open portal (fade with distance)
    portal_enter.wav             1.1 s   player steps into the portal

LEVELS: matched to your existing effects (loud part ~0.11-0.17 RMS). The two LOOPS are deliberately quiet; scale any sound with set_volume().
source/sfx.py regenerates everything:  python3 sfx.py <output folder>   (tweak a sound's function / its loudness target in SOUNDS)
