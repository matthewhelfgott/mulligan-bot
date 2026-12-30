"""Real decklist exports from the sites players use.

Not all the same list. Each is 60 main deck and 15 sideboard cards.
"""

MTGGOLDFISH = """About
Name Mono-Green Landfall

Deck
4 Earthbender Ascension
1 Hard-Hitting Question
3 Sapling Nursery
2 Keen-Eyed Curator
1 Demolition Field
4 Sazh's Chocobo
4 Icetill Explorer
4 Llanowar Elves
4 Fabled Passage
4 Elven Passage
13 Forest
1 Escape Tunnel
3 Mightform Harmonizer
4 Carnivorous Cultivator
1 Pit of Offerings
3 Ba Sing Se
4 Mossborn Hydra

Sideboard
2 Surrak, Elusive Hunter
2 Warg Tactics
3 Hard-Hitting Question
2 Torpor Orb
1 Sapling Nursery
1 Mightform Harmonizer
1 Pick Your Poison
2 The Scouring Stormsoul
1 Mole Man, Moloid Master
"""

ARENA = """Deck
2 Shock (MAR) 27
4 No Admittance (FRA) 89
4 Burst Lightning (FDN) 192
4 Pyre Rhymer (FRA) 91
22 Mountain (EOE) 265
3 Stingcaster Mage (FRA) 93
4 Gandalf, Goblins' Bane (HOB) 96
4 Hired Claw (BLB) 140
4 Heroes' Hangout (SPM) 79
4 Slickshot Show-Off (OTJ) 146
4 Pompous Battlemage (FRA) 90
1 Tomik, Izzet Sparkmage (FRA) 253

Sideboard
3 Scorching Shot (OTJ) 145
3 The Legend of Roku (TLA) 145
2 Scorching Dragonfire (DSK) 156
4 Sunspine Lynx (BLB) 155
3 Ghost Vacuum (DSK) 248
"""

ARCHIDEKT_FOR_ARENA = """4 No Admittance (FRA) 89
22 Mountain (EOE) 265
4 Slickshot Show-Off () 43
4 Burst Lightning () 8
2 Shock () 27
4 Heroes' Hangout () 804
4 Hired Claw (BLB) 317
4 Pompous Battlemage (FRA) 90
4 Gandalf, Goblins' Bane (HOB) 96
2 Pyre Rhymer (FRA) 91
4 Stingcaster Mage (FRA) 329
2 Tomik, Izzet Sparkmage (FRA) 253

2 Scorching Dragonfire (FDN) 545
4 Sunspine Lynx (BLB) 155
3 Ghost Vacuum (DSK) 248
3 Scorching Shot (OTJ) 145
3 The Legend of Roku (TLA) 145
"""

ARCHIDEKT_TEXT = """Mainboard
4 Gandalf, Goblins' Bane // Flameshape
4 Hired Claw
4 Pompous Battlemage // Improvised Act
2 Pyre Rhymer // Molten Tide
4 Slickshot Show-Off
4 Stingcaster Mage
2 Tomik, Izzet Sparkmage
4 Burst Lightning
2 Shock
22 Mountain
4 Heroes' Hangout
4 No Admittance

Maybeboard
2 Karn, Argent Defender
2 Pyre Rhymer // Molten Tide

Sideboard
3 Ghost Vacuum
2 Scorching Dragonfire
3 Scorching Shot
4 Sunspine Lynx
3 The Legend of Roku // Avatar Roku
"""

MOXFIELD_FOR_ARENA = """About
Name Izzet Wizard Burn FRA

Deck
4 Burst Lightning
4 Gandalf, Goblins' Bane
1 Great Hall of the Biblioplex
4 Heroes' Hangout
4 Hired Claw
1 Impolite Entrance
8 Mountain
2 Plasma Bolt
4 Pompous Battlemage
2 Pyre Rhymer
4 Riverpyre Verge
4 Slickshot Show-Off
4 Spirebluff Canal
4 Steam Vents
4 Stingcaster Mage
2 Tomik, Izzet Sparkmage
4 Vibrant Outburst

Sideboard
1 Disdainful Stroke
2 Karn, Argent Defender
1 Scorching Shot
2 Sear
2 Soul-Guide Lantern
2 Spell Pierce
3 Sunspine Lynx
2 The Legend of Roku
"""

MOXFIELD = """4 Burst Lightning (SOA) 41
4 Gandalf, Goblins' Bane / Flameshape (HOB) 96
1 Great Hall of the Biblioplex (SOS) 257
4 Heroes' Hangout (SPM) 79
4 Hired Claw (BLB) 140
1 Impolite Entrance (ECL) 146
8 Mountain (AKR) 312
2 Plasma Bolt (EOE) 152
4 Pompous Battlemage / Improvised Act (FRA) 90
2 Pyre Rhymer / Molten Tide (FRA) 91
4 Riverpyre Verge (DFT) 260
4 Slickshot Show-Off (OTJ) 146
4 Spirebluff Canal (KLR) 286
4 Steam Vents (GRN) 257
4 Stingcaster Mage (FRA) 93
2 Tomik, Izzet Sparkmage (FRA) 253
4 Vibrant Outburst (SOS) 240

SIDEBOARD:
1 Disdainful Stroke (C16) 88
2 Karn, Argent Defender (FRA) 279
1 Scorching Shot (OTJ) 145
2 Sear (ECL) 154
2 Soul-Guide Lantern (FDN) 680
2 Spell Pierce (SCH) 4
3 Sunspine Lynx (BLB) 155
2 The Legend of Roku / Avatar Roku (TLA) 145
"""

ALL = {
    "mtggoldfish": MTGGOLDFISH,
    "arena": ARENA,
    "archidekt_for_arena": ARCHIDEKT_FOR_ARENA,
    "archidekt_text": ARCHIDEKT_TEXT,
    "moxfield_for_arena": MOXFIELD_FOR_ARENA,
    "moxfield": MOXFIELD,
}
