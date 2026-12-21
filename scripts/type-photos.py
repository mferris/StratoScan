#!/usr/bin/env python3
"""The type-photo table, built from Wikidata and Wikimedia Commons (#216).

When there is no photo of the aircraft itself, the radar's screen and the
app show a picture of its TYPE, marked as the type and not this aircraft,
with its credit. shared/type-photos.json is that list of pictures, keyed by
ICAO type designator, so both sides show the same picture and the same
credit, with or without a paired radar, and nobody searches Wikipedia while
the screen is showing.

For each code in TYPES below (a code and its English Wikipedia article,
kept by hand: Wikidata has no property for the ICAO designator):

    article  -> Wikidata item (wbgetentities, sites=enwiki)
    item     -> its image, P18 (preferred rank first; or a file named in
                OVERRIDES, picked by hand from the item's Commons category)
    file     -> Commons imageinfo: a 330 px thumbnail and the credit
                (extmetadata: Artist, LicenseShortName, LicenseUrl,
                Restrictions)

A file is kept only if its licence is on the list below (CC0, public domain,
CC BY or CC BY-SA 2.0 to 4.0 in any port, the UK Open Government Licence),
its Restrictions are empty, and it is a raster photo, not a drawing. GFDL
alone is not enough: it wants a copy of the licence beside the picture,
which a small screen cannot carry. Anything else is left out, and that type
gets the drawn outline instead.

A picture of the family stands in for a variant (a 777-200 for a 777-300ER);
such entries say "family": true, and the label still says "type photo".

The script is polite to Wikimedia: a descriptive User-Agent with no personal
contact, at most one request a second, a backoff on 429 and 5xx, and every
answer kept in a cache folder, so a second run asks nothing it has asked
before. The cache is never in the repository.

Run:

    python3 scripts/type-photos.py --cache DIR          # writes shared/type-photos.json
    python3 scripts/type-photos.py --cache DIR --report # also says why each code was left out
    python3 scripts/type-photos.py --cache DIR --check  # no network: fails if the
                                    # cache builds a different table
    python3 scripts/type-photos.py --cache DIR --candidates C172
                                    # lists the files in that type's Commons
                                    # category with their licences, to pick
                                    # an override from

tests/test_type_photos.py checks the table and this script's licence rules,
without a network.
"""
import argparse
import hashlib
import html.parser
import json
import pathlib
import re
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = ROOT / "shared" / "type-photos.json"
USER_AGENT = "StratoScan-type-photos/1.0 (+https://github.com/mferris/StratoScan)"
WIKIDATA = "https://www.wikidata.org/w/api.php"
COMMONS = "https://commons.wikimedia.org/w/api.php"
WIDTH = 330          # one of Commons' standard thumbnail widths
GAP_S = 1.0          # at most ~60 requests a minute
BATCH = 50           # titles per request, the API's limit
ARTIST_MAX = 80

# ICAO type designator -> English Wikipedia article. Several codes share an
# article when Wikipedia covers the family in one (the 737 NG, the E-Jets).
TYPES = {
    # Light singles
    "AA1": "Grumman American AA-1",
    "AA5": "Grumman American AA-5",
    "AC11": "Rockwell Commander 112",
    "BE23": "Beechcraft Musketeer",
    "BE33": "Beechcraft Bonanza",
    "BE35": "Beechcraft Bonanza",
    "BE36": "Beechcraft Bonanza",
    "BE17": "Beechcraft Model 17 Staggerwing",
    "C150": "Cessna 150",
    "C152": "Cessna 152",
    "C162": "Cessna 162 Skycatcher",
    "C170": "Cessna 170",
    "C172": "Cessna 172",
    "C177": "Cessna 177 Cardinal",
    "C180": "Cessna 180 Skywagon",
    "C182": "Cessna 182 Skylane",
    "C185": "Cessna 185 Skywagon",
    "C206": "Cessna 206",
    "C210": "Cessna 210 Centurion",
    "CH7A": "American Champion Citabria",
    "COL4": "Cessna 400",
    "DA20": "Diamond DA20 Katana",
    "DA40": "Diamond DA40 Diamond Star",
    "ERCO": "ERCO Ercoupe",
    "J3": "Piper J-3 Cub",
    "L8": "Luscombe 8",
    "M20P": "Mooney M20",
    "M20T": "Mooney M20",
    "P28A": "Piper PA-28 Cherokee",
    "P28R": "Piper PA-28 Cherokee",
    "P32R": "Piper PA-32R",
    "P46T": "Piper PA-46",
    "PA18": "Piper PA-18 Super Cub",
    "PA24": "Piper PA-24 Comanche",
    "PA32": "Piper PA-32 Cherokee Six",
    "PA46": "Piper PA-46",
    "RV6": "Van's Aircraft RV-6",
    "RV7": "Van's Aircraft RV-7",
    "RV8": "Van's Aircraft RV-8",
    "RV9": "Van's Aircraft RV-9",
    "RV10": "Van's Aircraft RV-10",
    "RV12": "Van's Aircraft RV-12",
    "S22T": "Cirrus SR22",
    "SR20": "Cirrus SR20",
    "SR22": "Cirrus SR22",
    "C42": "Ikarus C42",
    # Light twins
    "BE55": "Beechcraft Baron",
    "BE58": "Beechcraft Baron",
    "BE76": "Beechcraft Duchess",
    "BE95": "Beechcraft Travel Air",
    "BE18": "Beechcraft Model 18",
    "BN2P": "Britten-Norman BN-2 Islander",
    "C310": "Cessna 310",
    "C337": "Cessna Skymaster",
    "C340": "Cessna 340",
    "C402": "Cessna 402",
    "C414": "Cessna 414",
    "C421": "Cessna 421 Golden Eagle",
    "DA42": "Diamond DA42 Twin Star",
    "DA62": "Diamond DA62",
    "P68": "Partenavia P.68",
    "PA23": "Piper PA-23",
    "PA30": "Piper PA-30 Twin Comanche",
    "PA31": "Piper PA-31 Navajo",
    "PA34": "Piper PA-34 Seneca",
    "PA44": "Piper PA-44 Seminole",
    # Turboprops
    "AT43": "ATR 42",
    "AT45": "ATR 42",
    "AT72": "ATR 72",
    "AT75": "ATR 72",
    "AT76": "ATR 72",
    "B190": "Beechcraft 1900",
    "B350": "Beechcraft Super King Air",
    "BE10": "Beechcraft King Air",
    "BE20": "Beechcraft Super King Air",
    "BE99": "Beechcraft Model 99",
    "BE9L": "Beechcraft King Air",
    "C208": "Cessna 208 Caravan",
    "C212": "CASA C-212 Aviocar",
    "C441": "Cessna 441 Conquest II",
    "D328": "Dornier 328",
    "DH8A": "De Havilland Canada Dash 8",
    "DH8B": "De Havilland Canada Dash 8",
    "DH8C": "De Havilland Canada Dash 8",
    "DH8D": "De Havilland Canada Dash 8",
    "DHC2": "De Havilland Canada DHC-2 Beaver",
    "DHC3": "De Havilland Canada DHC-3 Otter",
    "DHC6": "De Havilland Canada DHC-6 Twin Otter",
    "E110": "Embraer EMB 110 Bandeirante",
    "E120": "Embraer EMB 120 Brasilia",
    "JS31": "British Aerospace Jetstream",
    "JS32": "British Aerospace Jetstream",
    "JS41": "British Aerospace Jetstream 41",
    "KODI": "Daher Kodiak",
    "L410": "Let L-410 Turbolet",
    "MU2": "Mitsubishi MU-2",
    "P180": "Piaggio P.180 Avanti",
    "PAY2": "Piper PA-31T Cheyenne",
    "PC12": "Pilatus PC-12",
    "PC6T": "Pilatus PC-6 Porter",
    "SB20": "Saab 2000",
    "SF34": "Saab 340",
    "SW4": "Fairchild Swearingen Metroliner",
    "TBM7": "SOCATA TBM",
    "TBM8": "SOCATA TBM",
    "TBM9": "SOCATA TBM",
    # Business jets
    "BE40": "Hawker 400",
    "C500": "Cessna Citation I",
    "C510": "Cessna Citation Mustang",
    "C525": "Cessna CitationJet/M2",
    "C25A": "Cessna CitationJet/M2",
    "C25B": "Cessna CitationJet/M2",
    "C25C": "Cessna CitationJet/M2",
    "C550": "Cessna Citation II",
    "C560": "Cessna Citation V",
    "C56X": "Cessna Citation Excel",
    "C650": "Cessna Citation III",
    "C680": "Cessna Citation Sovereign",
    "C68A": "Cessna Citation Latitude",
    "C700": "Cessna Citation Longitude",
    "C750": "Cessna Citation X",
    "CL30": "Bombardier Challenger 300",
    "CL35": "Bombardier Challenger 300",
    "CL60": "Bombardier Challenger 600 series",
    "E35L": "Embraer Legacy 600",
    "E50P": "Embraer Phenom 100",
    "E55P": "Embraer Phenom 300",
    "E545": "Embraer Legacy 450/500 and Praetor 500/600",
    "E550": "Embraer Legacy 450/500 and Praetor 500/600",
    "EA50": "Eclipse 500",
    "F2TH": "Dassault Falcon 2000",
    "F900": "Dassault Falcon 900",
    "FA10": "Dassault Falcon 10",
    "FA20": "Dassault Falcon 20",
    "FA50": "Dassault Falcon 50",
    "FA6X": "Dassault Falcon 6X",
    "FA7X": "Dassault Falcon 7X",
    "FA8X": "Dassault Falcon 8X",
    "G280": "Gulfstream G280",
    "GL5T": "Bombardier Global Express",
    "GL7T": "Bombardier Global 7500",
    "GLEX": "Bombardier Global Express",
    "GLF2": "Grumman Gulfstream II",
    "GLF3": "Gulfstream III",
    "GLF4": "Gulfstream IV",
    "GLF5": "Gulfstream V",
    "GLF6": "Gulfstream G650/G700/G800",
    "H25B": "Hawker 800",
    "HA4T": "Hawker 4000",
    "HDJT": "Honda HA-420 HondaJet",
    "LJ31": "Learjet 31",
    "LJ35": "Learjet 35",
    "LJ45": "Learjet 45",
    "LJ60": "Learjet 60",
    "LJ75": "Learjet 45",
    "PC24": "Pilatus PC-24",
    "PRM1": "Beechcraft Premier I",
    "SF50": "Cirrus Vision SF50",
    # Regional jets
    "AJ27": "Comac C909",
    "B461": "British Aerospace 146",
    "B462": "British Aerospace 146",
    "B463": "British Aerospace 146",
    "RJ85": "British Aerospace 146",
    "RJ1H": "British Aerospace 146",
    "BCS1": "Airbus A220",
    "BCS3": "Airbus A220",
    "CRJ1": "Bombardier CRJ100/200",
    "CRJ2": "Bombardier CRJ100/200",
    "CRJ7": "Bombardier CRJ700 series",
    "CRJ9": "Bombardier CRJ700 series",
    "CRJX": "Bombardier CRJ700 series",
    "E135": "Embraer ERJ family",
    "E145": "Embraer ERJ family",
    "E45X": "Embraer ERJ family",
    "E170": "Embraer E-Jet family",
    "E75L": "Embraer E-Jet family",
    "E75S": "Embraer E-Jet family",
    "E190": "Embraer E-Jet family",
    "E195": "Embraer E-Jet family",
    "E290": "Embraer E-Jet E2 family",
    "E295": "Embraer E-Jet E2 family",
    "F70": "Fokker 70",
    "F100": "Fokker 100",
    "SU95": "Yakovlev SJ-100",
    # Narrowbody airliners
    "A318": "Airbus A318",
    "A319": "Airbus A319",
    "A320": "Airbus A320 family",
    "A321": "Airbus A321",
    "A19N": "Airbus A320neo family",
    "A20N": "Airbus A320neo family",
    "A21N": "Airbus A321neo",
    "B712": "Boeing 717",
    "B722": "Boeing 727",
    "B733": "Boeing 737 Classic",
    "B734": "Boeing 737 Classic",
    "B735": "Boeing 737 Classic",
    "B736": "Boeing 737 Next Generation",
    "B737": "Boeing 737 Next Generation",
    "B738": "Boeing 737 Next Generation",
    "B739": "Boeing 737 Next Generation",
    "B37M": "Boeing 737 MAX",
    "B38M": "Boeing 737 MAX",
    "B39M": "Boeing 737 MAX",
    "B3XM": "Boeing 737 MAX",
    "B752": "Boeing 757",
    "B753": "Boeing 757",
    "C919": "Comac C919",
    "DC93": "McDonnell Douglas DC-9",
    "MD82": "McDonnell Douglas MD-80",
    "MD83": "McDonnell Douglas MD-80",
    "MD88": "McDonnell Douglas MD-80",
    "MD90": "McDonnell Douglas MD-90",
    # Widebodies
    "A306": "Airbus A300",
    "A310": "Airbus A310",
    "A332": "Airbus A330",
    "A333": "Airbus A330",
    "A338": "Airbus A330neo",
    "A339": "Airbus A330neo",
    "A343": "Airbus A340",
    "A346": "Airbus A340",
    "A359": "Airbus A350",
    "A35K": "Airbus A350",
    "A388": "Airbus A380",
    "A3ST": "Airbus Beluga",
    "A124": "Antonov An-124 Ruslan",
    "B744": "Boeing 747-400",
    "B748": "Boeing 747-8",
    "B74S": "Boeing 747SP",
    "B762": "Boeing 767",
    "B763": "Boeing 767",
    "B764": "Boeing 767",
    "B772": "Boeing 777",
    "B773": "Boeing 777",
    "B77L": "Boeing 777",
    "B77W": "Boeing 777",
    "B778": "Boeing 777X",
    "B779": "Boeing 777X",
    "B788": "Boeing 787 Dreamliner",
    "B789": "Boeing 787 Dreamliner",
    "B78X": "Boeing 787 Dreamliner",
    "DC10": "McDonnell Douglas DC-10",
    "IL76": "Ilyushin Il-76",
    "L101": "Lockheed L-1011 TriStar",
    "MD11": "McDonnell Douglas MD-11",
    # Helicopters
    "A109": "AgustaWestland AW109",
    "A119": "AgustaWestland AW119 Koala",
    "A139": "AgustaWestland AW139",
    "A169": "AgustaWestland AW169",
    "A189": "AgustaWestland AW189",
    "AS32": "Eurocopter AS332 Super Puma",
    "AS50": "Eurocopter AS350 Écureuil",
    "AS55": "Eurocopter AS355 Écureuil 2",
    "AS65": "Eurocopter AS365 Dauphin",
    "B06": "Bell 206",
    "B212": "Bell 212",
    "B407": "Bell 407",
    "B412": "Bell 412",
    "B429": "Bell 429 GlobalRanger",
    "B505": "Bell 505 Jet Ranger X",
    "BK17": "MBB/Kawasaki BK 117",
    "BO05": "MBB Bo 105",
    "EC20": "Eurocopter EC120 Colibri",
    "EC30": "Eurocopter EC130",
    "EC35": "Eurocopter EC135",
    "EC45": "Eurocopter EC145",
    "EC55": "Eurocopter EC155",
    "EXPL": "MD Helicopters MD Explorer",
    "H47": "Boeing CH-47 Chinook",
    "H500": "MD Helicopters MD 500",
    "H60": "Sikorsky UH-60 Black Hawk",
    "H64": "Boeing AH-64 Apache",
    "MI8": "Mil Mi-8",
    "R22": "Robinson R22",
    "R44": "Robinson R44",
    "R66": "Robinson R66",
    "S76": "Sikorsky S-76",
    "S92": "Sikorsky S-92",
    "UH1": "Bell UH-1 Iroquois",
    # Military and historic
    "A10": "Fairchild Republic A-10 Thunderbolt II",
    "A400": "Airbus A400M Atlas",
    "AN2": "Antonov An-2",
    "B52": "Boeing B-52 Stratofortress",
    "C130": "Lockheed C-130 Hercules",
    "C17": "Boeing C-17 Globemaster III",
    "C27J": "Alenia C-27J Spartan",
    "C30J": "Lockheed Martin C-130J Super Hercules",
    "C5M": "Lockheed C-5 Galaxy",
    "DC3": "Douglas DC-3",
    "EUFI": "Eurofighter Typhoon",
    "F15": "McDonnell Douglas F-15 Eagle",
    "F16": "General Dynamics F-16 Fighting Falcon",
    "F18H": "McDonnell Douglas F/A-18 Hornet",
    "F18S": "Boeing F/A-18E/F Super Hornet",
    "F22": "Lockheed Martin F-22 Raptor",
    "F35": "Lockheed Martin F-35 Lightning II",
    "HAWK": "BAE Systems Hawk",
    "K35R": "Boeing KC-135 Stratotanker",
    "P3": "Lockheed P-3 Orion",
    "P51": "North American P-51 Mustang",
    "P8": "Boeing P-8 Poseidon",
    "PC21": "Pilatus PC-21",
    "SPIT": "Supermarine Spitfire",
    "T38": "Northrop T-38 Talon",
    "T6": "North American T-6 Texan",
    "TEX2": "Beechcraft T-6 Texan II",
    "V22": "Bell–Boeing V-22 Osprey",
}

# A hand-picked file for a code, from the item's Commons category (P373),
# used in place of its P18. Each was looked at: the right type, a photo, and
# a licence on the list. The reason is the P18's fault, so a later run can
# drop an override once the P18 is fine again.
OVERRIDES = {
    # Their P18 is GFDL only (most are old airliners.net imports).
    "A306": "Airbus A300B4-220 - China Airlines - B-194.jpg",
    "A310": "D-AHLA Hapag-Lloyd Airbus A310 (52538319842).jpg",
    "AT72": "Aurigny ATR 72, G-VZON (3620406674).jpg",
    "AT75": "Aurigny ATR 72, G-VZON (3620406674).jpg",
    "AT76": "Aurigny ATR 72, G-VZON (3620406674).jpg",
    "B190": "Beech 1900D ZS-MMJ (37477838864).jpg",
    "B733": "Boeing 737 Classic (Lufthansa) (4557994031).jpg",
    "B734": "Boeing 737 Classic (Lufthansa) (4557994031).jpg",
    "B735": "Boeing 737 Classic (Lufthansa) (4557994031).jpg",
    "C150": "Cessna 150 landet in Zell am See (4222690790).jpg",
    "C27J": "C-27J Spartan take-off.jpg",
    "C340": "Cessna 340 N5736M.jpg",
    "C414": "N414RD Cessna 414 landing at Palm Springs, March 2023.jpg",
    "C42": "G-MRSS - Ikarus C42 Bison front.jpg",
    "C550": "YU-BTB (8705909881).jpg",
    "C750": "Cessna Citation X exterior.jpg",
    "D328": "EM VISION AIR N329MX (2805086538).jpg",
    "DHC6": "De Havilland Canada DHC-6 Twin Otter (Isles of Scilly Skybus) (6966640026).jpg",
    "E55P": "Embraer Phenom 300 exterior with clouds.jpg",
    "EC30": "Eurocopter-EC130-N456AE.jpg",
    "EUFI": "Typhoon over Cold War Museum - geograph.org.uk - 1355962.jpg",
    "FA10": "Dassault-Breguet Falcon 10 F-WSQN.jpg",
    "FA20": "Dassault Falcon 20 (2355115610).jpg",
    "LJ35": "The Learjet 35 (535003459).jpg",
    "LJ45": "Bombardier Learjet 45 XR exterior.JPG",
    "LJ75": "Bombardier Learjet 45 XR exterior.JPG",
    "MD90": "N132AS McDonnell Douglas MD-90 Ex -- Saudi Arabian (8736655988).jpg",
    "P68": "Partenavia P.68 (8857506505).jpg",
    "PC12": "Pilatus PC-12s. Buochs Airport. 10-5-2022 (52645169746).jpg",
    "S22T": "Cirrus SR22 front view.jpg",
    "S92": "Sikorsky S-92A ‘G-VINP’ (52049006565).jpg",
    "SR22": "Cirrus SR22 front view.jpg",
    "SU95": "SSJ100 Photoshoot (8161110297).jpg",
    # Their P18 names no author, which CC BY and CC BY-SA need.
    "B772": "777 dessus de Londres.jpg",
    "B773": "777 dessus de Londres.jpg",
    "B77L": "777 dessus de Londres.jpg",
    "B77W": "777 dessus de Londres.jpg",
    "DHC3": "K2 Aviation DHC-3 Otter at Denali Base Camp (cropped).jpg",
    # Its P18's Author field names the uploader, while its description names
    # someone else as the photographer.
    "SPIT": "3 Spitfires, Bestanddeelnr 900-2908.jpg",
    # Its P18 is a cabin; the other file shows a trade-show hall, not
    # clearly the aircraft. None: the drawn outline instead.
    "E545": None,
    "E550": None,
    # Still without a picture: B712, C337, CRJ1, CRJ2, HDJT, P46T and PA46
    # (P18 GFDL only, and nothing fit in the first page of the category).
}

# Licences a picture may carry. The licence's own short name on Commons,
# after the HTML is taken off; a CC port ("3.0 de") is fine.
LICENCE_RES = (
    re.compile(r"^CC0(?: 1\.0)?$"),
    re.compile(r"^Public domain$", re.I),
    re.compile(r"^PD(?:[- ].*)?$"),
    re.compile(r"^CC BY(?:-SA)? (?:2\.0|2\.5|3\.0|4\.0)(?: [a-z]{2,3}(?:-[a-z]{2,3})?)?$"),
    re.compile(r"^OGL(?: v?[1-3](?:\.0)?)?$"),
)
RASTER_MIME = {"image/jpeg", "image/png", "image/webp", "image/tiff"}
# Words that say a file is a drawing, a diagram or a 3-view, not a photo:
# looked for in the file's name and in its categories.
DRAWING_RE = re.compile(
    r"3[- ]?view|three[- ]view|drawing|silhouette|diagram|schematic|line art|"
    r"blueprint|cutaway|cut-away|\bprofile\b|illustration|clipart|clip art|\blogo\b|"
    r"render(?:ing|ed)?\b|\bcgi\b",
    re.I)
# And words that say it is the inside, a mock-up or a model, not the aircraft:
# looked for in the file's name and in its description.
INSIDE_RE = re.compile(r"cabin|cockpit|interior|flight deck|mock-?up|scale model", re.I)
INSIDE_DESC_RE = re.compile(r"\binterior\b|mock-?up|scale model", re.I)


class _Text(html.parser.HTMLParser):
    """The text of an extmetadata value, which is often HTML."""
    def __init__(self):
        super().__init__()
        self.parts = []

    def handle_data(self, data):
        self.parts.append(data)


def html_text(s):
    t = _Text()
    t.feed(s or "")
    t.close()
    return " ".join("".join(t.parts).split())


def meta_value(meta, key):
    return html_text((meta.get(key) or {}).get("value") or "")


def licence_ok(name):
    return any(r.match(name) for r in LICENCE_RES)


def free_of_credit(licence):
    """CC0 and public domain ask for no credit (one is shown anyway)."""
    return licence.startswith("CC0") or licence.lower().startswith(("public domain", "pd"))


# Words that stand where an author's name should be but name nobody: the
# whole credit, once cleaned, matching one of these is no credit at all.
NO_AUTHOR_RE = re.compile(
    r"(?:own work(?: by (?:the )?(?:original )?uploader)?|self[- ]?(?:photographed|made|taken)?|"
    r"unknown(?: author| photographer| artist)?|anonymous|anon\.?|author unknown|see below|"
    r"see (?:the )?(?:file )?description|not (?:known|stated|given)|n/?a|none|no author|"
    r"various|uploader|the uploader|photographer|author|\?+|-+|)",
    re.I)
# A Credit or Artist that says the uploader took the picture.
OWN_WORK_RE = re.compile(r"^(?:own work\b|self[- ]?photographed\b|self$)", re.I)
# A Commons account name the credit may fall back to: not an IP address.
IP_RE = re.compile(r"^(?:\d{1,3}(?:\.\d{1,3}){3}|[0-9a-f:]+:[0-9a-f:]*)$", re.I)


def _clean_artist(a):
    a = re.sub(r"https?://\S+", "", a)
    a = re.sub(r"^[^:]{1,120}\.(?:jpe?g|png|tiff?)\s*:\s*", "", a, flags=re.I)
    m = re.match(r"^(?:The )?[Oo]riginal uploader was (.+?) at ([\w.]+?)(?: Wikipedia|\.wikipedia)\b", a)
    if m:
        a = "%s (%s Wikipedia)" % (m.group(1), m.group(2).split(".")[0])
    a = re.split(r"\s+derivative work:", a, maxsplit=1)[0]
    a = re.sub(r"\((?:There are \d+ Pictures in my Category)\)|See also Toolserver", "", a)
    a = re.sub(r"\((?:talk|Website|website)\)", "", a)
    a = re.sub(r"^(?:User:|Photographer:\s*)", "", a.strip())
    a = " ".join(a.split()).strip(" ,;-/")
    if a.startswith("(") and a.endswith(")") and a.count("(") == 1:
        a = a[1:-1].strip()
    return a


def no_author(a):
    """True if a cleaned credit names nobody ("own work", "unknown", "")."""
    return bool(NO_AUTHOR_RE.fullmatch(a.strip(" .,;:-/()[]")))


def own_work(meta):
    """True if Commons' Credit or Artist says the uploader made the file."""
    return any(OWN_WORK_RE.match(meta_value(meta, k).strip(" .,;:-/()[]")) for k in ("Credit", "Artist"))


def artist_of(meta, uploader=None):
    """The author as one short line of plain text, or "" if Commons names
    none. Commons' Artist field is free HTML; the usual clutter is taken off:
    links written out, "The original uploader was X at Y Wikipedia", and the
    "File.jpg: " prefix and "derivative work: Y" a derivative file carries.
    Boilerplate that names nobody ("own work", "unknown", "anonymous", "see
    below") is no author. For an own-work file only, the file's first
    uploader (`uploader`, from imageinfo's user) is its author and is named
    instead; anything else with no author is ""."""
    a = _clean_artist(meta_value(meta, "Artist") or meta_value(meta, "Credit"))
    if not no_author(a):
        return a
    up = " ".join((uploader or "").split())
    if up and own_work(meta) and not IP_RE.match(up) and not no_author(up):
        return up
    return ""


def refusal(file, info):
    """Why this Commons file can't be a type photo, or None if it can.
    `info` is one imageinfo entry: mime, thumburl, descriptionurl and
    extmetadata."""
    meta = info.get("extmetadata") or {}
    licence = meta_value(meta, "LicenseShortName")
    if not licence:
        return "no licence"
    if not licence_ok(licence):
        return "licence %s" % licence
    if meta_value(meta, "Restrictions"):
        return "restrictions %s" % meta_value(meta, "Restrictions")
    mime = info.get("mime") or ""
    if mime not in RASTER_MIME or file.lower().endswith((".svg", ".gif", ".pdf")):
        return "not a photo (%s)" % (mime or "no type")
    if DRAWING_RE.search(file) or DRAWING_RE.search(meta_value(meta, "Categories")):
        return "a drawing, not a photo"
    if INSIDE_RE.search(file) or INSIDE_DESC_RE.search(meta_value(meta, "ImageDescription")):
        return "the inside or a model, not the aircraft"
    if not artist_of(meta, info.get("user")) and not free_of_credit(licence):
        return "no author to credit"
    if not licence_url(licence, meta_value(meta, "LicenseUrl")):
        return "no licence page"
    thumb = info.get("thumburl") or ""
    if not re.match(r"^https://(?:upload|thumb)\.wikimedia\.org/", thumb):
        return "no thumbnail"
    if not (info.get("descriptionurl") or "").startswith("https://commons.wikimedia.org/wiki/File:"):
        return "no file page"
    return None


PD_URL = "https://commons.wikimedia.org/wiki/Commons:Copyright_tags/Public_domain"
CC0_URL = "https://creativecommons.org/publicdomain/zero/1.0/"


def licence_url(licence, given):
    """The licence's own page: the one Commons gives if it is https, else a
    standing one for CC0 and public domain."""
    given = given.replace("http://", "https://", 1)
    if given.startswith("https://"):
        parts = urllib.parse.urlsplit(given)
        return urllib.parse.urlunsplit(parts._replace(netloc=parts.netloc.lower()))
    if licence.startswith("CC0"):
        return CC0_URL
    if licence.lower().startswith(("public domain", "pd")):
        return PD_URL
    return ""


def entry(title, qid, file, info):
    """The table's record for a kept file."""
    meta = info.get("extmetadata") or {}
    licence = meta_value(meta, "LicenseShortName")
    artist = artist_of(meta, info.get("user")) or "Unknown author"
    if len(artist) > ARTIST_MAX:
        artist = artist[:ARTIST_MAX - 1].rstrip() + "…"
    thumb = info["thumburl"].split("?", 1)[0]  # the tracking query is not needed
    return {
        "title": title,
        "qid": qid,
        "file": file,
        "thumb": thumb,
        "artist": artist,
        "licence": licence,
        "licenceUrl": licence_url(licence, meta_value(meta, "LicenseUrl")),
        "page": info["descriptionurl"],
    }


class Offline(Exception):
    """--check asked for something the cache doesn't hold."""


class Client:
    """GET JSON from the Wikimedia APIs, politely, through a cache."""

    def __init__(self, cache, refresh=False, offline=False):
        self.cache = pathlib.Path(cache)
        if not offline:
            self.cache.mkdir(parents=True, exist_ok=True)
        self.refresh = refresh and not offline
        self.offline = offline
        self.last = 0.0
        self.asked = 0

    def get(self, base, **q):
        q.update(format="json", formatversion="2")
        url = base + "?" + urllib.parse.urlencode(sorted(q.items()))
        path = self.cache / (hashlib.sha256(url.encode()).hexdigest()[:32] + ".json")
        if path.exists() and not self.refresh:
            return json.loads(path.read_text(encoding="utf-8"))
        if self.offline:
            raise Offline("not in the cache: %s" % url)
        wait = 5.0
        for attempt in range(6):
            pause = GAP_S - (time.monotonic() - self.last)
            if pause > 0:
                time.sleep(pause)
            self.last = time.monotonic()
            self.asked += 1
            req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
            try:
                with urllib.request.urlopen(req, timeout=30) as r:
                    body = r.read()
                doc = json.loads(body)
                if isinstance(doc, dict) and (doc.get("error") or {}).get("code") in ("ratelimited", "maxlag"):
                    raise urllib.error.HTTPError(url, 429, "rate limited", {}, None)
                path.write_bytes(body)
                return doc
            except urllib.error.HTTPError as e:
                if e.code != 429 and e.code < 500:
                    raise
                after = (e.headers or {}).get("Retry-After") if e.headers else None
                delay = float(after) if after and str(after).isdigit() else wait
                print("  %s, waiting %d s" % (e.code, delay), file=sys.stderr)
                time.sleep(delay)
                wait = min(wait * 2, 300)
        raise RuntimeError("gave up on %s" % url)


def images_of(claims):
    """An item's P18 files, preferred rank first, deprecated ones left out."""
    order = {"preferred": 0, "normal": 1}
    files = []
    for c in claims.get("P18") or []:
        if c.get("rank") in order:
            v = ((c.get("mainsnak") or {}).get("datavalue") or {}).get("value")
            if isinstance(v, str):
                files.append((order[c["rank"]], len(files), v))
    return [f for _, _, f in sorted(files)]


def category_of(claims):
    for c in claims.get("P373") or []:
        v = ((c.get("mainsnak") or {}).get("datavalue") or {}).get("value")
        if isinstance(v, str):
            return v
    return None


def items(client, titles):
    """enwiki article -> (qid, P18 files, Commons category, resolved title)."""
    found = {}
    titles = sorted(set(titles))
    for i in range(0, len(titles), BATCH):
        d = client.get(WIKIDATA, action="wbgetentities", sites="enwiki",
                       titles="|".join(titles[i:i + BATCH]), props="claims|sitelinks",
                       sitefilter="enwiki")
        ents = d.get("entities") or {}
        for e in (ents.values() if isinstance(ents, dict) else ents):
            if "missing" in e or "sitelinks" not in e:
                continue
            t = e["sitelinks"]["enwiki"]["title"]
            claims = e.get("claims") or {}
            found[t] = (e["id"], images_of(claims), category_of(claims))
    # The API answers with the article's own title; a redirect in TYPES
    # comes back normalised, so match loosely as well.
    loose = {t.lower().replace("-", " "): t for t in found}
    out = {}
    for t in titles:
        key = t if t in found else loose.get(t.lower().replace("-", " "))
        if key:
            out[t] = found[key] + (key,)
    return out


def imageinfo(client, files):
    """Commons file name -> its imageinfo entry."""
    out = {}
    files = sorted(set(files))
    for i in range(0, len(files), BATCH):
        d = client.get(COMMONS, action="query", prop="imageinfo",
                       iiprop="url|mime|extmetadata", iiurlwidth=str(WIDTH),
                       iiextmetadatafilter="LicenseShortName|LicenseUrl|Artist|Credit|Restrictions|Categories|ImageDescription",
                       titles="|".join("File:" + f for f in files[i:i + BATCH]))
        q = d.get("query") or {}
        names = {n["to"]: n["from"] for n in q.get("normalized") or []}
        for p in q.get("pages") or []:
            ii = p.get("imageinfo")
            if not ii:
                continue
            title = names.get(p["title"], p["title"])
            out[title[5:].replace("_", " ")] = ii[0]
            out[p["title"][5:].replace("_", " ")] = ii[0]
    return out


def uploaders(client, files):
    """Commons file name -> the account that first uploaded it (the oldest
    entry of its upload history), asked only for own-work files that name
    no author. One file a request, so its whole history comes in one answer."""
    out = {}
    for f in sorted(set(files)):
        d = client.get(COMMONS, action="query", prop="imageinfo", iiprop="user", iilimit="max",
                       titles="File:" + f)
        if d.get("continue"):
            continue  # a history too long for one answer: no uploader, so no credit
        q = d.get("query") or {}
        names = {n["to"]: n["from"] for n in q.get("normalized") or []}
        for p in q.get("pages") or []:
            ii = p.get("imageinfo") or []
            if not ii or "userhidden" in ii[-1] or not isinstance(ii[-1].get("user"), str):
                continue
            title = names.get(p["title"], p["title"])
            out[title[5:].replace("_", " ")] = ii[-1]["user"]
            out[p["title"][5:].replace("_", " ")] = ii[-1]["user"]
    return out


def build(client, report=False):
    found = items(client, TYPES.values())
    wanted = []
    for code, title in TYPES.items():
        if title in found:
            wanted += [OVERRIDES[code]] if OVERRIDES.get(code) else found[title][1]
    info = imageinfo(client, [f.replace("_", " ") for f in wanted])
    # An own-work file whose credit names nobody is credited to its uploader.
    nameless = [f for f, i in info.items()
                if not artist_of(i.get("extmetadata") or {}) and own_work(i.get("extmetadata") or {})]
    if nameless:
        users = uploaders(client, nameless)
        info = {f: dict(i, user=users[f]) if f in users else i for f, i in info.items()}
    per_title = {}
    for t in TYPES.values():
        per_title[t] = per_title.get(t, 0) + 1
    table, left_out = {}, {}
    for code, title in sorted(TYPES.items()):
        if title not in found:
            left_out[code] = "no Wikidata item for %r" % title
            continue
        qid, files, _, resolved = found[title]
        if code in OVERRIDES and OVERRIDES[code] is None:
            left_out[code] = "left out by hand"
            continue
        candidates = [OVERRIDES[code]] if code in OVERRIDES else files
        why = "no P18"
        for f in candidates:
            f = f.replace("_", " ")
            i = info.get(f)
            if not i:
                why = "no imageinfo for %s" % f
                continue
            why = refusal(f, i)
            if why is None:
                table[code] = entry(resolved, qid, f, i)
                if per_title[title] > 1:
                    table[code]["family"] = True
                break
        else:
            left_out[code] = why
    if report:
        for code, why in sorted(left_out.items()):
            print("left out %-5s %s: %s" % (code, TYPES[code], why), file=sys.stderr)
    return table, left_out


def dump(table):
    """One code a line, keys sorted, so a change shows as a readable diff."""
    lines = ['{', '  "v": 1,',
             '  "source": "Wikidata (CC0) and Wikimedia Commons; each picture under its own licence, shown with its credit. Built by scripts/type-photos.py.",',
             '  "types": {']
    codes = sorted(table)
    for n, code in enumerate(codes):
        rec = json.dumps(table[code], ensure_ascii=False, sort_keys=True)
        lines.append('    %s: %s%s' % (json.dumps(code), rec, "," if n < len(codes) - 1 else ""))
    lines += ['  }', '}', '']
    return "\n".join(lines)


def candidates(client, code):
    """The files in a type's Commons category, with what refusal() says."""
    title = TYPES[code]
    found = items(client, [title])
    if title not in found or not found[title][2]:
        print("%s: no Commons category" % code)
        return
    cat = found[title][2]
    d = client.get(COMMONS, action="query", generator="categorymembers",
                   gcmtitle="Category:" + cat, gcmtype="file", gcmlimit="50",
                   prop="imageinfo", iiprop="url|mime|extmetadata", iiurlwidth=str(WIDTH),
                   iiextmetadatafilter="LicenseShortName|LicenseUrl|Artist|Credit|Restrictions|Categories|ImageDescription")
    print("Category:%s" % cat)
    for p in (d.get("query") or {}).get("pages") or []:
        ii = (p.get("imageinfo") or [None])[0]
        if not ii:
            continue
        f = p["title"][5:]
        why = refusal(f, ii)
        lic = meta_value(ii.get("extmetadata") or {}, "LicenseShortName")
        print("%s  %-14s %s" % ("ok  " if why is None else "no  ", lic[:14], f))


def main(argv):
    ap = argparse.ArgumentParser(
        prog="type-photos.py",
        description="Build shared/type-photos.json from Wikidata and Wikimedia Commons (#216).")
    ap.add_argument("--cache", type=pathlib.Path,
                    default=pathlib.Path(tempfile.gettempdir()) / "stratoscan-type-photos-cache",
                    help="folder of cached API answers (never in the repository)")
    ap.add_argument("--refresh", action="store_true", help="ask again even for what the cache holds")
    ap.add_argument("--report", action="store_true", help="say why each code was left out")
    ap.add_argument("--candidates", metavar="CODE", help="list the files in CODE's Commons category and stop")
    ap.add_argument("--out", type=pathlib.Path, default=OUT, help="where to write the table")
    ap.add_argument("--check", action="store_true",
                    help="rebuild from the cache only, with no network, and fail if the table would change")
    args = ap.parse_args(argv)
    if args.candidates is not None and args.candidates not in TYPES:
        ap.error("unknown type code %r" % args.candidates)
    if args.check:
        client = Client(args.cache, offline=True)
        try:
            table, left_out = build(client, report=args.report)
        except Offline as e:
            print("type-photos --check: the cache is missing an answer (%s)" % e, file=sys.stderr)
            return 1
        want = dump(table)
        have = args.out.read_text(encoding="utf-8") if args.out.exists() else ""
        if want != have:
            print("type-photos --check: %s is not what the cache builds; run without --check" % args.out,
                  file=sys.stderr)
            return 1
        print("%s matches the cache (%d of %d codes)" % (args.out, len(table), len(TYPES)), file=sys.stderr)
        return 0
    client = Client(args.cache, refresh=args.refresh)
    if args.candidates is not None:
        candidates(client, args.candidates)
        return 0
    table, left_out = build(client, report=args.report)
    args.out.write_text(dump(table), encoding="utf-8")
    print("%d of %d codes have a type photo, %d left out, %d requests made"
          % (len(table), len(TYPES), len(left_out), client.asked), file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
