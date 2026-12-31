#!/usr/bin/env python3
"""The app's airport list, cut from deploy/airports.json (2026-12-17, #211).

The app finds an airport or a city on the phone ("Go to a place"), and picks
where the map opens when it has no location, from its own copy of the
OurAirports table (public domain) the radar's setup uses. The radar's copy
is 560 KB of JSON; this keeps what the app needs, a line an airport:

    IATA, ICAO, name, city, state or province, country, lat, lon, size,
    known as, also

separated by tabs and sorted, so a new table shows as a readable diff. The
size is L or M, or C for the main one of a city that has several. The last
two, often empty, are the app's own (KNOWN, ALSO, MAIN below): the table
files an airport under the suburb it stands in, and in English. A field with
neither an IATA nor an ICAO code (five in the 2026 table: two wrong copies
of Edmonton, an old Nabire, a closed Padang, an airstrip) is left out. Positions are to a thousandth of a degree, about 100 m.

Run after deploy/airports.json changes:

    python3 scripts/app-airports.py            # writes the app's copy, and KNOWN,
                                               # ALSO and MAIN into the radar's
    python3 scripts/app-airports.py --check    # says whether it is up to date

tests/test_app_no_fix.py fails when the two differ.
"""
import json
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
SOURCE = ROOT / "deploy" / "airports.json"
DATASET = ROOT / "ios" / "StratoScan" / "App" / "Assets.xcassets" / "Airports.dataset"
TABLE = DATASET / "airports.tsv"
CONTENTS = DATASET / "Contents.json"

# What people call the place an airport is for, where the table has the suburb
# it stands in (Athens is under Spata-Artemida), or a name with more to it.
# Shown on the map and in the results; the table's own city is still found.
KNOWN = {
    # Europe
    "ATH": "Athens", "BRU": "Brussels", "OST": "Ostend", "LGG": "Liège", "GRZ": "Graz", "KLU": "Klagenfurt",
    "LUG": "Lugano", "BSL": "Basel", "OSR": "Ostrava", "CGN": "Cologne", "FKB": "Karlsruhe", "FMO": "Münster",
    "KSF": "Kassel", "LEJ": "Leipzig", "PAD": "Paderborn", "FRA": "Frankfurt", "HHN": "Frankfurt", "LIL": "Lille",
    "LYS": "Lyon", "MPL": "Montpellier", "MRS": "Marseille", "TLS": "Toulouse", "EDI": "Edinburgh",
    "NCL": "Newcastle", "NOC": "Knock", "IOM": "Isle of Man", "ACE": "Lanzarote", "FUE": "Fuerteventura",
    "LPA": "Gran Canaria", "MAH": "Menorca", "OVD": "Asturias", "RMU": "Murcia", "CFU": "Corfu", "CHQ": "Chania",
    "JTR": "Santorini", "KGS": "Kos", "VOL": "Volos", "ZAG": "Zagreb", "BNX": "Banja Luka", "TZL": "Tuzla",
    "BGY": "Bergamo", "LIN": "Milan", "MXP": "Milan", "FLR": "Florence", "GOA": "Genoa", "NAP": "Naples",
    "TRN": "Turin", "TRS": "Trieste", "VCE": "Venice", "VRN": "Verona", "TIA": "Tirana", "SKP": "Skopje",
    "MLA": "Malta", "KRK": "Kraków", "WMI": "Warsaw", "RZE": "Rzeszów", "OTP": "Bucharest", "CLJ": "Cluj-Napoca",
    "LJU": "Ljubljana", "NYO": "Stockholm", "VST": "Västerås", "GOT": "Gothenburg", "EVE": "Harstad/Narvik",
    "KUO": "Kuopio", "OUL": "Oulu", "TMP": "Tampere", "PRN": "Pristina", "KUT": "Kutaisi",
    "IAR": "Yaroslavl", "VVO": "Vladivostok", "ADB": "Izmir", "COV": "Adana", "SAW": "Istanbul",
    # Asia and the Pacific
    "TPE": "Taipei", "NRT": "Tokyo", "NGO": "Nagoya", "FSZ": "Shizuoka", "IBR": "Ibaraki", "KCZ": "Kochi",
    "SDJ": "Sendai", "YNY": "Yangyang", "CJU": "Jeju", "MFM": "Macau", "LXA": "Lhasa", "XNN": "Xining",
    "HUN": "Hualien", "MZG": "Penghu", "CYI": "Chiayi", "KNH": "Kinmen", "SWA": "Shantou", "KUL": "Kuala Lumpur",
    "SZB": "Kuala Lumpur", "DPS": "Bali", "KNO": "Medan", "BDJ": "Banjarmasin", "DJJ": "Jayapura", "LOP": "Lombok",
    "CEB": "Cebu", "CRK": "Clark", "ILO": "Iloilo", "SFS": "Subic Bay", "CGY": "Cagayan de Oro", "TAG": "Bohol",
    "CXR": "Nha Trang", "PQC": "Phu Quoc", "USM": "Koh Samui", "KOS": "Sihanoukville", "DXN": "Noida",
    "GOI": "Goa", "GOX": "Goa", "SAG": "Shirdi", "HWR": "Ludhiana", "BWA": "Bhairahawa", "GWD": "Gwadar",
    "ISB": "Islamabad", "HEA": "Herat", "EBL": "Erbil", "KIH": "Kish", "DMM": "Dammam", "MCT": "Muscat",
    "RSI": "Red Sea", "NUM": "Neom", "UKK": "Oskemen", "IKU": "Issyk-Kul", "MCY": "Sunshine Coast", "NTL": "Newcastle",
    "GUM": "Guam", "PPT": "Tahiti", "TRW": "Tarawa", "ROR": "Palau", "HAQ": "Hanimaadhoo",
    # Africa
    "SPX": "Giza", "GJL": "Jijel", "ORN": "Oran", "TLM": "Tlemcen", "BEM": "Beni Mellal", "OUD": "Oujda",
    "FEZ": "Fez", "NDR": "Nador", "DJE": "Djerba", "LLW": "Lilongwe", "JRO": "Kilimanjaro", "MRU": "Mauritius",
    "RUN": "Réunion", "SEZ": "Seychelles", "BVC": "Boa Vista", "SID": "Sal", "VXE": "São Vicente",
    "ENU": "Enugu",
    # the Americas
    "BRC": "Bariloche", "TUC": "Tucumán", "MVD": "Montevideo", "ESM": "Esmeraldas", "UYU": "Uyuni",
    "IPC": "Easter Island", "BJX": "León", "SJD": "Los Cabos", "VRA": "Varadero", "RTB": "Roatán", "CAY": "Cayenne",
    "ANU": "Antigua", "AUA": "Aruba", "BON": "Bonaire", "CUR": "Curaçao", "UVF": "Saint Lucia", "SKB": "Saint Kitts",
    "STT": "Saint Thomas", "EIS": "Tortola", "TAB": "Tobago", "GCM": "Grand Cayman", "BDA": "Bermuda",
    "IAD": "Washington", "CVG": "Cincinnati", "PVD": "Providence", "PIE": "Clearwater", "TYS": "Knoxville",
    "SNA": "Orange County", "HNL": "Honolulu",
}
# Other names people type for it: in its own language, an older one, a short
# one, or the city it also serves. "/" between two. "Saint" and "St" are one
# to the search already, as are accents and capitals.
ALSO = {
    "MUC": "München", "CGN": "Köln/Bonn", "NUE": "Nürnberg", "HAJ": "Hanover", "FKB": "Baden-Baden", "LEJ": "Halle",
    "VIE": "Wien", "PRG": "Praha", "ZRH": "Zürich", "GVA": "Genève/Genf", "BRN": "Berne",
    "BSL": "Bâle/Mulhouse", "BRU": "Bruxelles/Brussel", "ANR": "Antwerpen/Anvers", "OST": "Oostende/Bruges/Brugge", "LGG": "Luik",
    "CPH": "København", "GOT": "Göteborg", "HEL": "Helsingfors", "TKU": "Åbo",
    "LIS": "Lisboa", "OPO": "Oporto", "FAO": "Algarve", "FNC": "Madeira", "PDL": "Azores/Açores",
    "SVQ": "Sevilla", "PMI": "Mallorca/Majorca", "MAH": "Minorca",
    "FCO": "Roma", "CIA": "Roma", "MXP": "Milano", "LIN": "Milano", "BGY": "Milan/Milano", "NAP": "Napoli", "FLR": "Firenze",
    "VCE": "Venezia", "TSF": "Venice/Venezia", "TRN": "Torino", "GOA": "Genova", "SUF": "Calabria", "CTA": "Sicily/Sicilia",
    "PMO": "Sicily/Sicilia", "CAG": "Sardinia/Sardegna", "OLB": "Sardinia/Sardegna",
    "WAW": "Warszawa", "WMI": "Warszawa", "KRK": "Cracow",
    "OTP": "București", "BBU": "București", "BEG": "Beograd/Београд", "SOF": "София",
    "RMO": "Kishinev", "MSQ": "Мінск/Минск", "ATH": "Athina/Αθήνα", "SKG": "Salonica/Θεσσαλονίκη", "HER": "Crete/Iraklio",
    "CHQ": "Crete", "SVO": "Moskva/Москва", "DME": "Moskva/Москва", "VKO": "Moskva/Москва", "ZIA": "Moskva/Москва",
    "LED": "Sankt-Peterburg/Санкт-Петербург", "DUB": "Baile Átha Cliath", "IST": "Constantinople/İstanbul",
    "ADB": "İzmir", "COV": "Mersin", "TLV": "תל אביב", "CAI": "القاهرة", "SPX": "Cairo", "DXB": "دبي", "AUH": "أبوظبي",
    "JED": "Mecca/Makkah/Jidda", "ALG": "Alger", "TNG": "Tanger", "RAK": "Marrakech", "FEZ": "Fès",
    "HND": "東京", "NRT": "東京/成田", "KIX": "大阪", "ITM": "大阪", "NGO": "名古屋", "CTS": "札幌", "FUK": "福岡", "OKA": "Okinawa/沖縄",
    "ICN": "서울", "GMP": "서울", "PUS": "Pusan/부산", "CJU": "제주",
    "PEK": "Peking/北京", "PKX": "Peking/北京", "PVG": "上海", "SHA": "上海", "CAN": "Canton/广州", "SZX": "深圳",
    "CTU": "成都", "TFU": "成都", "XIY": "Xian/西安", "URC": "Urumqi", "HKG": "香港", "MFM": "Macao/澳門", "TPE": "Taibei/台北/臺北", "TSA": "Taibei/台北/臺北",
    "BLR": "Bangalore", "BOM": "Bombay", "NMI": "Bombay/Mumbai", "MAA": "Madras", "CCU": "Calcutta", "DEL": "Delhi", "DXN": "Delhi", "COK": "Cochin",
    "TRV": "Trivandrum", "TRZ": "Trichy", "CCJ": "Kozhikode", "IXE": "Mangalore", "VNS": "Benares", "VTZ": "Vizag",
    "SGN": "Saigon/Sài Gòn", "HAN": "Hà Nội", "DAD": "Đà Nẵng", "RGN": "Rangoon", "BKK": "กรุงเทพ", "DMK": "กรุงเทพ",
    "DPS": "Denpasar", "SOC": "Solo", "UPG": "Ujung Pandang", "PPT": "Papeete", "ROR": "Koror", "IPC": "Rapa Nui/Hanga Roa",
    "MEX": "Ciudad de México/CDMX", "NLU": "Ciudad de México/CDMX", "TLC": "Mexico City", "CUN": "Riviera Maya", "SJD": "Cabo San Lucas",
    "HAV": "La Habana", "BSB": "Brasilia", "UVF": "St Lucia", "HNL": "Oahu", "OGG": "Maui", "KOA": "Kona/Big Island", "LIH": "Kauai",
    "JFK": "NYC", "LGA": "NYC", "EWR": "NYC/New York", "LAX": "LA", "BUR": "Los Angeles", "SNA": "Los Angeles/John Wayne", "ONT": "Los Angeles",
    "SFO": "SF", "OAK": "San Francisco", "SJC": "Silicon Valley",
    "DCA": "Washington DC/DC/Reagan", "IAD": "Washington DC/DC", "BWI": "Washington DC/DC", "PHL": "Philly", "MSP": "Saint Paul/Twin Cities",
    "PIE": "Saint Petersburg/Tampa", "DFW": "Dallas/Fort Worth", "FLL": "Miami", "DJT": "Palm Beach/PBI", "LAS": "Vegas", "MSY": "NOLA",
    "YQB": "Québec City", "YTZ": "Toronto", "PLZ": "Port Elizabeth", "MQP": "Nelspruit/Kruger", "JRO": "Arusha",
}
# The one a city's name means first, of several as large: where the Search key
# goes, and where a first launch in its time zone opens.
MAIN = set("""LHR CDG FCO MXP FRA BER BRU ARN WAW OTP SVO IST VCE TFS BFS LED GLA
    JFK ORD LAX SFO DCA IAH DFW MIA MSP YYZ YUL MEX GRU GIG EZE BOG SCL
    HND KIX NGO CTS ICN PEK PVG TFU TPE BKK CGK KUL DEL BOM GOI IKA AMM DXB CMB CAI MEL JNB LAD""".split())
# What the table has wrong where it would be seen.
CITY_FIX = {"CXR": "Cam Ranh"}


def contents():
    return json.dumps({
        "data": [{"filename": TABLE.name, "idiom": "universal", "universal-type-identifier": "public.plain-text"}],
        "info": {"author": "xcode", "version": 1},
    }, indent=2) + "\n"


def table(source=SOURCE):
    doc = json.loads(source.read_text(encoding="utf-8"))
    rows = []
    own = {a["code"]: a["size"] for a in doc["airports"]}
    gone = sorted(c for c in set(KNOWN) | set(ALSO) | MAIN | set(CITY_FIX) if c not in own)
    small = sorted(c for c in MAIN if own.get(c) == "medium")
    if gone or small:
        raise SystemExit("not in deploy/airports.json: %s; named as main but medium: %s" % (gone, small))
    for a in doc["airports"]:
        iata = a["code"] if re.fullmatch(r"[A-Z0-9]{3}", a["code"]) else ""
        icao = a["icao"] if re.fullmatch(r"[A-Z]{4}", a["icao"]) else ""
        if not iata and not icao:
            continue
        size = "C" if iata in MAIN else "L" if a["size"] == "large" else "M"
        row = [iata, icao, a["name"], CITY_FIX.get(iata, a["city"]), a["state"], a["country"],
               "%.3f" % a["lat"], "%.3f" % a["lon"], size,
               KNOWN.get(iata, ""), ALSO.get(iata, "")]
        row = [" ".join(c.split()) for c in row]        # no tab or line break of its own
        rows.append(row)
    rows.sort(key=lambda r: (r[0] or r[1], r[1]))
    head = "# %s. Written by scripts/app-airports.py; don't edit.\n" % doc["_source"]
    return head + "".join("\t".join(r) + "\n" for r in rows)


def named(source=SOURCE):
    """deploy/airports.json with the same names in it (`known`, `also`,
    `main`), for the search on the radar's screen (#291)."""
    doc = json.loads(source.read_text(encoding="utf-8"))
    for a in doc["airports"]:
        for k in ("known", "also", "main"):
            a.pop(k, None)
        code = a["code"]
        a.update({k: v for k, v in (("known", KNOWN.get(code)), ("also", ALSO.get(code)), ("main", code in MAIN)) if v})
    return json.dumps(doc, separators=(",", ":"))


def main():
    want = {TABLE: table(), CONTENTS: contents(), SOURCE: named()}
    if "--check" in sys.argv[1:]:
        old = [p.name for p, text in want.items() if not p.is_file() or p.read_text(encoding="utf-8") != text]
        print("the app's airports match deploy/airports.json" if not old
              else "out of date: %s. Run python3 scripts/app-airports.py" % ", ".join(old))
        return 1 if old else 0
    DATASET.mkdir(parents=True, exist_ok=True)
    for p, text in want.items():
        p.write_text(text, encoding="utf-8")
    print("%s: %d airports, %d KB" % (TABLE.relative_to(ROOT), want[TABLE].count("\n") - 1, len(want[TABLE].encode()) // 1024))
    return 0


if __name__ == "__main__":
    sys.exit(main())
