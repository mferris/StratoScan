# Open-source software on a StratoScan radar

StratoScan itself is open source under the [MIT license](../LICENSE). A radar
also runs programs written by other people, under their own licenses. These
are the main ones:

| Program | What it does | License | Source code |
|---|---|---|---|
| readsb | Decodes aircraft signals on 1090 MHz | GPL-3.0-or-later | [wiedehopf/readsb](https://github.com/wiedehopf/readsb) |
| tar1090 | Aircraft data and a second map page | GPL-2.0-or-later | [wiedehopf/tar1090](https://github.com/wiedehopf/tar1090) |
| dump978 | Decodes aircraft signals on 978 MHz | GPL-2.0-or-later | [flightaware/dump978](https://github.com/flightaware/dump978) |
| Piper, with espeak-ng | The spoken voice | GPL-3.0-or-later | [OHF-voice/piper1-gpl](https://github.com/OHF-voice/piper1-gpl), [espeak-ng](https://github.com/espeak-ng/espeak-ng) |
| Raspberry Pi OS and Debian packages, including Linux, Chromium and lighttpd | The operating system, the screen's browser and the web server | Many; each package's is on the radar in `/usr/share/doc/<package>/copyright` | [Raspberry Pi](https://archive.raspberrypi.com/debian/), [Debian](https://deb.debian.org/debian/), [older Debian versions](https://snapshot.debian.org/) |
| Tailscale | Remote access and the public page, where used | BSD-3-Clause | [tailscale/tailscale](https://github.com/tailscale/tailscale) |
| MapLibre GL JS | Draws the map | BSD-3-Clause | [maplibre/maplibre-gl-js](https://github.com/maplibre/maplibre-gl-js) |

License texts: [GPL 2.0](https://www.gnu.org/licenses/old-licenses/gpl-2.0.html),
[GPL 3.0](https://www.gnu.org/licenses/gpl-3.0.html). Data, fonts, photos and
everything else the project uses: [THIRD_PARTY_NOTICES.md](../THIRD_PARTY_NOTICES.md).

## Getting the source code

If you got a radar with this software already on it, you can ask for the source
code of the GPL and LGPL programs on it, in the versions your radar has. The
offer lasts at least three years from the day you got the radar, and costs no
more than sending it. [Open an issue](https://github.com/mferris/StratoScan/issues)
and say which version the radar's setup page shows.

These programs come with no warranty, as their licenses say.
