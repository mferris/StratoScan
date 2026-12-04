# Retro Radar with Dials

The retro radar case with a control arc on its upper right. The arc carries
three controls:

| Control | What it does |
|---|---|
| **STATUS** jewel lamp | Green while the radar hears aircraft. Amber when the receiver has gone deaf. Red when the power supply is dipping. |
| **SCREEN** button | A press turns the screen on or off. Holding it for 2 s switches between "sleeps when idle" and "always on". |
| **RANGE** dial | Turning it zooms the radar out or in; pinch still works. Pushing it returns to the home view. |

![The case in its stand](images/stand-left.png)

Everything except the arc is the retro case, unchanged:
`retro-dials.scad` includes `../Retro Radar Enclosure/retro-enclosure.scad`.
The controls' sizes, the knob and the lens are in `dial-controls.scad`,
which the [Kitten with Dials](../Kitten%20with%20Dials/) includes too
(2026-11-01), so both cases take the same parts and print the same
`knob.stl` and `jewel_lens.stl`.
The shell gains three holes through its wall: two screws and a wire hole.
Print the front trim, retainer, back plate, antenna mount and stand from the
retro folder, and the power fix's parts with them: `power_trigger_mount`,
the `power_trigger_stop`s and `power_regulator_tray`. For the back plate's
charger label in a second colour, print its `back_plate_twotone.3mf`.

| Front | The arc | Exploded |
|---|---|---|
| ![Front](images/front.png) | ![The arc close up](images/arc-closeup.png) | ![Exploded](images/exploded.png) |

## Print

| File | What | Notes |
|---|---|---|
| `shell_dials.stl` | The retro shell with the arc's three holes | Replaces `shell.stl`. Print it the same way, in ASA. |
| `control_arc_twotone.3mf` | The arc, with its lettering and two rivet dots in a second colour | Face down, no support. The lettering is the first 0.6 mm, so there is one filament change per layer for three layers. Use the [two-colour settings](#lettering-in-two-colours-print-settings), and print the coupon first. |
| `test_lettering_arc.3mf` | A two-colour test coupon: a 1.2 mm slice of the arc's face round each word, with its lettering | About 12 minutes, face down. Tune the slicer on this before the arc. |
| `test_lettering_arc.stl`, `test_lettering_arc_text.stl` | The coupon and its lettering as separate meshes | |
| `control_arc.stl`, `control_arc_text.stl` | The same arc and lettering as separate meshes | For a printer without two colours: print `control_arc.stl` and paint the lettering. |
| `control_arc_cover.stl` | The flat cover that closes the arc's back | Flat side down. |
| `knob.stl` | The RANGE knob, for a 6 mm D shaft | Skirt down. Print it in ASA or PETG. |
| `jewel_lens.stl` | The STATUS lamp's faceted lens | Clear or translucent PETG, shank down. A drop of glue holds it. |

The arc's face is 1 mm behind the trim's face (2026-10-29), so the arc
reads as a part bolted to the case rather than a bulge in the trim. Its
depth used to be worked out from the panel's whole 6.45 mm depth rather than
the 1.62 mm glass, which stood the face 3.9 mm proud of the trim. The arc is
4.9 mm shallower now, 21.1 mm, so the SCREEN button behind its face has to
be a short one ([Buy](#buy)). Its neck, where the wires pass, and the hole
through it are teardrops, so it needs no support face down. Sliced in Bambu
Studio 2.08 (X1C 0.4, 0.20 mm Standard, ASA, tree supports at 30°), the
two-colour arc's support went from 0.3 cm³ to none, its print from 0.84 to
0.71 h and its filament from 23.2 to 20.0 g. The cover, knob, lens and
lettering are unchanged; `shell_dials.stl` changes with the retro shell, as
it did on 2026-10-29 (its shelf slope, speaker sleeves, front rail,
rivets and grille holes: see the retro case's README).

## Lettering in two colours: print settings

The back plate's charger label, the twin antenna covers' frequencies and the
Retro with Dials' control arc are inlaid in a second colour, and each part
prints face down, so its letters are its first three layers (2026-10-31).
The first two-colour arc printed with broken letters: SCREEN's C almost gone,
STATUS's S half there, and a pale ring round each word. Its strokes were
0.5 mm wide, about one first-layer line, and Bambu Studio's default classic
walls leave out a stroke too narrow for two of them. Sliced with the
defaults, the old lettering's first layer is thin and patchy in its narrow
strokes, the C and S among them. What caused the pale ring is not yet known;
print a coupon (below) to see whether these settings cure it.

Two things changed. The lettering's strokes are at least 0.7 mm wide
(1.0 mm from 2026-10-31 to 2026-11-01, then 0.85 mm briefly) and every counter and gap between letters at least 0.8 mm
open (`tests/test_enclosure_core.py` measures them, check 13). And the first
three settings below go on the part, set by hand once the 3MF is open:
Arachne walls, elephant-foot compensation 0 and a monotonic line bottom
surface. For a few hours on 2026-10-31 the 3MFs carried them as per-object
settings, but Bambu Studio's desktop app then opened the files as geometry
only ("The 3mf file has invalid config"), losing the filaments, so the 3MFs
now hold only the parts and their filaments, with the face at z 0, on the
bed. Sliced with the settings, the first layer lays two lines across most
of each stroke and covers about 95% of the letters, every letter whole.
Arachne walls and strokes two lines wide are what fill the first layer.

**Print a coupon first.** `test_lettering_plate.3mf` and
`test_lettering_cover.3mf` (in the Retro and Kitten folders) and
`test_lettering_arc.3mf` (Retro with Dials) are 1.2 mm slices of the faces
round their lettering, cut from the parts themselves. Each prints in about
11 to 12 minutes on an X1C, against 25 minutes for a cover, 52 for the arc
and 2 h 40 min for the plate. When a coupon's letters come out whole with
clean edges, its part will too.

### The lettering: engraved panel capitals (2026-11-01)

Every lettering on the cases (the plate's charger label, the covers'
frequencies, the arc's STATUS, SCREEN and RANGE, and the regulator tray's
OUT and IN) is drawn in one small stroke font built into the design,
`gorton_text()`, in the manner of the engraving on 1950s and 60s radar and
avionics panels: the capitals a pantograph engraver cut with a round cutter
following a brass template (Gorton's, and the Leroy and MIL-STD-130
lettering like it). Each letter is a few centre lines, straight or arcs,
swept with a round pen, so every stroke is the same width with round ends
and joins; the capitals are plain and a little narrow, the C and G open, the
R's leg straight, the letters spaced wide and the words about one letter's
width apart (2.4 mm; until 2026-11-01 a word space was twice that, and the
plate's two halves of each line read as separate labels). The centre lines are drawn in
the design, not taken from a font, and only the characters the cases use
exist: A B C D E G H I M N O P R S T U V W Z, 0 1 2 7 8 9 and the hyphen.
The frequencies' unit is engraved MHZ, in capitals like the rest, and its
spelling is modern: US panels of the period marked megacycles MC or MCS,
and hertz reached them only in the later 1960s. MHZ is kept because it reads
plainly today; "MC" in place of "MHZ" in the cover's lettering, in both
full designs, would be the period spelling. Until 2026-11-01 the lettering was Liberation Sans Bold, 6 mm
on the plate, 7 mm on the covers and 5.6 on the arc, made that big and
fattened so its strokes would print; the owner found it too big.

All of it is now **3.8 mm tall, with 0.7 mm strokes and 1.15 mm between
letters** (4.3 mm, 0.85 mm and 1.3 mm until the owner asked for it a little
smaller, the same day), set once as `lettering_cap`, `lettering_pen` and
`lettering_track` in `retro-enclosure.scad` and
`kitten-enclosure-twotone.scad` (shared: change both). Why those numbers:

- **The pen, 0.7 mm, is as fine as the first layer allows.** A coupon of
  the lettering at pens from 0.6 to 1.0 mm, sliced with the settings below:
  from 0.7 to 1.0 mm every stroke is laid down as two first-layer lines,
  and no stroke is left out; at 0.6 mm each stroke is a single line, the
  thin kind that dropped out of the first arc. 0.7 mm is the thin end of
  that range: Arachne narrows its two lines to about 0.38 mm, under the
  0.42 mm set, where 0.8 to 1.0 mm keep the full 0.42 mm and two lines
  across 73-79% of the strokes' cross-sections. Every lettered part and
  coupon, sliced at 0.7 mm, covers 93-95% of its letters, with two lines
  across 70-78% of the strokes' cross-sections (65-76% at 0.85 mm, by the
  same measure, the arc lowest at both), and no part of a letter is left
  bare wider than 0.45 mm. So the 0.7 mm strokes are narrower and a little
  patchier than the 0.8 to 1.0 mm ones, not their equal; that is the
  slicer's view, and a printed coupon is the test that decides it.
- **The cap height, 3.8 mm, is the least those strokes allow.** Every
  counter and gap must stay 0.8 mm open, and E, B, S, 8 and 9 stack two
  openings in the letter's height, each (h - 3 x pen) / 2, so h is at least
  0.8 x 2 + 3 x 0.7 = 3.7 mm; 3.8 leaves 0.85 mm openings. A thinner pen
  would allow smaller letters but would not print, so the arc cannot go
  smaller than the plate and covers either.

To change the size, change `lettering_cap` (and `lettering_pen` only with a
new slice to back it) in both full designs, re-export the parts and their
`_text` STLs, rebuild the 3MFs (`make-cover-3mf.py`, `make-arc-3mf.py`) and
run `tests/test_enclosure_core.py`: check 13 measures every lettering and
the whole alphabet, strokes 0.7 mm or more and openings 0.8 mm or more, and
fails anything smaller. The checks in each folder then say whether the
words still fit their faces. To letter something new, `gorton_text(s, h,
pen, track)` draws it centred; a character it does not know draws nothing,
so add its centre lines to `gorton_glyph()` first.

The settings, with their names in Bambu Studio 2.08 and the keys in its own
profiles. Set the first three on the object (right-click it in the object
list, then Process, and add them under Quality and Strength) or, with only
the face on the plate, in the print settings; the 3MF does not set them.

| Setting | Where | Value | Key | Who sets it |
|---|---|---|---|---|
| Wall generator | Quality | Arachne | `wall_generator` | you, per object or for the plate |
| Elephant foot compensation | Quality > Precision | 0: keeps the face's outer edge from being pulled in 0.15 mm; it does not touch the lettering | `elefant_foot_compensation` | you, per object or for the plate |
| Bottom surface pattern | Strength | Monotonic line | `bottom_surface_pattern` = `monotonicline` | you, per object or for the plate |
| First layer line width | Quality > Line width | 0.42 mm | `initial_layer_line_width` | you, in the print settings |
| First layer speed, and first layer infill | Speed | 30 to 40 mm/s | `initial_layer_speed`, `initial_layer_infill_speed` | you, in the print settings |
| Prime tower | Others | on (the default) | `enable_prime_tower` | you, in the print settings |
| Z-hop | Printer > Extruder | 0.4 mm, Auto Lift (the X1C's default) | `z_hop`, `z_hop_types`; a filament can override it with `filament_z_hop` | the printer |
| Plate | the plate's type | Smooth PEI ("Smooth PEI Plate / High Temp Plate"), clean, preferred over the Engineering plate for a face | `curr_bed_type` | you |
| Filament | | dry ASA: 65 °C for 12 h, or 80 °C for 8 h where the dryer allows it (Bambu's ASA profile) | | you |

What slicing with Bambu Studio 2.08's command line showed:

- Bambu Studio honours the first three settings per object. With Arachne
  alone, the old cover's first layer laid down much more of its lettering.
- Elephant-foot compensation acts only on a part's outside edge, not on the
  edge the two colours share. Sliced with it at 0.15 and at 0, the
  lettering's first layer came out the same, and only the face's outline
  grew 0.15 mm a side. It is off so the face's edge prints true.
- Set per object, first-layer line width and speed did nothing. They work
  only as print settings, so set them there.
- A first-layer width of 0.42 instead of 0.5 hardly changed the coverage:
  90 to 94% either way. It lays a third line in more of the wider strokes,
  at the cost of more short lines under 0.4 mm. Arachne's walls do the
  work.
- The slow first layer and the Z-hop keep the nozzle from catching the
  first layer's edges. The gouge beside the SCREEN hole on the first arc
  looks like that kind of drag. Wet ASA strings and blobs on those travels.
- The prime tower takes each colour change's purge, three changes on the
  way up and one back to filament 1, off the part.

The arc's lettering was 3.3 mm Liberation Sans until 2026-10-31, and its
0.5 mm strokes printed broken; then 5.6 mm, too long for the words to sit
centred on their controls. Since 2026-11-01 it is the engraved capitals
above, 3.8 mm tall with 0.7 mm strokes, and each word is centred over its
control again at r 142.6, 10 to 11 mm between the words and about 3 to
3.5 mm in from the face's edge. The checks `labels_on_face`,
`labels_clear_of_controls` and `labels_apart` hold that.

## Buy

| Part | Qty | Notes |
|---|---|---|
| EC11 rotary encoder with push switch, 20 mm D shaft (6 mm), M7 bushing | 1 | Snap off its small locating tab, or the face will not let it sit flat. |
| 12 mm momentary push button, normally open, metal, flat cap, **no more than 16 mm deep behind the panel, tags included** | 1 | A short-body one: behind the arc's face there is 18 mm to the cover, and 2 mm of that is for the wires to turn off the tags. The common 21 mm button runs into the cover. Not a latching switch: alerts and the idle timer also turn the screen on and off, so a switch that stays down would often point the wrong way. |
| 5 mm RGB LED, common cathode, diffused | 1 | Diffused looks better behind the lens. |
| 220 Ω resistors | 3 | One in each colour leg of the LED. |
| 1 kΩ resistors | 4 | One in each switch wire (encoder A, B and push, SCREEN), so a plug put on wrongly can short nothing ([Wire](#wire)). |
| M3 x 10 screws | 2 | From inside the case, into the arc's pads. |
| M3 x 5 heat-set inserts | 2 | The same inserts as the rest of the case. |
| M2.5 x 8 countersunk self-tapping screws | 2 | They hold the cover. |
| Thin hook-up wire (26–28 AWG), or an 8-way ribbon, about 30 cm | 1 | Eight wires go through the 7 mm hole. |
| 2 × 5 female housing, 2.54 mm pitch ("Dupont"), with 8 female crimp terminals, and heat-shrink | 1 | The arc's one plug, on the header's last ten pins ([Wire](#wire)). A straight housing stands about 14 mm off the pins; if that is more than the room above them, use a right-angle 2 × 5 housing. |

## Wire

Every control switches to ground, using the Pi's internal pull-ups. Each of
the seven signal wires has a resistor in it at the arc's end: 220 Ω in each
of the lamp's three colours, 1 kΩ in each of the four switch wires (with the
Pi's roughly 50 kΩ pull-ups a press still reads about 0.07 V, a clean low).
Only the ground wire has none. All seven signals and
their ground are on the 40-pin header's last ten pins, physical pins 31 to
40 at the header's end, so the arc's eight wires end in **one 2 × 5 plug**,
and every unit is wired the same (2026-11-21; until then the controls used
pins 9 to 34 and loose jumpers).

| From | To | Pin |
|---|---|---|
| Encoder A, through 1 kΩ | GPIO 6 | 31 |
| Encoder B, through 1 kΩ | GPIO 12 | 32 |
| LED red, through 220 Ω | GPIO 13 | 33 |
| Ground: the encoder's common, the push switch's and the SCREEN button's other legs, and the LED's common cathode, joined in the arc | Ground | 34 |
| LED blue, through 220 Ω | GPIO 19 | 35 |
| (empty) | GPIO 16 | 36 |
| SCREEN button, through 1 kΩ | GPIO 26 | 37 |
| LED green, through 220 Ω | GPIO 20 | 38 |
| (empty) | Ground | 39 |
| Encoder push switch, through 1 kΩ | GPIO 21 | 40 |

The plug's end sits flush with pins 39 and 40, the end of the header.
Mark that end of the housing (a dot of paint) so it goes on the same way
each time. Put on wrongly, turned round or a pin or two along, it still
does no harm: every wire but the ground runs through its resistor, so no
placement joins two pins with less than 220 Ω between them, and no more
than about 15 mA can flow. It just won't work right. Turned round, for
example, the ground lands on the SCREEN input and encoder B on a ground, so
turning the dial switches the screen on and off; turn the plug round.
`tests/test_controls.py` checks the layout and the resistors.

These pins leave I2C (GPIO 2 and 3) free for the light sensor (roadmap 5.5),
and the UART (GPIO 14 and 15) free for the presence sensor (5.2). Sound goes
over HDMI and the FlyCatcher talks to the Pi over USB, so nothing else in
the case uses these pins.

**The FlyCatcher sits over the header.** It uses none of the header's pins,
and newer boards pass all forty through to a header on their top (the
retailer's listing and buyers' reports, 2026-11-21; early boards were said
to have a short or partial pass-through). So the plug goes on the
FlyCatcher's pass-through, at the same pins 31 to 40. Don't fit a 2 × 20
stacking header under the FlyCatcher: it lifts the board about 8.5 mm
toward the back plate, and the case leaves the FlyCatcher's switches only
10.2 mm from the plate (`hat_stack`, measured on the first unit,
2026-10-29), so a header would leave 1.7 mm, less than the 2 mm the case
needs; that was what pushed the shell from 56 to 61 mm deep.

**Measure on the first build:** the room from the top of the pass-through's
pins to where the back plate will be. A straight crimped housing stands
about 14 mm off the pins with its wires; a right-angle 2 × 5 housing is
lower, its wires leaving sideways. Use whichever fits with 2 mm to spare,
and record it here, so every later unit takes the same plug. Before the
plug goes on, check with a meter that the pass-through really carries the
Pi's pins: its pin 34 beeps to a ground, and its pin 33 to the Pi's own pin
33. If the FlyCatcher has no pass-through, take pins 31 to 40 out from
beside it with a short 2 × 5 ribbon instead.

## Assemble

The arc, its wires and its cover go onto the empty shell, before the display
(2026-10-29). The arc's two M3 screws go in sideways from inside the case,
12 mm behind the shell's front, so they need the shell empty: once the
display is in, there is no room for a screwdriver there.

1. Press the shell's heat-set inserts in, as for the retro case, and the two
   M3 inserts into the arc's pads from the drum side.
2. Fit the encoder, the button and the lens through the arc's face. The
   encoder's nut goes on from the front, under the knob.
3. Solder the wires, with every resistor inline under heat-shrink: 220 Ω
   in each LED leg, 1 kΩ in each switch wire ([Wire](#wire)). Join the four
   grounds (the encoder's common, the other leg of each switch and the
   LED's cathode) inside the arc, so eight wires go through: seven signals
   and one ground, which goes to pin 34. Pass them through the arc's neck
   and the case wall, and screw the cover on. Leave the far ends bare: the
   2 × 5 housing won't pass the 7 mm hole, so the wires are crimped into it
   inside the case, in the table's order, once they are through.
4. Hold the arc against the empty shell and drive the two M3 x 10 screws
   from inside.
5. Then build the rest of the case as for the retro case: speakers,
   retainer, display and trim, with the wires left hanging inside, clear of
   the speakers.
6. With the back plate off, push the 2 × 5 plug onto pins 31 to 40, its
   marked end flush with the header's end ([Wire](#wire)), and push the
   knob onto the encoder shaft. A unit flashed with the factory image has
   the controls on already. On a unit installed by hand, turn them on with
   `sudo CONTROLS=1 sh deploy/install-setup-server.sh` (the setting after sudo, so sudo passes it on), or write
   `{"enabled": true}` to `/etc/stratoscan/controls.json` and restart
   `stratoscan-controls`. Then turn the dial clockwise: the radar should
   zoom out. If it zooms in, this encoder's A and B are the other way round
   from the table: swap the wires at pins 31 and 32, and if it is the
   first unit built, correct the table to match, so every later unit is
   wired the right way from the start.

Work on the back with the case in its stand, or face down on a ring at least
25 mm tall under the trim. The encoder's shaft alone stands 17 mm proud of
the trim's face, and the knob on it up to 22 mm, so the case can't lie face
down on a flat bench.

## Checks

`sh run-checks.sh` runs 30 fit checks; each measures volume, as the retro
case's checks do. They check that:

- the arc clears the shell, front trim, stand, side vents and speaker grille;
- the arc's face is 0.5-1.5 mm behind the trim's face, and `z_trim_face` is
  where the trim's face really is, as `front_stack_placed()` puts it;
- the screw heads and wires clear the posts and shelf inside the case;
- the button, encoder and lamp fit behind the face and clear the cover, and
  the common 21 mm button does not;
- the pads really land on the drum, the holes are really open, and the
  lettering is present;
- the lettering keeps 1 mm inside the face's edge, 1 mm clear of the lamp,
  the button, the knob's skirt and the rivet dots, and its words 2 mm
  apart, each with a control that proves its probe is near enough to bite
  (`labels_near_edge`, `labels_near_controls`, `labels_near_each_other`).

`sh render-views.sh` remakes the pictures in `images/`.
`python3 make-arc-3mf.py` remakes the two-colour files, after exporting
`control_arc.stl`, `control_arc_text.stl`, `test_lettering_arc.stl` and
`test_lettering_arc_text.stl` as binary STL (`dpart` `pod_print`,
`pod_text_print`, `coupon_print` and `coupon_text_print`).
`tests/test_enclosure_core.py` (check 12) fails while a 3MF no longer holds
its STLs, or lacks its slicer settings.

## Design references

The arc follows a general practice of radar consoles from the 1940s to the 1970s:

- controls set beside the round scope;
- a small indicator lamp;
- rivets;
- plain engraved labels.

Each of these is functional and generic, so the design copies no particular
product's shape, knob, panel layout, badge, name or typeface. One arc is used
rather than a pod on each shoulder, because two round pods on the upper
shoulders of a round drum would make a well-known three-circle silhouette. The
photographs below were consulted and are linked here, not copied:

- [Decca radar display unit](https://collection.sciencemuseumgroup.org.uk/objects/co55824/decca-display-unit), Science Museum Group
- [Philips SGR radar console](https://commons.wikimedia.org/wiki/File:Philips_SGR_radar_1.JPG), Wikimedia Commons, public domain
- [WSR-57 weather radar console](https://commons.wikimedia.org/wiki/File:WSR-57_Weather_Radar_Console_-_51167475916.jpg), Wikimedia Commons, CC BY 2.0
- [US Navy SG radar console, 1945](https://commons.wikimedia.org/wiki/File:SG_Radar_Console_1945.jpg), Wikimedia Commons, public domain
- [RCAF radar display unit](https://collection.ingenium.ca/en/id/1968.0935.001), Ingenium
