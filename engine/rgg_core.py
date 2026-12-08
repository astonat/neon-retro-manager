# RomGoGetter v0.18.2 Community Edition (unofficial fork)
# Copyright (c) 2026 Shoko
# MIT License — see LICENSE file for details
# https://github.com/shokoe/RomGoGetter
# Community fork: https://github.com/Monkey85/RomGoGetter
# Modified version based on RomGoGetter v0.18; original credits and license retained.
#
# 1G1R ROM downloader and curator for archive.org, lolroms.com and compatible sources.
# Runtime settings, groups and aria2c.exe are stored in the data/ directory.

import sys
import os
import gzip
import hashlib
import queue
from urllib.parse import urljoin, urlsplit, urlunsplit, unquote, quote
from html.parser import HTMLParser
import html
import json
import re
import shutil
import threading
import time
import xml.etree.ElementTree as ET
import urllib.request
import urllib.error
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from urllib.parse import unquote, quote


import socket
socket.setdefaulttimeout(30)

FIRST_PAREN_PATTERN = re.compile(r'^\s*[^(]*\(([^)]+)\)')
REST_PAREN_PATTERN  = re.compile(r'\(([^)]+)\)')
LANG_PATTERN        = re.compile(r'^[A-Z][a-z]([,+][A-Z][a-z])*$')
REV_PATTERN         = re.compile(r'\([Rr]ev ?([^)]*)\)')

DISC_PATTERN        = re.compile(r'\(Dis[ck]\s*\d+\)', re.IGNORECASE)
SIZE_PATTERN        = re.compile(r'([\d.]+)\s*(K|M|G)', re.IGNORECASE)
TITLE_PATTERN       = re.compile(r'Files for\s+(.+)', re.IGNORECASE)
WESTERN = {
    'USA', 'US', 'U', 'Europe', 'EUR', 'E', 'Australia', 'AUS',
    'Canada', 'CAN', 'UK', 'France', 'FRA', 'Germany', 'GER',
    'Spain', 'SPA', 'Italy', 'ITA', 'Netherlands', 'HOL',
    'Sweden', 'SWE', 'Brazil', 'BRA',
}
ENGLISH_COUNTRIES = {
    'USA', 'US', 'U', 'UK', 'Europe', 'EUR', 'E',
    'Australia', 'AUS', 'Canada', 'CAN',
    'New Zealand', 'NZ', 'Ireland', 'IRE',
}
EXCLUDE_ATTRIBUTES  = {'Demo', 'Cheat', 'Kiosk', 'Beta', 'Alpha', 'Proto', 'Prototype', 'Sample', 'Update'}
EXCLUDE_TITLE_WORDS = {'Magazine', 'Demo Disk', 'Demo Disc', 'Bonus Disk', 'Bonus Disc',
                       'Covermount', 'OXM', 'Tips', 'Tricks'}
NON_GAME_EXTS = {
    '.xml', '.json', '.txt', '.nfo', '.dat', '.csv', '.html', '.htm',
    '.jpg', '.jpeg', '.png', '.gif', '.bmp', '.webp', '.tga', '.svg',
    '.pdf', '.doc', '.docx', '.xls', '.xlsx',
    '.sqlite', '.db', '.ini', '.cfg', '.log',
    '.torrent', '.nzb',
    '.mp3', '.mp4', '.avi', '.mkv', '.mov', '.flac', '.ogg', '.wav', '.m4a',
    '.tmp', '.bak', '.lnk', '.url', '.exe', '.dll', '.so',
}
CHUNK_SIZE    = 1024 * 1024
MAX_PARALLEL  = 3
MAX_RETRIES   = 3
STUCK_TIMEOUT = 60

APP_NAME      = 'RomGoGetter'
APP_VER       = 'v0.18.3 Community Edition'
if os.environ.get('NEON_APP_ROOT'):
    APP_DIR = os.environ['NEON_APP_ROOT']
elif getattr(sys, 'frozen', False):
    APP_DIR = os.path.dirname(sys.executable)
else:
    APP_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if os.environ.get('NEON_DATA_DIR'):
    DATA_DIR = os.environ['NEON_DATA_DIR']
else:
    DATA_DIR = os.path.join(APP_DIR, 'data')
SETTINGS_FILE = os.path.join(DATA_DIR, f'{APP_NAME}_settings.json')
GROUPS_FILE   = os.path.join(DATA_DIR, f'{APP_NAME}_groups.json')
DAT_GROUPS_FILE = os.path.join(DATA_DIR, f'{APP_NAME}_dat_groups.json')
ARIA2C_FILE   = os.path.join(DATA_DIR, 'aria2c.exe')


def _prepare_data_directory():
    """Set up data/ and gently migrate existing root-level files on first run.

    A file already present in data/ is NEVER overwritten.  Leave the old file
    in place if a move fails, so its contents are not lost.
    """
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
    except OSError as exc:
        print(f'[DATA] Unable to create {DATA_DIR}: {exc}', file=sys.stderr)
        return
    for filename in (f'{APP_NAME}_settings.json', f'{APP_NAME}_groups.json',
                     f'{APP_NAME}_dat_groups.json', 'aria2c.exe'):
        original = os.path.join(APP_DIR, filename)
        destination = os.path.join(DATA_DIR, filename)
        if os.path.isfile(original) and not os.path.exists(destination):
            try:
                shutil.move(original, destination)
            except OSError as exc:
                print(f'[DATA] Unable to move {original} to data/: {exc}', file=sys.stderr)


_prepare_data_directory()

BG      = '#1e1e1e'
BG2     = '#2d2d2d'
BG3     = '#383838'
FG      = '#ffffff'
FG2     = '#aaaaaa'
ACC     = '#0078d4'
GREEN   = '#4caf50'
RED     = '#ff6b6b'
YELLOW  = '#ffc107'
PURPLE  = '#b070f0'

# Font definitions — populated after Tk root is created via _init_fonts()
FONT    = None
FONT_SM = None
FONT_LG = None
FONT_XL = None
_BASE_FONT_SIZE = 10


# ── Settings ──────────────────────────────────────────────────────────────────

def load_settings() -> dict:
    try:
        if os.path.exists(SETTINGS_FILE):
            with open(SETTINGS_FILE, 'r', encoding='utf-8') as f:
                return json.load(f)
    except Exception:
        pass
    return {}


def save_settings(settings: dict):
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        with open(SETTINGS_FILE, 'w', encoding='utf-8') as f:
            json.dump(settings, f, indent=2)
    except Exception:
        pass


def load_groups() -> dict:
    try:
        if os.path.exists(GROUPS_FILE):
            with open(GROUPS_FILE, 'r', encoding='utf-8') as f:
                data = json.load(f)
                if isinstance(data, dict) and data:
                    return data
    except Exception:
        pass
    # Seed starter Direct-HTTPS Myrient groups for new/empty installs
    starter = {f'Myrient: {name}': [url] for name, url in MYRIENT_PRESETS.items()}
    save_groups(starter)
    return starter


def save_groups(groups: dict):
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        with open(GROUPS_FILE, 'w', encoding='utf-8') as f:
            json.dump(groups, f, indent=2)
    except Exception:
        pass


def load_dat_groups() -> dict:
    try:
        if os.path.exists(DAT_GROUPS_FILE):
            with open(DAT_GROUPS_FILE, 'r', encoding='utf-8') as f:
                return json.load(f)
    except Exception:
        pass
    return {}


def save_dat_groups(groups: dict):
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        with open(DAT_GROUPS_FILE, 'w', encoding='utf-8') as f:
            json.dump(groups, f, indent=2)
    except Exception:
        pass


# ── Formatting ────────────────────────────────────────────────────────────────

def parse_size_bytes(size_str: str) -> int:
    if not size_str:
        return 0
    try:
        return int(size_str.strip())
    except ValueError:
        pass
    m = SIZE_PATTERN.search(size_str)
    if not m:
        return 0
    value, unit = float(m.group(1)), m.group(2).upper()
    return int(value * {'K': 1024, 'M': 1024**2, 'G': 1024**3}[unit])


def format_size(total_bytes: int) -> str:
    for unit in ('B', 'KB', 'MB', 'GB', 'TB'):
        if total_bytes < 1024:
            return f"{total_bytes:.1f} {unit}"
        total_bytes /= 1024
    return f"{total_bytes:.1f} PB"


def format_eta(seconds: float) -> str:
    if seconds < 0 or seconds == float('inf'):
        return '--:--'
    seconds = int(seconds)
    h, rem = divmod(seconds, 3600)
    m, s   = divmod(rem, 60)
    if h: return f"{h}h{m:02d}m{s:02d}s"
    if m: return f"{m}m{s:02d}s"
    return f"{s}s"


def format_duration(seconds: float) -> str:
    seconds = int(seconds)
    h, rem = divmod(seconds, 3600)
    m, s   = divmod(rem, 60)
    if h: return f"{h}h{m:02d}m{s:02d}s"
    if m: return f"{m}m{s:02d}s"
    return f"{s}s"



# --- Filename language/region parser (Language Tester v0.4.1) ---
LANG_NAMES = {
 'En':'English','It':'Italian','Fr':'French','De':'German','Es':'Spanish','Gd':'Scottish Gaelic',
 'Ja':'Japanese','Pt':'Portuguese','Ko':'Korean','Zh':'Chinese','Ru':'Russian',
 'Nl':'Dutch','Sv':'Swedish','No':'Norwegian','Da':'Danish','Fi':'Finnish',
 'Pl':'Polish','Cs':'Czech','Sk':'Slovak','Hu':'Hungarian','Tr':'Turkish',
 'El':'Greek','Ar':'Arabic','He':'Hebrew','Hi':'Hindi','Th':'Thai',
 'Id':'Indonesian','Ms':'Malay','Vi':'Vietnamese','Ro':'Romanian',
 'Bg':'Bulgarian','Hr':'Croatian','Sr':'Serbian','Sl':'Slovenian',
 'Uk':'Ukrainian','Ca':'Catalan','Eu':'Basque','Gl':'Galician',
 'Et':'Estonian','Lv':'Latvian','Lt':'Lithuanian','Is':'Icelandic',
 'Fa':'Persian','La':'Latin','Eo':'Esperanto','Cy':'Welsh','Ga':'Irish',
 'Mt':'Maltese','Sq':'Albanian','Mk':'Macedonian','Sw':'Swahili',
 'Bn':'Bengali','Ta':'Tamil','Te':'Telugu','Ur':'Urdu','Uz':'Uzbek',
 'Az':'Azerbaijani','Be':'Belarusian','Ka':'Georgian','Hy':'Armenian',
 'Mn':'Mongolian','Ne':'Nepali','Si':'Sinhala','My':'Burmese',
 'Km':'Khmer','Lo':'Lao','Bo':'Tibetan','Af':'Afrikaans',
}
# Only explicit language code tokens, never an arbitrary substring of a title.
LANG_CODES = {k.lower(): k for k in LANG_NAMES}
LANG_ALIASES = {'jp':'Ja','jpn':'Ja','jap':'Ja','eng':'En','ita':'It','fra':'Fr',
 'fre':'Fr','ger':'De','deu':'De','spa':'Es','por':'Pt','rus':'Ru',
 'kor':'Ko','chi':'Zh','zho':'Zh','dut':'Nl','nld':'Nl',
 'nb':'No','nn':'No','nob':'No','nno':'No'}
REGION_LANG = {
 'italy': ('It',), 'france': ('Fr',), 'germany': ('De',),
 'spain': ('Es',), 'japan': ('Ja',), 'korea': ('Ko',),
 'china': ('Zh',), 'taiwan': ('Zh',), 'russia': ('Ru',),
 'brazil': ('Pt',), 'portugal': ('Pt',), 'netherlands': ('Nl',),
 'sweden': ('Sv',), 'norway': ('No',), 'denmark': ('Da',),
 'finland': ('Fi',), 'poland': ('Pl',), 'czech republic': ('Cs',),
 'hungary': ('Hu',), 'turkey': ('Tr',), 'greece': ('El',),
 'austria': ('De',), 'switzerland': (), 'belgium': (),
 'ukraine': ('Uk',), 'canada': (),
 'europe': ('En',), 'usa': ('En',), 'us': ('En',), 'world': ('En',),
 'uk': ('En',), 'united kingdom': ('En',), 'australia': ('En',),
 'asia': (), 'scandinavia': (), 'latin america': (),
 'hong kong': (), 'new zealand': ('En',),
}
REGION_DISPLAY = {'usa':'USA','us':'USA','uk':'UK','world':'World',
                  'europe':'Europe','japan':'Japan'}
NEUTRAL_RE = re.compile(r'^(?:rev(?:ision)?\s*\w*|v\d[\w. -]*|ver(?:sion)?\s*\S+|'
 r'\d{4}(?:-\d\d(?:-\d\d)?)?|disc\s*\d+|disk\s*\d+|side\s*\w+|'
 r'disc\s*\w+|track\s*\d+|set\s*\d+|part\s*\d+|'
 r'beta\b.*|alpha\b.*|proto\b.*|sample\b.*|demo\b.*|'
 r'kiosk\b.*|unl\b.*|unlicensed\b.*|pirate\b.*|'
 r'program\b.*|bonus\b.*|update\b.*|debug\b.*|'
 r'\d+\s*mbit|\d+\s*mb|\d+\s*kb|\d+\s*players?|' 
 r'\d+\s*in\s*1|b[0-9]+|a[0-9]+)$', re.I)
TAG_RE = re.compile(r'\(([^()]*)\)|\[([^\[\]]*)\]')
TRANS_RE = re.compile(r'(?i)^t[-+ ](?:english|italian|french|german|spanish|japanese|'
 r'portuguese|russian|eng|ita|fra|fre|ger|deu|spa|jap|jpn|por|rus|'
 r'en|it|fr|de|es|ja|pt|ru)\b')
TRANSLATION_NAME = {'english':'En','italian':'It','french':'Fr',
 'german':'De','spanish':'Es','japanese':'Ja','portuguese':'Pt','russian':'Ru'}
MAX_UNIQUE_TAGS = 150000
MAX_UNIQUE_COMBOS = 30000
MAX_SAMPLES = 25000
MAX_ANOMALIES = 25000
VALID_EXT = {'.dat','.xml','.txt'}
DATE_SUFFIX = re.compile(r'\s*\(20\d{6}(?:[-_]\d+)?\)\s*$')
STAMP_SUFFIX = re.compile(r'\s*\(20\d{6}[-_]\d{4,6}\)\s*$')
EXPORT_SUFFIX = re.compile(r'\s*\((?:parent[- /]?clone|p[/\-]c|dat|db export|db|aftermarket)\)\s*$', re.I)



def local_tag(tag):
    return tag.rsplit('}', 1)[-1].lower()


# Use only real language subtags. Bare arbitrary hyphenated words are NOT languages:
# [MS-DOS], (LA-2), (Hi-Tec), (SQ_ 2.0) must never match.
LANG_VARIANTS = {
 'en': {'us','gb','au','ca','uk'},
 'fr': {'fr','ca','be','ch'},
 'es': {'es','mx','xl','ar','cl','la'},
 'pt': {'pt','br'},
 'zh': {'hans','hant','cn','tw','hk','sg'},
 'de': {'de','at','ch'},
 'it': {'it','ch'},
 'ja': {'jp'},
}
FULL_LANG_NAMES = {name.casefold(): code for code,name in LANG_NAMES.items()}
# Avoid accepting broad arbitrary multi-word tags that happen to contain a language word.
TRANSLATION_MARKER = re.compile(r'(?i)^t[-+ ]\s*([a-z]{2,20})(?=$|\b|[-_+ ])')


def normalize_lang(token):
    raw = token.strip().replace('_','-').casefold()
    if raw in LANG_CODES:
        return LANG_CODES[raw]
    if raw in LANG_ALIASES:
        return LANG_ALIASES[raw]
    if raw in FULL_LANG_NAMES:
        return FULL_LANG_NAMES[raw]
    if '-' in raw:
        main, qual = raw.split('-', 1)
        if qual in LANG_VARIANTS.get(main, set()):
            return LANG_CODES[main]
    return None


def classify_tag(token):
    raw = token.strip()
    low = raw.casefold()
    if low in REGION_LANG:
        return 'region', REGION_DISPLAY.get(low, raw.title()), REGION_LANG[low]
    # Region lists such as (USA, Europe) are not language lists.
    region_parts = [p.strip() for p in raw.split(',')]
    if len(region_parts)>1 and all(p.casefold() in REGION_LANG for p in region_parts):
        return 'regions', tuple(REGION_DISPLAY.get(p.casefold(), p.title()) for p in region_parts), tuple(
            l for p in region_parts for l in REGION_LANG[p.casefold()])
    # Ambiguous, single two-letter tags may be technical markers. For example,
    # (MK) on Commodore disks means something other than Macedonian; do not
    # overrule a USA/Europe heuristic based on this alone. Inside an actual
    # language list, Mk remains an allowed language token.
    if low == 'mk':
        return 'ambiguous_language_code', raw, ()
    # Full language tag ONLY. Accept comma and plus as list separators,
    # including (fr+en,fr,de,es,it) and lowercase tags.
    parts = [p.strip() for p in re.split(r'[, +]+' , raw) if p.strip()]
    if parts and all(normalize_lang(p) for p in parts):
        return 'languages', tuple(dict.fromkeys(normalize_lang(p) for p in parts)), ()
    if low.startswith(('t-','t+','t ')):
        m = TRANSLATION_MARKER.match(raw)
        if m:
            c = TRANSLATION_NAME.get(m.group(1).casefold()) or normalize_lang(m.group(1))
            if c:
                return 'translation', (c,), ()
        return 'unresolved_translation', raw, ()
    if re.fullmatch(r'(?i)m\d+', raw):
        return 'ambiguous_multilingual', raw, ()
    if NEUTRAL_RE.fullmatch(raw):
        return 'other', raw, ()
    return 'unknown', raw, ()


def detect(filename):
    """Return (regions, languages, source, unknown_tags, translations, all_tags).
    Explicit language lists override regional heuristics; translations stay separate.
    """
    regions, explicit, inferred, translations = set(), set(), set(), set()
    unknown = []
    tags = [a or b for a,b in TAG_RE.findall(os.path.basename(filename.replace('\\','/')))]
    for tag in tags:
        kind,value,lang_hint = classify_tag(tag)
        if kind in ('region','regions'):
            vals = (value,) if kind=='region' else value
            regions.update(vals)
            inferred.update(lang_hint)
        elif kind=='languages':
            explicit.update(value)
        elif kind=='translation':
            translations.update(value)
        elif kind in ('unknown','unresolved_translation','ambiguous_multilingual','ambiguous_language_code'):
            unknown.append((tag,kind))
    # M3/M5 means multilingual without naming its component languages.
    # Do not incorrectly infer 'English only' from a generic Europe/World region.
    ambiguous_multi = any(reason == 'ambiguous_multilingual' for _,reason in unknown)
    if explicit:
        langs,source = explicit,'explicit'
    elif ambiguous_multi:
        langs,source = set(),'unknown'
    elif inferred:
        langs,source = inferred,'inferred'
    else:
        langs,source = set(),'unknown'
    return regions,langs,source,unknown,translations,tags



# ── ROM parsing ───────────────────────────────────────────────────────────────

def parse_rom_filename(filename: str) -> dict:
    name        = os.path.splitext(filename)[0]
    base_title  = name.split('(')[0].strip()
    # Include disc number in title so each disc is its own 1G1R group
    disc_match  = DISC_PATTERN.search(name)
    if disc_match:
        base_title = f"{base_title} {disc_match.group(0)}"
    first_match = FIRST_PAREN_PATTERN.match(name)
    if not first_match:
        return {'title': base_title, 'filename': filename,
                'countries': set(), 'languages': set(), 'attributes': set()}

    first_content = first_match.group(1).strip()
    countries     = set()
    attributes    = set()
    languages     = set()

    # If first paren looks like a hex title ID (e.g. Wii U: 101B3E00), treat as attribute
    # and scan all remaining parens for countries/languages
    if re.match(r'^[0-9A-Fa-f]{6,10}$', first_content):
        attributes.add(first_content)
        scan_start = 0  # scan all parens
    else:
        countries  = {c.strip() for c in first_content.split(',')}
        scan_start = first_match.end()

    rest_of_name = name[scan_start:]
    for token in REST_PAREN_PATTERN.findall(rest_of_name):
        token = token.strip()
        if not countries and re.match(r'^[A-Z][a-zA-Z ,]+$', token) and token not in languages:
            # Could be a country — check against known sets
            parts = {c.strip() for c in token.split(',')}
            if parts & (WESTERN | {'Japan', 'Korea', 'China', 'Taiwan', 'Brazil', 'Russia'}):
                countries = parts
                continue
        if LANG_PATTERN.match(token):
            languages.update(re.split(r'[,+]', token))
        elif not DISC_PATTERN.match(f'({token})'):
            attributes.add(token)
    return {'title': base_title, 'filename': filename,
            'countries': countries, 'languages': languages, 'attributes': attributes}


def is_non_english(instances: list) -> bool:
    return all(
        'En' not in i['languages'] and not i['countries'] & WESTERN
        for i in instances
    )


_FAN_TRANS_EN_PATTERN = re.compile(
    r'\bT-(?:English|En|Eng)\b', re.IGNORECASE)
_FAN_TRANS_ANY_PATTERN = re.compile(
    r'\bT-(?:English|En|Eng|French|Fr|German|De|Spanish|Es|Italian|It|Portuguese|Pt|'
    r'Dutch|Nl|Russian|Ru|Polish|Pl|Korean|Kr|Chinese|Zh|Japanese|Ja)\b',
    re.IGNORECASE)

def is_fan_translation(instance: dict) -> bool:
    """Return True if this is any fan translation."""
    return any(_FAN_TRANS_ANY_PATTERN.match(a) for a in instance['attributes'])

def is_english_fan_translation(instance: dict) -> bool:
    """Return True if this is an English fan translation (T-English, T-En, T-Eng)."""
    return any(_FAN_TRANS_EN_PATTERN.match(a) for a in instance['attributes'])

def is_excluded(instance: dict) -> bool:
    for attr in instance['attributes']:
        # Match exact or prefixed: 'Demo', 'Demo 1', 'Kiosk Demo', etc.
        for excl in EXCLUDE_ATTRIBUTES:
            if attr == excl or attr.startswith(excl + ' ') or attr.startswith(excl + ','):
                return True
    title = instance.get('filename', '')
    return any(w.lower() in title.lower() for w in EXCLUDE_TITLE_WORDS)


def _ver_date_key(filename: str) -> tuple:
    """Extract (version_tuple, date_tuple) from parenthesised tokens for numeric comparison.
    version: highest dotted numeric e.g. (2.01.00) or comma-sep (1.04.00, 2.01.00) → max component
    date:    YYYY-MM-DD in parens, or bare 4-digit year if no dotted version present
    """
    ver, date = (), ()
    for m in re.finditer(r'\(([^)]+)\)', filename):
        token = m.group(1).strip()
        # Date: YYYY-MM-DD
        dm = re.match(r'^(\d{4})-(\d{2})-(\d{2})$', token)
        if dm:
            d = tuple(int(x) for x in dm.groups())
            if d > date:
                date = d
            continue
        # Version: dotted numeric, possibly comma-separated — take max
        for part in token.split(','):
            vm = re.match(r'^(\d+(?:\.\d+)+)', part.strip())
            if vm:
                try:
                    t = tuple(int(x) for x in vm.group(1).split('.'))
                    if t > ver:
                        ver = t
                except ValueError:
                    pass
    # Year-only fallback (e.g. (2011)) only when no dotted version found
    if not ver:
        for m in re.finditer(r'\((\d{4})\)', filename):
            yr = int(m.group(1))
            if 1970 <= yr <= 2100:
                t = (yr,)
                if t > ver:
                    ver = t
    return ver, date


def rev_key(instance: dict) -> tuple:
    """Sort key: Rev > version > date > native English country > language count.
    Higher is better. Numeric revs sort numerically (11 > 7), alpha lexicographically.
    """
    fname      = instance.get('filename', '')
    m          = REV_PATTERN.search(fname)
    native_en  = 1 if instance['countries'] & ENGLISH_COUNTRIES else 0
    lang_count = len(instance['languages'])
    ver, date  = _ver_date_key(fname)
    if m:
        rev_str = m.group(1).strip()
        try:
            return (1, int(rev_str), 0, ver, date, native_en, lang_count)
        except ValueError:
            return (1, 0, rev_str, ver, date, native_en, lang_count)
    return (0, 0, '', ver, date, native_en, lang_count)


def select_best(instances: list) -> dict | None:
    non_excl = [i for i in instances if not is_excluded(i)]
    # Fan translations count as English — prefer them over untranslated JP/etc.
    english = [i for i in non_excl if 'En' in i['languages'] or is_english_fan_translation(i)]
    if english:
        best = max(english, key=rev_key)
    else:
        western = [i for i in non_excl if i['countries'] & WESTERN]
        if western:
            best = max(western, key=rev_key)
        else:
            if non_excl:
                best = max(non_excl, key=rev_key)
            else:
                return None
    return {'filename': best['filename'], 'size': best['size']}


# ── DAT parsing ───────────────────────────────────────────────────────────────

def parse_dat_file(path: str) -> tuple[list, str | None]:
    """Parse a No-Intro / Redump style DAT file.
    Returns ([(filename, size_str), ...], header_name | None).
    Every <rom> entry is included as-is — no filtering applied.
    """
    try:
        tree = ET.parse(path)
    except ET.ParseError as e:
        raise ValueError(f"Invalid DAT XML: {e}")

    root     = tree.getroot()
    header   = root.find('header')
    dat_name = None
    if header is not None:
        name_el  = header.find('name')
        dat_name = name_el.text.strip() if name_el is not None and name_el.text else None

    results = []
    for game in root.iter('game'):
        for rom in game.iter('rom'):
            fname = rom.get('name', '').strip()
            size  = rom.get('size', '').strip()
            if fname:
                results.append((fname, size))
    return results, dat_name


def _dat_match_key(filename: str) -> str:
    """Match an archive name to a DAT filename without losing variant tags.

    Unlike _cnorm(), (Beta), (Sample), (Proto), regions, and revisions remain
    significant; only the file extension and punctuation are normalized.
    """
    base = os.path.splitext(filename)[0]
    return ' '.join(re.findall(r'[a-z0-9]+', _deaccent(base).casefold()))


def parse_selection_dat_xml(xml_data: str) -> tuple[dict, str]:
    """Return (match-key -> (display name, size), DAT type).

    Arcade DATs identify *archives* by <game>/<machine name>, whereas
    No-Intro/Redump DATs identify files by <rom name>.
    """
    root = ET.fromstring(xml_data)
    header = root.find('header')
    header_text = ' '.join((header.findtext(tag) or '')
                           for tag in ('name', 'description', 'author', 'homepage')
                           ) if header is not None else ''
    nodes = list(root.findall('./machine')) + list(root.findall('./game'))
    has_machine = any(node.tag == 'machine' for node in nodes)
    has_arcade_metadata = any(node.get('sourcefile') or node.get('romof')
                              or node.get('isbios') == 'yes' for node in nodes)
    arcade_identity = bool(re.search(r'finalburn|fbneo|mame', header_text, re.I))
    # A machine-only FixDAT may omit sourcefile on some versions.
    arcade = has_machine or has_arcade_metadata or arcade_identity
    result = {}
    if arcade:
        for node in nodes:
            name = (node.get('name') or '').strip()
            if name:
                result[_dat_match_key(name)] = (name, '0')
    else:
        for node in nodes:
            for rom in node.findall('rom'):
                name = (rom.get('name') or '').strip()
                if name:
                    result[_dat_match_key(name)] = (name, rom.get('size', ''))
    return result, ('Arcade (set names)' if arcade else 'No-Intro/Redump (ROM names)')


# BIOS names must not be treated as parent games when a FixDAT contains
# only romof= (ClrMamePro often omits cloneof).  Other BIOS names may
# still exist; the fallback remains a candidate, not a verified equivalence.
_ARCADE_BIOS_NAMES = frozenset({
    'atarisy1', 'bubsys', 'cchip', 'decocass', 'isgsm', 'midssio',
    'namcoc69', 'namcoc70', 'namcoc75', 'neogeo', 'nmk004',
    'pgm', 'skns', 'ym2608',
})


def parse_arcade_parent_map(xml_data: str, fixdat_fallback: bool = False,
                            known_bios=None) -> dict:
    """Map arcade clones to their parent archive candidates.

    cloneof is authoritative.  For sparse ClrMamePro FixDATs, a romof
    reference to an *external* set can also be useful: the parent game is
    often absent from the FixDAT because it is not itself missing.  Such
    hints are guarded against known BIOS identifiers.  A candidate is only
    selected later if its archive actually exists in the fetched source.
    """
    root = ET.fromstring(xml_data)
    nodes = list(root.findall('./machine')) + list(root.findall('./game'))
    bios = set(_ARCADE_BIOS_NAMES)
    if known_bios:
        bios.update(known_bios)
    bios.update((n.get('name') or '').strip().casefold() for n in nodes
                if n.get('isbios') == 'yes')
    parent_map = {}
    for node in nodes:
        name = (node.get('name') or '').strip()
        if not name or node.get('isbios') == 'yes':
            continue
        cloneof = (node.get('cloneof') or '').strip()
        romof = (node.get('romof') or '').strip()
        parent = cloneof
        if not parent and fixdat_fallback and romof.casefold() not in bios:
            parent = romof
        if parent and parent != name:
            parent_map[name] = parent
    return parent_map


def resolve_arcade_parent(name: str, parent_map: dict) -> str | None:
    """Walk to the root parent; protect against malformed cyclic references."""
    seen = {name}
    current = name
    while current in parent_map:
        parent = parent_map[current]
        if not parent or parent in seen:
            return None
        seen.add(parent)
        current = parent
    return current if current != name else None


def parse_size_bytes_dat(size_str: str) -> int:
    """DAT <rom size="..."> is always a raw byte count as an integer string."""
    try:
        return int(size_str)
    except (ValueError, TypeError):
        return parse_size_bytes(size_str)


# ── Network ───────────────────────────────────────────────────────────────────

def make_headers(access: str = None, secret: str = None) -> dict:
    h = {'User-Agent': 'Mozilla/5.0'}
    if access and secret:
        h['Authorization'] = f'LOW {access}:{secret}'
    return h


def fetch_page(url: str, access: str = None, secret: str = None) -> str:
    req = urllib.request.Request(url, headers=make_headers(access, secret))
    with urllib.request.urlopen(req) as r:
        return r.read().decode('utf-8', errors='replace')


def extract_page_title(html_content: str) -> str | None:
    m = TITLE_PATTERN.search(html_content)
    if not m:
        return None
    title = m.group(1).strip()
    # Strip any HTML tags that may have been captured
    title = re.sub(r'<[^>]+>', '', title).strip()
    return title or None


def is_view_archive_url(url: str) -> bool:
    """Detect archive.org view_archive.php ZIP viewer URLs."""
    return 'view_archive.php' in url and 'archive=' in url


def fetch_archive_filenames(url: str, access: str = None, secret: str = None) -> tuple[list, str | None]:
    html_content = fetch_page(url, access, secret)
    page_title   = extract_page_title(html_content)
    table_match  = re.search(
        r'<table\s+class="directory-listing-table">(.*?)</table>',
        html_content, re.DOTALL | re.IGNORECASE
    )
    if not table_match:
        # Generic Apache/Nginx/Caddy/Myrient-mirror HTTP directory index fallback
        class _GenericDirLinks(HTMLParser):
            def __init__(self):
                super().__init__(convert_charrefs=True)
                self.hrefs = []

            def handle_starttag(self, tag, attrs):
                if tag.lower() == 'a':
                    h = dict(attrs).get('href')
                    if h:
                        self.hrefs.append(h.strip())

        parser = _GenericDirLinks()
        parser.feed(html_content)
        parser.close()
        base_u = url.split('#', 1)[0].rstrip('/') + '/'
        results = []
        seen = set()
        for href in parser.hrefs:
            if not href or href.startswith(('?', '#', 'mailto:', 'javascript:')) or href.endswith('/'):
                continue
            abs_u = urljoin(base_u, html.unescape(href))
            parts = urlsplit(abs_u)
            if parts.scheme not in ('http', 'https'):
                continue
            fname = html.unescape(unquote(parts.path.rsplit('/', 1)[-1]))
            if not fname or '.' not in fname or fname in ('..', '.'):
                continue
            ext = os.path.splitext(fname)[1].lower()
            if ext in NON_GAME_EXTS:
                continue
            if abs_u in seen:
                continue
            seen.add(abs_u)
            results.append((fname, '', abs_u))
        return results, page_title
    results = []
    for row in re.findall(r'<tr[^>]*>(.*?)</tr>', table_match.group(1), re.DOTALL | re.IGNORECASE):
        cells = re.findall(r'<td[^>]*>(.*?)</td>', row, re.DOTALL | re.IGNORECASE)
        if not cells:
            continue
        first_cell = cells[0]
        size_str   = re.sub(r'<[^>]+>', '', cells[2]).strip() if len(cells) > 2 else ''
        href_match = re.search(r'<a\s+href=["\']([^"\']+)["\']', first_cell, re.IGNORECASE)
        if href_match:
            href = href_match.group(1)
            if href.startswith('/'):
                fname = html.unescape(unquote(href.split('/')[-1]))
                direct_url = 'https://archive.org' + href
            else:
                fname = html.unescape(unquote(href))
                direct_url = url.rstrip('/') + '/' + quote(fname, safe='')
            if fname and '.' in fname and fname != '../':
                results.append((fname, size_str, direct_url))
        else:
            # Fallback: extract text — no direct_url available
            text = html.unescape(re.sub(r'<[^>]+>', '', first_cell).strip())
            if text and '.' in text and text != 'Name':
                results.append((text, size_str, url.rstrip('/') + '/' + quote(text, safe='')))
    return results, page_title


def is_lolroms_url(url: str) -> bool:
    u = url.split('#')[0].lower()
    return 'lolroms.com' in u or ('web.archive.org' in u and 'lolroms.com' in u)


def is_minerva_url(url: str) -> bool:
    u = url.strip()
    if 'minerva-archive.org' in u.lower():
        return True
    # Local HTML file saved from Minerva browse page
    if os.path.isfile(u) and u.lower().endswith(('.htm', '.html')):
        return True
    return False


# ── Bencode parser (pure Python, no deps) ─────────────────────────────────────

def bdecode(data: bytes, idx: int = 0):
    """Decode bencoded data. Returns (value, next_index)."""
    if data[idx:idx+1] == b'd':
        idx += 1
        d = {}
        while data[idx:idx+1] != b'e':
            k, idx = bdecode(data, idx)
            v, idx = bdecode(data, idx)
            d[k] = v
        return d, idx + 1
    elif data[idx:idx+1] == b'l':
        idx += 1
        lst = []
        while data[idx:idx+1] != b'e':
            v, idx = bdecode(data, idx)
            lst.append(v)
        return lst, idx + 1
    elif data[idx:idx+1] == b'i':
        end = data.index(b'e', idx)
        return int(data[idx+1:end]), end + 1
    else:
        colon = data.index(b':', idx)
        n = int(data[idx:colon])
        start = colon + 1
        return data[start:start+n], start + n

def bencode(val) -> bytes:
    """Encode value to bencode bytes."""
    if isinstance(val, dict):
        items = sorted(val.items(), key=lambda x: x[0] if isinstance(x[0], bytes) else x[0].encode())
        return b'd' + b''.join(bencode(k) + bencode(v) for k, v in items) + b'e'
    elif isinstance(val, list):
        return b'l' + b''.join(bencode(v) for v in val) + b'e'
    elif isinstance(val, int):
        return b'i' + str(val).encode() + b'e'
    elif isinstance(val, bytes):
        return str(len(val)).encode() + b':' + val
    elif isinstance(val, str):
        enc = val.encode('utf-8')
        return str(len(enc)).encode() + b':' + enc
    raise TypeError(f"Cannot bencode {type(val)}")


# ── Minerva URL/torrent helpers ───────────────────────────────────────────────

MINERVA_VER_RE = re.compile(r'v[\d.]+', re.IGNORECASE)

RA_SYSTEMS = [
    ('Nintendo',  [
        ('NES/Famicom',                    '7-nes-famicom'),
        ('Famicom Disk System',            '81-famicom-disk-system'),
        ('SNES/Super Famicom',             '3-snes-super-famicom'),
        ('Nintendo 64',                    '2-nintendo-64'),
        ('GameCube',                       '16-gamecube'),
        ('Wii',                            '19-wii'),
        ('Game Boy',                       '4-game-boy'),
        ('Game Boy Color',                 '6-game-boy-color'),
        ('Game Boy Advance',               '5-game-boy-advance'),
        ('Nintendo DS',                    '18-nintendo-ds'),
        ('Nintendo DSi',                   '78-nintendo-dsi'),
        ('Pokemon Mini',                   '24-pokemon-mini'),
        ('Virtual Boy',                    '28-virtual-boy'),
    ]),
    ('Sony', [
        ('PlayStation',                    '12-playstation'),
        ('PlayStation 2',                  '21-playstation-2'),
        ('PlayStation Portable',           '41-playstation-portable'),
    ]),
    ('Atari', [
        ('Atari 2600',                     '25-atari-2600'),
        ('Atari 7800',                     '51-atari-7800'),
        ('Atari Jaguar',                   '17-atari-jaguar'),
        ('Atari Jaguar CD',                '77-atari-jaguar-cd'),
        ('Atari Lynx',                     '13-atari-lynx'),
    ]),
    ('Sega', [
        ('SG-1000',                        '33-sg-1000'),
        ('Master System',                  '11-master-system'),
        ('Genesis/Mega Drive',             '1-genesis-mega-drive'),
        ('Sega CD',                        '9-sega-cd'),
        ('32X',                            '10-32x'),
        ('Saturn',                         '39-saturn'),
        ('Dreamcast',                      '40-dreamcast'),
        ('Game Gear',                      '15-game-gear'),
    ]),
    ('NEC', [
        ('PC Engine/TurboGrafx-16',        '8-pc-engine-turbografx-16'),
        ('PC Engine CD/TurboGrafx-CD',     '76-pc-engine-cd-turbografx-cd'),
        ('PC-8000/8800',                   '47-pc-8000-8800'),
        ('PC-FX',                          '49-pc-fx'),
    ]),
    ('SNK', [
        ('Neo Geo CD',                     '56-neo-geo-cd'),
        ('Neo Geo Pocket',                 '14-neo-geo-pocket'),
    ]),
    ('Others', [
        ('3DO Interactive Multiplayer',    '43-3do-interactive-multiplayer'),
        ('Amstrad CPC',                    '37-amstrad-cpc'),
        ('Apple II',                       '38-apple-ii'),
        ('Arcade',                         '27-arcade'),
        ('Arcadia 2001',                   '73-arcadia-2001'),
        ('Arduboy',                        '71-arduboy'),
        ('ColecoVision',                   '44-colecovision'),
        ('Elektor TV Games Computer',      '75-elektor-tv-games-computer'),
        ('Fairchild Channel F',            '57-fairchild-channel-f'),
        ('Intellivision',                  '45-intellivision'),
        ('Interton VC 4000',               '74-interton-vc-4000'),
        ('Magnavox Odyssey 2',             '23-magnavox-odyssey-2'),
        ('Mega Duck',                      '69-mega-duck'),
        ('MSX',                            '29-msx'),
        ('Standalone',                     '102-standalone'),
        ('Uzebox',                         '80-uzebox'),
        ('Vectrex',                        '46-vectrex'),
        ('WASM-4',                         '72-wasm-4'),
        ('Watara Supervision',             '63-watara-supervision'),
        ('WonderSwan',                     '53-wonderswan'),
    ]),
]
# Flat list for combo: console name -> slug (exact sheet name)
RA_SYSTEM_MAP = {}
RA_SYSTEM_DISPLAY = []
for manufacturer, systems in RA_SYSTEMS:
    for name, slug in systems:
        RA_SYSTEM_MAP[name] = slug
        RA_SYSTEM_DISPLAY.append(name)
RA_SYSTEM_DISPLAY.sort()



def minerva_torrent_url(browse_url: str) -> str | None:
    """Convert a Minerva browse URL or local HTML file to its torrent download URL."""
    browse_url = browse_url.strip()
    base = 'https://minerva-archive.org/assets/'

    # Local HTML file — extract collection name from <title>
    if os.path.isfile(browse_url):
        try:
            with open(browse_url, 'r', encoding='utf-8', errors='replace') as f:
                html = f.read()
            m = re.search(r'<title>[^|]+\|\s*(.+?)\s*</title>', html, re.IGNORECASE)
            if m:
                collection_name = m.group(1).strip().replace(' / ', ' - ')
            else:
                collection_name = os.path.splitext(os.path.basename(browse_url))[0]
        except Exception:
            return None
        torrent_name     = f'Minerva_Myrient - {collection_name}.torrent'
        torrent_name_enc = urllib.parse.quote(torrent_name)
        return f'{base}Minerva_Myrient_v0.3/{torrent_name_enc}'

    # Remote browse URL
    m = re.search(r'/browse/(.+?)/?$', browse_url.rstrip('/'))
    if not m:
        return None
    collection_name  = urllib.parse.unquote(m.group(1)).replace('/', ' - ').strip()
    torrent_name     = f'Minerva_Myrient - {collection_name}.torrent'
    torrent_name_enc = urllib.parse.quote(torrent_name)
    try:
        req = urllib.request.Request(base, headers={'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:124.0) Gecko/20100101 Firefox/124.0'})
        with urllib.request.urlopen(req, timeout=10) as r:
            html = r.read().decode('utf-8', errors='replace')
        versions = MINERVA_VER_RE.findall(html)
        ver = max(versions, key=lambda v: [int(x) for x in v[1:].split('.')]) if versions else 'v0.3'
    except Exception:
        ver = 'v0.3'
    return f'{base}Minerva_Myrient_{ver}/{torrent_name_enc}'

MINERVA_HEADERS = {
    'User-Agent':                'Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:124.0) Gecko/20100101 Firefox/124.0',
    'Accept':                    'text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8',
    'Accept-Language':           'en-US,en;q=0.5',
    'Accept-Encoding':           'gzip, deflate, br',
    'Connection':                'keep-alive',
    'Upgrade-Insecure-Requests': '1',
    'Sec-Fetch-Dest':            'document',
    'Sec-Fetch-Mode':            'navigate',
    'Sec-Fetch-Site':            'none',
    'Sec-Fetch-User':            '?1',
}

MINERVA_ROW_RE = re.compile(r'<a href="([^"]*?)"[^>]*>([^<]+)</a>\s*<span>([^<]+)</span>')

def _read_http_text(resp) -> str:
    """Read HTTP response bytes, decompressing gzip if present, and decode UTF-8."""
    raw = resp.read()
    enc = (resp.headers.get('Content-Encoding') or '').lower()
    if 'gzip' in enc or raw[:2] == b'\x1f\x8b':
        try:
            raw = gzip.decompress(raw)
        except Exception:
            pass
    return raw.decode('utf-8', errors='replace')

def fetch_minerva_filenames(url: str) -> tuple[list, str | None]:
    """Fetch file listing from a Minerva browse URL or local HTML file."""
    if os.path.isfile(url.strip()):
        with open(url.strip(), 'r', encoding='utf-8', errors='replace') as f:
            html = f.read()
        page_title = os.path.splitext(os.path.basename(url.strip()))[0]
    else:
        req = urllib.request.Request(
            url,
            headers={
                'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:124.0) Gecko/20100101 Firefox/124.0',
                'Accept-Encoding': 'gzip',
            },
        )
        with urllib.request.urlopen(req, timeout=30) as r:
            html = _read_http_text(r)
        m = re.search(r'/browse/[^/]+/([^/]+)/?$', url.rstrip('/'))
        page_title = urllib.parse.unquote(m.group(1)) if m else None
    # Extract filename from anchor text and full path from href for torrent matching.
    # href is like /rom?name=./Collection/filename.ext — anchor text is display name without extension.
    # Split on data-name=" to guarantee O(N) linear parsing instead of quadratic DOTALL backtracking.
    results = []
    chunks = html.split('data-name="')
    for chunk in chunks[1:]:
        entry = MINERVA_ROW_RE.search(chunk[:2000])
        if not entry:
            continue
        href      = entry.group(1)
        disp_name = html_unescape(entry.group(2).strip())
        size_str  = entry.group(3).strip()
        # Extract path from ?name=./path/to/file.ext
        m = re.search(r'[?&]name=\.?/?(.*)', href)
        if m:
            rel_path = html_unescape(unquote(m.group(1)))  # e.g. "Collection/filename.ext"
            fname    = os.path.basename(rel_path)
        else:
            # Fallback: use display name (no extension known)
            fname    = disp_name
            rel_path = disp_name
        if fname:
            results.append((fname, size_str, rel_path))
    return results, page_title

def html_unescape(s: str) -> str:
    return s.replace('&amp;', '&').replace('&lt;', '<').replace('&gt;', '>').replace('&quot;', '"').replace('&#39;', "'")

def parse_torrent_files(torrent_data: bytes) -> tuple[dict, list]:
    """Parse a v1 torrent. Returns (torrent_dict, [(filename, length), ...])."""
    t, _ = bdecode(torrent_data)
    info = t.get(b'info', {})
    files = []
    if b'files' in info:
        for f in info[b'files']:
            path_parts = f[b'path']
            fname = '/'.join(p.decode('utf-8', errors='replace') for p in path_parts)
            length = f.get(b'length', 0)
            # Skip BEP47 pad files
            if fname.startswith('.pad/') or '/.pad/' in fname:
                continue
            files.append((fname, length))
    else:
        # Single-file torrent
        name = info.get(b'name', b'').decode('utf-8', errors='replace')
        length = info.get(b'length', 0)
        files.append((name, length))
    return t, files

def make_subset_torrent(torrent_data: bytes, selected_filenames: set) -> bytes:
    """Create a subset torrent keeping only selected files with correct piece hashes."""
    t, _ = bdecode(torrent_data)
    info = t.get(b'info', {})
    if b'files' not in info:
        return torrent_data  # single file, nothing to subset

    piece_length = info.get(b'piece length', 0)
    pieces       = info.get(b'pieces', b'')  # 20 bytes per piece
    all_files    = info[b'files']

    # Calculate byte offset of each file in the torrent
    offset = 0
    file_ranges = []  # (start_byte, end_byte, file_dict)
    for f in all_files:
        length = f.get(b'length', 0)
        file_ranges.append((offset, offset + length, f))
        offset += length

    # Determine which files to keep
    kept = []
    for start, end, f in file_ranges:
        path_parts = f[b'path']
        fname = '/'.join(p.decode('utf-8', errors='replace') for p in path_parts)
        if fname.startswith('.pad/') or '/.pad/' in fname:
            continue
        if fname in selected_filenames or os.path.basename(fname) in selected_filenames:
            kept.append((start, end, f))

    if not kept:
        return torrent_data

    # Find piece range covering kept files
    # First byte of first kept file, last byte of last kept file
    first_byte = kept[0][0]
    last_byte  = kept[-1][1]

    first_piece = first_byte // piece_length
    last_piece  = (last_byte - 1) // piece_length if last_byte > 0 else 0

    # Slice piece hashes
    new_pieces = pieces[first_piece * 20 : (last_piece + 1) * 20]

    # Adjust file offsets — subtract first_byte so offsets are relative to new start
    new_files = []
    for start, end, f in kept:
        new_files.append(f)

    # Add implicit pad at start if first file doesn't start on piece boundary
    new_info = dict(info)
    new_info[b'files']  = new_files
    new_info[b'pieces'] = new_pieces

    t[b'info'] = new_info
    return bencode(t)


def find_aria2c() -> str | None:
    """Find aria2c.exe in data/, bundled sidecar resources, or system PATH."""
    candidates = [
        ARIA2C_FILE,
        os.path.join(os.path.dirname(sys.executable), 'data', 'aria2c.exe'),
        os.path.join(os.path.dirname(sys.executable), '_internal', 'data', 'aria2c.exe'),
        os.path.join(getattr(sys, '_MEIPASS', ''), 'data', 'aria2c.exe'),
        os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'data', 'aria2c.exe'),
    ]
    for cand in candidates:
        if cand and os.path.isfile(cand):
            return cand
    import shutil
    return shutil.which('aria2c') or shutil.which('aria2c.exe')

def torrent_file_id_map(torrent_data: bytes) -> dict:
    """Parse v1 torrent. Returns {key: (file_index_1based, full_path, length)}.
    Keys are both basename and full_path so callers can match either way.
    aria2c --select-file uses 1-based indices, skipping pad files."""
    t, _ = bdecode(torrent_data)
    info = t.get(b'info', {})
    result = {}
    if b'files' not in info:
        name = info.get(b'name', b'').decode('utf-8', errors='replace')
        result[name] = (1, name, info.get(b'length', 0))
        return result
    idx = 1  # aria2c 1-based, counts ALL files including pads
    for f in info[b'files']:
        path_parts = f[b'path']
        full_path  = '/'.join(p.decode('utf-8', errors='replace') for p in path_parts)
        length     = f.get(b'length', 0)
        is_pad     = full_path.startswith('.pad/') or '/.pad/' in full_path
        if not is_pad:
            basename = os.path.basename(full_path)
            entry = (idx, full_path, length)
            result[basename]  = entry  # match by filename only
            result[full_path] = entry  # match by full torrent path
        idx += 1
    return result


def get_exact_size(fname: str, url: str, all_hashes: dict, size_str: str) -> int:
    """Return the most accurate file size available.
    archive.org: exact byte count from metadata API.
    lolroms: approximate from listing string (best available).
    """
    if not is_lolroms_url(url):
        api_size = all_hashes.get(fname, {}).get('size', 0)
        if api_size:
            return api_size
    return parse_size_bytes(size_str)


def is_wayback_lolroms_url(url: str) -> bool:
    return 'web.archive.org' in url.lower() and 'lolroms.com' in url.lower()


def fetch_view_archive_filenames(url: str, access: str = None, secret: str = None):
    """Fetch file list from an archive.org view_archive.php ZIP viewer URL."""
    import urllib.parse as _up

    m = re.search(r'archive=(?:/\d+)?/items/([^/&]+)/([^&]+\.zip)', url, re.IGNORECASE)
    if not m:
        raise ValueError(f"Cannot parse view_archive URL: {url}")
    identifier = m.group(1)
    zip_name   = _up.unquote(m.group(2))

    # Fetch the original view_archive.php URL directly — canonical redirect
    # may serve different content
    headers = {**make_headers(access, secret), 'User-Agent': 'Mozilla/5.0'}
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=30) as r:
        html_body = r.read().decode('utf-8', errors='replace')

    # Debug: log first 500 chars of response to help diagnose issues
    import logging as _log
    _snippet = html_body[:500].replace('\n', ' ')

    entries = []
    rows_found = 0
    for row in re.finditer(r'<tr>(.*?)</tr>', html_body, re.DOTALL):
        rows_found += 1
        row_html = row.group(1)
        href_m = re.search(r'<a href="(//archive\.org/download/[^"]+)">', row_html)
        size_m = re.search(r'<td[^>]*id="size"[^>]*>(\d+)', row_html)
        name_m = re.search(r'<a [^>]+>([^<]+)</a>', row_html)
        if href_m and size_m and name_m:
            href  = 'https:' + href_m.group(1)
            fname = html_unescape(name_m.group(1).strip())
            size  = size_m.group(1)
            entries.append((fname, size, href))

    if not entries:
        # Find the archext table section for diagnostics
        tbl_idx = html_body.find('archext')
        snippet = html_body[tbl_idx:tbl_idx+500] if tbl_idx != -1 else html_body[500:1000]
        raise ValueError(
            f'view_archive: 0 files parsed from {len(html_body)} bytes '
            f'({rows_found} rows). archext section: {snippet!r}')

    entries.sort(key=lambda x: x[0])
    return entries, zip_name


# ── Title aliases (known spelling mismatches between ROM sets and metadata) ───
_TITLE_ALIASES = {
    'ookami':      'okami',      # Japanese transliteration vs Western release name
    'einhaender':  'einhander',  # German ae umlaut expansion
    'einhander':   'einhander',
}

# ── Global URL fetch cache ────────────────────────────────────────────────────
_url_fetch_cache: dict = {}  # url+credentials signature → (entries, title)

def _fetch_html_cached(url: str, headers: dict = None) -> str:
    """Fetch a URL and cache the raw HTML/text response by URL."""
    sig = ('html', url)
    if sig in _url_fetch_cache:
        return _url_fetch_cache[sig][0]
    hdrs = dict(headers or {'User-Agent': 'Mozilla/5.0'})
    hdrs.setdefault('Accept-Encoding', 'gzip')
    req = urllib.request.Request(url, headers=hdrs)
    with urllib.request.urlopen(req, timeout=30) as r:
        html = _read_http_text(r)
    _url_fetch_cache[sig] = (html, None)
    return html

DIRECT_ROM_EXTS = {
    '.zip', '.7z', '.rar', '.iso', '.chd', '.rvz', '.cso', '.nsp', '.xci',
    '.gba', '.gbc', '.gb', '.nds', '.3ds', '.cia', '.n64', '.z64', '.v64',
    '.sfc', '.smc', '.nes', '.fds', '.bin', '.cue', '.rom', '.gcm', '.wbfs',
    '.pbp', '.pkg', '.wad', '.sms', '.md', '.gen', '.pce',
}

MYRIENT_PRESETS = {
    'PS3 (Redump)': 'https://myrient.erista.me/files/Redump/Sony%20-%20PlayStation%203/',
    'PS3 (No-Intro PSN)': 'https://myrient.erista.me/files/No-Intro/Sony%20-%20PlayStation%203%20(PSN)%20(Content)/',
    'PS2 (Redump)': 'https://myrient.erista.me/files/Redump/Sony%20-%20PlayStation%202/',
    'PS1 (Redump)': 'https://myrient.erista.me/files/Redump/Sony%20-%20PlayStation/',
    'PSP (Redump)': 'https://myrient.erista.me/files/Redump/Sony%20-%20PlayStation%20Portable/',
    'PSP (No-Intro Digital)': 'https://myrient.erista.me/files/No-Intro/Sony%20-%20PlayStation%20Portable%20(PSN)%20(Decrypted)/',
    'PS Vita (No-Intro)': 'https://myrient.erista.me/files/No-Intro/Sony%20-%20PlayStation%20Vita%20(PSN)%20(Content)/',
    'GameCube (Redump)': 'https://myrient.erista.me/files/Redump/Nintendo%20-%20GameCube%20-%20NKit%20RVZ%20[zstd-19-128k]/',
    'Wii (Redump)': 'https://myrient.erista.me/files/Redump/Nintendo%20-%20Wii%20-%20NKit%20RVZ%20[zstd-19-128k]/',
    'Wii U (Redump)': 'https://myrient.erista.me/files/Redump/Nintendo%20-%20Wii%20U%20-%20WUX/',
    'Xbox (Redump)': 'https://myrient.erista.me/files/Redump/Microsoft%20-%20Xbox/',
    'Xbox 360 (Redump)': 'https://myrient.erista.me/files/Redump/Microsoft%20-%20Xbox%20360/',
    'Xbox 360 (No-Intro Digital)': 'https://myrient.erista.me/files/No-Intro/Microsoft%20-%20Xbox%20360%20(Digital)/',
    'Dreamcast (Redump)': 'https://myrient.erista.me/files/Redump/Sega%20-%20Dreamcast/',
    'Saturn (Redump)': 'https://myrient.erista.me/files/Redump/Sega%20-%20Saturn/',
    'N64 (No-Intro)': 'https://myrient.erista.me/files/No-Intro/Nintendo%20-%20Nintendo%2064%20(BigEndian)/',
    'SNES (No-Intro)': 'https://myrient.erista.me/files/No-Intro/Nintendo%20-%20Super%20Nintendo%20Entertainment%20System/',
    'NES (No-Intro)': 'https://myrient.erista.me/files/No-Intro/Nintendo%20-%20Nintendo%20Entertainment%20System%20(Headered)/',
    'GB (No-Intro)': 'https://myrient.erista.me/files/No-Intro/Nintendo%20-%20Game%20Boy/',
    'GBC (No-Intro)': 'https://myrient.erista.me/files/No-Intro/Nintendo%20-%20Game%20Boy%20Color/',
    'GBA (No-Intro)': 'https://myrient.erista.me/files/No-Intro/Nintendo%20-%20Game%20Boy%20Advance/',
    'NDS (No-Intro)': 'https://myrient.erista.me/files/No-Intro/Nintendo%20-%20Nintendo%20DS%20(Decrypted)/',
    '3DS (No-Intro)': 'https://myrient.erista.me/files/No-Intro/Nintendo%20-%20Nintendo%203DS%20(Decrypted)/',
    'Genesis (No-Intro)': 'https://myrient.erista.me/files/No-Intro/Sega%20-%20Mega%20Drive%20-%20Genesis/',
}

MINERVA_PRESETS = {
    'PS3 (Redump)': 'https://minerva-archive.org/browse/Redump/Sony%20-%20PlayStation%203/',
    'PS3 (No-Intro PSN)': 'https://minerva-archive.org/browse/No-Intro/Sony%20-%20PlayStation%203%20(PSN)%20(Content)/',
    'PS2 (Redump)': 'https://minerva-archive.org/browse/Redump/Sony%20-%20PlayStation%202/',
    'PS1 (Redump)': 'https://minerva-archive.org/browse/Redump/Sony%20-%20PlayStation/',
    'PSP (Redump)': 'https://minerva-archive.org/browse/Redump/Sony%20-%20PlayStation%20Portable/',
    'PS Vita (No-Intro)': 'https://minerva-archive.org/browse/No-Intro/Sony%20-%20PlayStation%20Vita%20(PSN)%20(Content)/',
    'GameCube (Redump)': 'https://minerva-archive.org/browse/Redump/Nintendo%20-%20GameCube%20-%20NKit%20RVZ%20[zstd-19-128k]/',
    'Wii (Redump)': 'https://minerva-archive.org/browse/Redump/Nintendo%20-%20Wii%20-%20NKit%20RVZ%20[zstd-19-128k]/',
    'Wii U (Redump)': 'https://minerva-archive.org/browse/Redump/Nintendo%20-%20Wii%20U%20-%20WUX/',
    'Xbox (Redump)': 'https://minerva-archive.org/browse/Redump/Microsoft%20-%20Xbox/',
    'Xbox 360 (Redump)': 'https://minerva-archive.org/browse/Redump/Microsoft%20-%20Xbox%20360/',
    'Xbox 360 (No-Intro Digital)': 'https://minerva-archive.org/browse/No-Intro/Microsoft%20-%20Xbox%20360%20(Digital)/',
    'Dreamcast (Redump)': 'https://minerva-archive.org/browse/Redump/Sega%20-%20Dreamcast/',
    'Saturn (Redump)': 'https://minerva-archive.org/browse/Redump/Sega%20-%20Saturn/',
    'N64 (No-Intro)': 'https://minerva-archive.org/browse/No-Intro/Nintendo%20-%20Nintendo%2064%20(BigEndian)/',
    'SNES (No-Intro)': 'https://minerva-archive.org/browse/No-Intro/Nintendo%20-%20Super%20Nintendo%20Entertainment%20System/',
    'NES (No-Intro)': 'https://minerva-archive.org/browse/No-Intro/Nintendo%20-%20Nintendo%20Entertainment%20System%20(Headered)/',
    'GB (No-Intro)': 'https://minerva-archive.org/browse/No-Intro/Nintendo%20-%20Game%20Boy/',
    'GBC (No-Intro)': 'https://minerva-archive.org/browse/No-Intro/Nintendo%20-%20Game%20Boy%20Color/',
    'GBA (No-Intro)': 'https://minerva-archive.org/browse/No-Intro/Nintendo%20-%20Game%20Boy%20Advance/',
    'NDS (No-Intro)': 'https://minerva-archive.org/browse/No-Intro/Nintendo%20-%20Nintendo%20DS%20(Decrypted)/',
    '3DS (No-Intro)': 'https://minerva-archive.org/browse/No-Intro/Nintendo%20-%20Nintendo%203DS%20(Decrypted)/',
    'Genesis (No-Intro)': 'https://minerva-archive.org/browse/No-Intro/Sega%20-%20Mega%20Drive%20-%20Genesis/',
}

VIMM_SYSTEMS = [
    'NES', 'SNES', 'N64', 'GB', 'GBC', 'GBA', 'DS', 'GameCube', 'Wii',
    'PS1', 'PS2', 'PS3', 'PSP', 'Genesis', 'Saturn', 'Dreamcast', 'Xbox', 'Xbox360',
]

def is_direct_file_url(url: str) -> bool:
    """Return True if URL points directly to a downloadable ROM/archive file."""
    u = (url or '').strip().split('#', 1)[0]
    if not (u.startswith('http://') or u.startswith('https://')):
        return False
    path = urlsplit(u).path.lower()
    _, ext = os.path.splitext(path)
    return ext in DIRECT_ROM_EXTS

def is_vimm_url(url: str) -> bool:
    """Return True if URL is a Vimm's Lair vault entry URL."""
    u = (url or '').strip().lower()
    return 'vimm.net/vault/' in u

def fetch_vimm_vault_entry(url: str) -> tuple[list, str | None]:
    """Extract direct mediaId download link and filename from a Vimm's Lair vault page."""
    headers = {
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36',
        'Referer': 'https://vimm.net/',
        'Accept-Encoding': 'gzip',
    }
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=25) as r:
        body = _read_http_text(r)
    m_title = re.search(r'<span[^>]*class="sectionTitle"[^>]*>([^<]+)</span>', body) or re.search(r'<title>([^<]+)</title>', body)
    title = html.unescape(m_title.group(1)).replace(" - Vimm's Lair", '').strip() if m_title else 'Vimm ROM'
    m_media = re.search(r'name="mediaId"\s+value="(\d+)"', body)
    if not m_media:
        m_media = re.search(r'mediaId=(\d+)', body)
    if not m_media:
        raise ValueError("Could not find Vimm's Lair mediaId on this page (it may be unavailable or gated).")
    media_id = m_media.group(1)
    m_size = re.search(r'id="dl_size"[^>]*>([^<]+)<', body)
    size_str = m_size.group(1).strip() if m_size else ''
    safe_title = re.sub(r'[<>:"/\\|?*]', '_', title).strip() or f'vimm_{media_id}'
    fname = f'{safe_title}.zip'
    dl_url = f'https://dl2.vimm.net/?mediaId={media_id}'
    return [(fname, size_str, dl_url)], title

def search_vimm_vault(system: str, query: str, limit: int = 30) -> list[dict]:
    """Search Vimm's Lair Vault for a system + query, returning [{title, url, meta}]."""
    sys_code = quote((system or 'PS2').strip())
    q_enc = quote((query or '').strip())
    search_url = f'https://vimm.net/vault/?p=list&system={sys_code}&q={q_enc}'
    headers = {
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36',
        'Referer': 'https://vimm.net/vault/',
        'Accept-Encoding': 'gzip',
    }
    req = urllib.request.Request(search_url, headers=headers)
    with urllib.request.urlopen(req, timeout=20) as r:
        body = _read_http_text(r)
    results = []
    seen = set()
    for m in re.finditer(r'<a\s+href="(/vault/(\d+))"[^>]*>([^<]+)</a>', body):
        href, vid, title = m.group(1), m.group(2), html.unescape(m.group(3)).strip()
        if not title or vid in seen:
            continue
        seen.add(vid)
        results.append({
            'title': title,
            'url': f'https://vimm.net{href}',
            'meta': f"Vimm's Lair ({system})",
        })
        if len(results) >= limit:
            break
    return results

def search_archive_org(query: str, limit: int = 25) -> list[dict]:
    """Search Archive.org for downloadable ROM collections/items, returning [{title, url, meta}]."""
    q = (query or '').strip()
    if not q:
        return []
    api_url = (
        'https://archive.org/advancedsearch.php?'
        f'q={quote(q)}&fl[]=identifier,title,downloads&sort[]=downloads+desc&rows={int(limit)}&output=json'
    )
    req = urllib.request.Request(api_url, headers={'User-Agent': 'NeonRetroManager/1.0', 'Accept-Encoding': 'gzip'})
    with urllib.request.urlopen(req, timeout=20) as r:
        data = json.loads(_read_http_text(r))
    docs = (data.get('response') or {}).get('docs') or []
    out = []
    for d in docs:
        ident = d.get('identifier')
        if not ident:
            continue
        title = d.get('title') or ident
        if isinstance(title, list):
            title = title[0] if title else ident
        dls = d.get('downloads')
        meta = f'Archive.org ({dls:,} downloads)' if isinstance(dls, int) else 'Archive.org'
        out.append({
            'title': str(title),
            'url': f'https://archive.org/download/{quote(str(ident))}/',
            'meta': meta,
        })
    return out

def fetch_url_cached(url: str, access: str = None, secret: str = None) -> tuple[list, str | None]:
    """Fetch file listing for a URL, using an in-memory cache keyed by URL+credentials."""
    sig = (url, access, secret)
    if sig in _url_fetch_cache:
        return _url_fetch_cache[sig]
    if is_direct_file_url(url):
        clean_u = url.split('#', 1)[0]
        fname = unquote(os.path.basename(urlsplit(clean_u).path)) or 'download.bin'
        result = ([(fname, '', clean_u)], fname)
    elif is_vimm_url(url):
        result = fetch_vimm_vault_entry(url)
    elif is_lolroms_url(url):
        result = fetch_lolroms_filenames(url)
    elif is_minerva_url(url):
        result = fetch_minerva_filenames(url)
    elif is_view_archive_url(url):
        result = fetch_view_archive_filenames(url, access, secret)
    else:
        result = fetch_archive_filenames(url, access, secret)
    _url_fetch_cache[sig] = result
    return result

def invalidate_url_cache(url: str = None):
    """Invalidate the fetch cache for a specific URL or all URLs."""
    global _url_fetch_cache
    if url is None:
        _url_fetch_cache = {}
    else:
        _url_fetch_cache = {k: v for k, v in _url_fetch_cache.items() if k[0] != url}


def fetch_lolroms_filenames(url: str) -> tuple[list, str | None]:
    """Read archive links from LoLROMs without depending on UL/LI layout."""
    from html.parser import HTMLParser
    from urllib.parse import urljoin, urlsplit, unquote

    url = url.split('#', 1)[0].rstrip('/')
    wayback = is_wayback_lolroms_url(url)
    headers = {
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) '
                      'AppleWebKit/537.36 (KHTML, like Gecko) '
                      'Chrome/124.0.0.0 Safari/537.36',
        'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8',
        'Accept-Language': 'en-US,en;q=0.9',
        'Referer': 'https://lolroms.com/',
    }
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=30) as response:
        content = response.read().decode('utf-8', errors='replace')

    h1 = re.search(r'<h1[^>]*>(.*?)</h1>', content, re.IGNORECASE | re.DOTALL)
    if h1:
        page_title = html.unescape(re.sub(r'<[^>]+>', '', h1.group(1)).strip())
    else:
        host_pos = url.find('lolroms.com')
        path = url[host_pos + len('lolroms.com'):] if host_pos >= 0 else url
        page_title = html.unescape(unquote(path.strip('/')))

    class ArchiveLinks(HTMLParser):
        def __init__(self):
            super().__init__(convert_charrefs=True)
            self.links = []

        def handle_starttag(self, tag, attrs):
            if tag.lower() == 'a':
                href = dict(attrs).get('href')
                if href:
                    self.links.append(href.strip())

    parser = ArchiveLinks()
    parser.feed(content)
    parser.close()

    archive_exts = ('.7z', '.chd', '.flac', '.zip', '.rar', '.iso')
    results = []
    seen = set()
    for href in parser.links:
        href = html.unescape(href).strip()
        if not href:
            continue
        if wayback and 'lolroms.com' in href:
            href = 'https://lolroms.com' + href.split('lolroms.com', 1)[1]
        absolute = urljoin(url + '/', href)
        parts = urlsplit(absolute)
        if parts.netloc.lower() not in ('lolroms.com', 'www.lolroms.com'):
            continue
        if not parts.path.lower().endswith(archive_exts):
            continue
        direct_url = 'https://lolroms.com' + parts.path
        if parts.query:
            direct_url += '?' + parts.query
        if direct_url in seen:
            continue
        seen.add(direct_url)
        fname = html.unescape(unquote(parts.path.rsplit('/', 1)[-1]))
        if fname:
            results.append((fname, '', direct_url))
    return results, page_title


# ── LoLROMs group crawler (separate from ROM download parser) ───────────────
_GROUP_ARCHIVE_EXTS = ('.7z', '.zip', '.rar', '.chd', '.iso', '.flac')

class _GroupLinkParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.hrefs = []

    def handle_starttag(self, tag, attrs):
        if tag.lower() == 'a':
            href = dict(attrs).get('href')
            if href:
                self.hrefs.append(href)


def _group_canonical_url(url):
    """Only first-party LoLROMs directory paths; never crawl foreign hosts."""
    parts = urlsplit(url)
    if parts.scheme not in ('http', 'https') or parts.hostname not in ('lolroms.com', 'www.lolroms.com'):
        return None
    path = parts.path.rstrip('/')
    segments = [unquote(x) for x in path.split('/') if x]
    if any(x in ('.', '..') or '/' in x or '\\' in x for x in segments):
        return None
    encoded = '/' + '/'.join(quote(x, safe='()!$&+,;=@-._~') for x in segments) if segments else '/'
    return 'https://lolroms.com' + encoded


def _group_directory_listing(url):
    """Return (immediate child directories, direct ROM archive count)."""
    headers = {
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124.0 Safari/537.36',
        'Accept': 'text/html,application/xhtml+xml,*/*;q=0.8',
        'Referer': 'https://lolroms.com/',
    }
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=25) as response:
        content = response.read().decode('utf-8', errors='replace')
    parser = _GroupLinkParser()
    parser.feed(content)
    parser.close()
    base = urlsplit(url)
    current = [unquote(x) for x in base.path.split('/') if x]
    children = set()
    roms = set()
    for href in parser.hrefs:
        absolute = _group_canonical_url(urljoin(url.rstrip('/') + '/', html.unescape(href)))
        if absolute is None:
            continue
        parts = urlsplit(absolute)
        segments = [unquote(x) for x in parts.path.split('/') if x]
        if len(segments) != len(current) + 1 or segments[:len(current)] != current:
            continue
        last = segments[-1]
        if last.lower().endswith(_GROUP_ARCHIVE_EXTS):
            roms.add(absolute)
        elif '.' not in last or not last.lower().endswith(('.txt', '.xml', '.json', '.html', '.php', '.dat', '.png', '.jpg', '.torrent', '.nfo')):
            # Only directory targets; no external domains or link to parent.
            children.add(absolute)
    return children, len(roms)


def _group_name_for_url(url, root_url):
    parts = [unquote(x) for x in urlsplit(url).path.split('/') if x]
    root_parts = [unquote(x) for x in urlsplit(root_url).path.split('/') if x]
    if root_parts and parts[:len(root_parts)] != root_parts:
        return None
    return ' - '.join(parts)


# ── MiNERVA group directory discovery ─────────────────────────────────────────

def _minerva_group_url(url):
    """Normalize first-party browse directories only (never follow external links)."""
    from urllib.parse import urlsplit, unquote, quote
    parts = urlsplit(url)
    if parts.scheme not in ('https', 'http') or parts.hostname not in ('minerva-archive.org', 'www.minerva-archive.org'):
        return None
    segments = [unquote(x) for x in parts.path.split('/') if x]
    if not segments or segments[0].lower() != 'browse':
        return None
    if any(x in ('.', '..') or '/' in x or '\\' in x for x in segments):
        return None
    return 'https://minerva-archive.org/' + '/'.join(quote(x, safe='()!$&+,;=@-._~') for x in segments)


def _minerva_group_listing(url):
    """Return (browse child dirs, number of direct ROM files) for Minerva pages."""
    headers = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124.0 Safari/537.36'}
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=30) as response:
        body = response.read().decode('utf-8', errors='replace')
    parser = _GroupLinkParser()
    parser.feed(body)
    parser.close()
    current = [unquote(x) for x in urlsplit(url).path.split('/') if x]
    children, files = set(), set()
    for href in parser.hrefs:
        raw_url = urljoin(url.rstrip('/') + '/', html.unescape(href))
        target = _minerva_group_url(raw_url)
        if target:
            parts = [unquote(x) for x in urlsplit(target).path.split('/') if x]
            if len(parts) == len(current) + 1 and parts[:len(current)] == current:
                children.add(target)
            continue
        # The site exposes files as /rom?name=./Collection/filename.ext links.
        parts = urlsplit(raw_url)
        if parts.hostname in ('minerva-archive.org', 'www.minerva-archive.org') and parts.path.rstrip('/') == '/rom':
            from urllib.parse import parse_qs
            rel = parse_qs(parts.query).get('name', [''])[0].lstrip('./')
            if rel and not rel.endswith('/'):
                files.add(rel)
    return children, len(files)


def _minerva_group_name(url):
    parts = [unquote(x) for x in urlsplit(url).path.split('/') if x]
    return ' - '.join(parts[1:]) if parts and parts[0].lower() == 'browse' else None


def get_remote_headers(url: str, headers: dict) -> dict:
    try:
        req = urllib.request.Request(url, headers=headers, method='HEAD')
        with urllib.request.urlopen(req) as resp:
            return {k.lower(): v for k, v in resp.headers.items()}
    except Exception:
        return {}



def load_etag_cache(cache_path: str) -> dict:
    cache = {}
    if os.path.exists(cache_path):
        with open(cache_path, 'r', encoding='utf-8') as f:
            for line in f:
                line = line.strip()
                if '\t' in line:
                    fn, etag = line.split('\t', 1)
                    cache[fn] = etag
    return cache


def save_etag_cache(cache_path: str, cache: dict, lock: threading.Lock):
    with lock:
        with open(cache_path, 'w', encoding='utf-8') as f:
            for fn, etag in cache.items():
                f.write(f"{fn}\t{etag}\n")


SIZE_CACHE_FILE = '.romgogetter_sizes'

# ── Libretro DAT auto-fetch ────────────────────────────────────────────────────

LIBRETRO_DAT_BASE = 'https://raw.githubusercontent.com/libretro/libretro-database/master/metadat/no-intro/'

# Maps keywords found in collection titles → libretro DAT filename (without .dat)
LIBRETRO_DAT_MAP = {
    'nintendo 3ds':          'Nintendo - Nintendo 3DS',
    'new nintendo 3ds':      'Nintendo - New Nintendo 3DS',
    '3ds':                   'Nintendo - Nintendo 3DS',
    'nintendo ds':           'Nintendo - Nintendo DS',
    'nintendo dsi':          'Nintendo - Nintendo DSi',
    'game boy advance':      'Nintendo - Game Boy Advance',
    'gba':                   'Nintendo - Game Boy Advance',
    'game boy color':        'Nintendo - Game Boy Color',
    'game boy':              'Nintendo - Game Boy',
    'nintendo 64':           'Nintendo - Nintendo 64',
    'n64':                   'Nintendo - Nintendo 64',
    'gamecube':              'Nintendo - GameCube',
    'wii':                   'Nintendo - Wii',
    'wii u':                 'Nintendo - Wii U',
    'nes':                   'Nintendo - Nintendo Entertainment System',
    'super nintendo':        'Nintendo - Super Nintendo Entertainment System',
    'snes':                  'Nintendo - Super Nintendo Entertainment System',
    'playstation':           'Sony - PlayStation',
    'playstation 2':         'Sony - PlayStation 2',
    'ps2':                   'Sony - PlayStation 2',
    'playstation portable':  'Sony - PlayStation Portable',
    'psp':                   'Sony - PlayStation Portable',
    'sega genesis':          'Sega - Mega Drive - Genesis',
    'mega drive':            'Sega - Mega Drive - Genesis',
    'sega saturn':           'Sega - Saturn',
    'dreamcast':             'Sega - Dreamcast',
    'game gear':             'Sega - Game Gear',
    'sega master system':    'Sega - Master System - Mark III',
    'atari 2600':            'Atari - 2600',
    'atari 7800':            'Atari - 7800',
    'atari jaguar':          'Atari - Jaguar',
    'neo geo pocket':        'SNK - Neo Geo Pocket Color',
    'turbografx':            'NEC - PC Engine - TurboGrafx-16',
}

def detect_libretro_dat(page_title: str) -> str | None:
    """Detect libretro DAT filename from collection page title."""
    if not page_title:
        return None
    lower = page_title.lower()
    # Try longest match first
    for keyword in sorted(LIBRETRO_DAT_MAP, key=len, reverse=True):
        if keyword in lower:
            return LIBRETRO_DAT_MAP[keyword]
    return None

def fetch_libretro_dat(dat_name: str) -> str | None:
    """Fetch a libretro DAT file from GitHub raw. Returns content or None."""
    from urllib.parse import quote
    url = LIBRETRO_DAT_BASE + quote(dat_name + '.dat')
    try:
        req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:124.0) Gecko/20100101 Firefox/124.0'})
        with urllib.request.urlopen(req, timeout=15) as resp:
            return resp.read().decode('utf-8', errors='replace')
    except Exception:
        return None

def parse_libretro_dat_serials(content: str) -> dict:
    """Parse clrmamepro DAT content. Returns {filename_no_ext: serial}."""
    serial_map = {}
    # Match game blocks
    game_re  = re.compile(r'game\s*\((.+?)\n\)', re.DOTALL)
    rom_re   = re.compile(r'rom\s*\(\s*name\s+"([^"]+)"')
    serial_re = re.compile(r'serial\s+"([^"]+)"')
    for game_block in game_re.finditer(content):
        block = game_block.group(1)
        serial_m = serial_re.search(block)
        if not serial_m:
            continue
        serial = serial_m.group(1)
        for rom_m in rom_re.finditer(block):
            rom_name = rom_m.group(1)
            # Strip extension for matching
            key = os.path.splitext(rom_name)[0]
            serial_map[key] = serial
    return serial_map  # {filename_no_ext: serial}


# ── GitHub API helpers ───────────────────────────────────────────────────────
_github_token = ''  # set by app at fetch time

def _gh_headers(token=None):
    h = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64)',
         'Accept': 'application/vnd.github.v3+json'}
    t = token or _github_token
    if t:
        h['Authorization'] = f'token {t}'
    return h

# ── Title matching helpers (fuzzy + token, used in compat and exclude matching) ──

from difflib import SequenceMatcher as _SM

def _deaccent(s):
    for a, b in [('ö','o'),('ü','u'),('ä','a'),('ë','e'),('ï','i'),
                 ('Ö','o'),('Ü','u'),('Ä','a'),
                 ('á','a'),('é','e'),('í','i'),('ó','o'),('ú','u'),
                 ('à','a'),('è','e'),('ì','i'),('ò','o'),('ù','u'),
                 ('â','a'),('ê','e'),('î','i'),('ô','o'),('û','u'),
                 ('ñ','n'),('ç','c'),('š','s'),('ž','z'),('č','c'),
                 ('ō','o'),('ū','u'),('ā','a'),('ē','e'),('ī','i')]:
        s = s.replace(a, b)
    return s

_STOPWORDS_C = {'a','an','the','of','in','on','at','to','for','and','or','with','by','from','is','as','but','up','if','edition','ver','version','complete','definitive','remastered','ea','sports'}
_BRACKET_C   = re.compile(r'(?<=\S)\s*[\[(][^\]\)]*[\]\)]')

def _cstrip(s):
    s = _BRACKET_C.sub('', s)
    s = re.sub(r'^[\[(]([^\]\)]+)[\]\)]$', r'\1', s.strip())
    s = re.sub(r'[:\-]\s*(the|a|an)\s*$', '', s, flags=re.IGNORECASE)
    return re.sub(r'\s{2,}', ' ', s).strip()

def _ctokenize(s):
    s = _deaccent(_cstrip(s)).lower()
    s = re.sub(r'[:\-\u2013\u2014,\'"()!®™]', ' ', s)
    return set(re.findall(r'[a-z0-9]+', s))

def _cnorm(s):
    n = re.sub(r'[^a-z0-9]', '', _deaccent(_cstrip(s)).lower())
    return _TITLE_ALIASES.get(n, n)

def _cscore(rom, compat):
    ta, tb = _ctokenize(rom), _ctokenize(compat)
    jaccard = len(ta & tb) / len(ta | tb) if ta and tb else 0.0
    na, nb  = _cnorm(rom), _cnorm(compat)
    fuzzy   = _SM(None, na, nb).ratio() if na and nb else 0.0
    base    = 0.5 * jaccard + 0.5 * fuzzy
    ca = ta - _STOPWORDS_C
    cb = tb - _STOPWORDS_C
    if ca and cb:
        shared_words = {t for t in (ca & cb) if not re.match(r'^\d+$', t)}
        nums_a = {t for t in ca if re.match(r'^\d+$', t)}
        nums_b = {t for t in cb if re.match(r'^\d+$', t)}
        words_a = ca - nums_a
        words_b = cb - nums_b
        # Same non-numeric words but different numbers = different entry (e.g. Madden NFL 10 vs 13)
        if words_a and words_a == words_b and nums_a and nums_b and nums_a != nums_b:
            return 0.0
        if not shared_words:
            # Allow if cnorms match exactly (e.g. "Factotum 90" vs "factotum90")
            if na and nb and na == nb:
                return 1.0  # exact cnorm match — treat as perfect
            # Allow pure-number titles (e.g. "140")
            if ca == cb and ca:
                pass  # fall through to subset check
            else:
                return 0.0
        shorter, longer = (ca, cb) if len(ca) <= len(cb) else (cb, ca)
        if shorter <= longer:
            # Allow single meaningful token if it's a real word (len >= 4), not just "2" or "hd"
            tok = next(iter(shorter)) if len(shorter) == 1 else None
            qualifies = len(shorter) >= 2 or (tok and len(tok) >= 4 and not re.match(r'^\d+$', tok))
            # Single-token rom: match if compat has no extra numbers (different sequel)
            extra_nums = (cb - ca) & {t for t in cb if re.match(r'^\d+$', t)}
            # If compat adds a number the rom doesn't have, it's a numbered sequel — block
            if extra_nums and not nums_a:
                return 0.0
            elif qualifies and (len(shorter) >= 2 or (fuzzy >= 0.4 and not extra_nums)):
                return max(base, 0.5 + 0.5 * (len(shorter) / len(longer)))

    return base

def normalize_title(title: str) -> str:
    """Strip leading articles in any language for grouping purposes."""
    articles = (
        # English
        'The ', 'A ', 'An ',
        # French
        "L'", 'Le ', 'La ', 'Les ', 'Un ', 'Une ', 'Des ',
        # German
        'Der ', 'Die ', 'Das ', 'Ein ', 'Eine ',
        # Spanish
        'El ', 'Los ', 'Las ', 'Un ', 'Una ',
        # Italian
        'Il ', 'Lo ', 'Gli ', 'Un ', 'Uno ', 'Una ',
        # Portuguese
        'O ', 'A ', 'Os ', 'As ', 'Um ', 'Uma ',
        # Dutch
        'De ', 'Het ', 'Een ',
    )
    for art in articles:
        if title.startswith(art):
            return title[len(art):]
    return title


def has_non_english_article(title: str) -> bool:
    """Return True if title starts with a non-English language article."""
    articles = (
        # French
        "L'", "Le ", "La ", "Les ", "Un ", "Une ", "Des ",
        # German
        "Der ", "Die ", "Das ", "Ein ", "Eine ", "Des ", "Dem ",
        # Spanish
        "El ", "Los ", "Las ", "Un ", "Una ", "Unos ", "Unas ",
        # Italian
        "Il ", "Lo ", "Gli ", "Un ", "Uno ", "Una ",
        # Portuguese
        "O ", "A ", "Os ", "As ", "Um ", "Uma ",
        # Dutch
        "De ", "Het ", "Een ",
    )
    for art in articles:
        if title.startswith(art):
            return True
    return False


def load_size_cache(dest_dir: str) -> dict:
    """Load filename→exact_bytes mapping from local dot file."""
    path = os.path.join(dest_dir, SIZE_CACHE_FILE)
    cache = {}
    try:
        if os.path.exists(path):
            with open(path, 'r', encoding='utf-8') as f:
                for line in f:
                    line = line.strip()
                    if '\t' in line:
                        fn, size = line.split('\t', 1)
                        cache[fn] = int(size)
    except Exception:
        pass
    return cache


def save_size_cache(dest_dir: str, cache: dict, lock: threading.Lock):
    path = os.path.join(dest_dir, SIZE_CACHE_FILE)
    with lock:
        try:
            with open(path, 'w', encoding='utf-8') as f:
                for fn, size in cache.items():
                    f.write(f"{fn}\t{size}\n")
        except Exception:
            pass



def fetch_file_hashes(base_url: str, headers: dict) -> dict:
    identifier = base_url.rstrip('/').split('/')[-1]
    api_url    = f"https://archive.org/metadata/{identifier}"
    try:
        req = urllib.request.Request(api_url, headers=headers)
        with urllib.request.urlopen(req, timeout=30) as resp:
            data = json.loads(resp.read().decode('utf-8'))
    except Exception:
        return {}
    hashes = {}
    for f in data.get('files', []):
        name = f.get('name', '')
        if name:
            hashes[name] = {
                'md5':  f.get('md5',  ''),
                'size': int(f.get('size', 0) or 0),
            }
    return hashes


def compute_md5(path: str) -> str:
    h = hashlib.md5()
    with open(path, 'rb') as f:
        while chunk := f.read(CHUNK_SIZE):
            h.update(chunk)
    return h.hexdigest()


def verify_file(path: str, expected: dict) -> tuple[bool, str]:
    local_size = os.path.getsize(path)
    exp_size   = expected.get('size', 0)
    if exp_size and local_size != exp_size:
        return False, f"size mismatch (local {local_size} != expected {exp_size})"
    if expected.get('md5'):
        if compute_md5(path) != expected['md5']:
            return False, "MD5 mismatch"
        return True, 'md5 ok'
    return True, 'size ok'


# ── Compatibility sources ──────────────────────────────────────────────────────

def _compat_fetch_rpcs3() -> dict:
    """Fetch RPCS3 PS3 compatibility. Returns {normalized_title: (status, color)}."""
    import json as _json
    STATUS_COLORS = {
        'Playable': GREEN, 'Ingame': YELLOW, 'Intro': '#ff8c00',
        'Loadable': RED,   'Nothing': RED,
    }
    # 1. Fetch title ID mapping
    req = urllib.request.Request(
        'https://raw.githubusercontent.com/aldostools/Resources/refs/heads/main/titleid.txt',
        headers={'User-Agent': 'Mozilla/5.0'})
    with urllib.request.urlopen(req, timeout=30) as r:
        txt = r.read().decode('utf-8', errors='replace')
    id_to_title = {}
    for line in txt.splitlines():
        parts = line.strip().split('\t')
        if len(parts) < 2:
            parts = line.strip().split(' ', 1)
        if len(parts) >= 2:
            id_to_title[parts[0].strip()] = parts[1].strip()
    print(f'[RPCS3] titleid: {len(id_to_title)} entries, sample: {list(id_to_title.items())[:2]}')

    # 2. Fetch compat — key is "results" not "return"
    req2 = urllib.request.Request('https://rpcs3.net/compatibility?api=v1&export',
                                  headers={'User-Agent': 'Mozilla/5.0'})
    with urllib.request.urlopen(req2, timeout=30) as r:
        data = _json.loads(r.read())
    ret = data.get('results', data.get('return', {}))
    print(f'[RPCS3] compat: {len(ret)} entries, first: {next(iter(ret.items()), None)}')

    # 3. Join - keep best status per title, prefer clean titles over variants
    STATUS_RANK = {'Playable': 0, 'Ingame': 1, 'Intro': 2, 'Loadable': 3, 'Nothing': 4}
    VARIANT_WORDS = re.compile(r'\\b(move|demo|trial|sample|network|online|soundtrack|beta|promo)\\b', re.IGNORECASE)
    statuses = {}
    # Sort by title length ascending so clean titles are processed first
    sorted_items = sorted(ret.items(), key=lambda x: len(id_to_title.get(x[0], '')))
    for game_id, info in sorted_items:
        status = info.get('status', '')
        if status not in STATUS_COLORS:
            continue
        # Title is nested in patchsets or directly on info; fall back to id_to_title
        title = ''
        try:
            title = info['patchsets'][0]['packages'][0]['titles'][0]['title']
        except (KeyError, IndexError, TypeError):
            pass
        if not title:
            title = info.get('title', '') or id_to_title.get(game_id, '')
        if not title:
            continue
        norm = normalize_title(title).lower()
        norm_clean = re.sub(r'[^a-z0-9]', '', norm)
        # If this title has variant words and a clean version exists, skip
        if VARIANT_WORDS.search(title):
            # Strip both (...) and [...] variant groups, then check for plain title
            base_norm = re.sub(r'\\s*\\([^)]*\\)', '', norm)
            base_norm = re.sub(r'\\s*\\[[^\\]]*\\]', '', base_norm).strip()
            base_norm = re.sub(r'\s+', ' ', base_norm).strip()
            if base_norm in statuses:
                continue
        if norm not in statuses or STATUS_RANK.get(status, 99) < STATUS_RANK.get(statuses[norm][0], 99):
            statuses[norm] = (status, STATUS_COLORS[status])
    return statuses


def _compat_fetch_eden(*, progress_cb=None) -> dict:
    """Fetch Eden Switch compatibility from EmuReady (paginated batch tRPC)."""
    import json as _json, urllib.parse as _up
    RANK_MAP = {
        1: ('Perfect',  '#4a9eff'),
        2: ('Playable', GREEN),
        3: ('Ingame',   YELLOW),
        4: ('Intro',    '#ff8c00'),
        5: ('Nothing',  RED),
    }
    EMULATOR_ID = '43bfc023-ec22-422d-8324-048a8ec9f28f'
    BASE = ('https://www.emuready.com/api/trpc/users.me,systems.get,devices.get,'
            'socs.get,emulators.get,listings.performanceScales,listings.get')
    HEADERS = {
        'accept': '*/*',
        'content-type': 'application/json',
        'referer': 'https://www.emuready.com/listings?emulatorIds=%5B%2243bfc023-ec22-422d-8324-048a8ec9f28f%22%5D&page=1',
        'sec-fetch-dest': 'empty',
        'sec-fetch-mode': 'cors',
        'sec-fetch-site': 'same-origin',
        'user-agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/147.0.0.0 Safari/537.36',
    }
    try:
        import cloudscraper as _cs
        scraper = _cs.create_scraper()
        def _get(url): return scraper.get(url, headers=HEADERS, timeout=30)
    except ImportError:
        def _get(url):
            req = urllib.request.Request(url, headers=HEADERS)
            class _R:
                def __init__(self, r): self.status_code = r.status; self._d = r.read()
                def json(self): return _json.loads(self._d)
            return _R(urllib.request.urlopen(req, timeout=30))
    statuses = {}
    page = 1
    while True:
        payload = {
            '0': {'json': None, 'meta': {'values': ['undefined']}},
            '1': {'json': None, 'meta': {'values': ['undefined']}},
            '2': {'json': {'limit': 10000}},
            '3': {'json': {'limit': 10000}},
            '4': {'json': {'limit': 100}},
            '5': {'json': None, 'meta': {'values': ['undefined']}},
            '6': {'json': {'page': page, 'limit': 100, 'emulatorIds': [EMULATOR_ID]}},
        }
        url = f'{BASE}?batch=1&input={_up.quote(_json.dumps(payload))}'
        if progress_cb: progress_cb(f'EmuReady page {page}...')
        r = _get(url)
        if r.status_code != 200:
            break
        listings = r.json()[6].get('result', {}).get('data', {}).get('json', {}).get('listings', [])
        if not listings:
            break
        for item in listings:
            if item.get('emulatorId') != EMULATOR_ID:
                continue
            title = item.get('game', {}).get('title', '')
            rank  = item.get('performance', {}).get('rank', 99)
            if not title:
                continue
            status, color = RANK_MAP.get(min(rank, 5), ('Unknown', FG2))
            norm = normalize_title(title)
            # Keep best rank (lowest number) across multiple device reports
            if norm not in statuses or rank < statuses[norm][2]:
                statuses[norm] = (status, color, rank)
        if len(listings) < 100:
            break
        page += 1
    return {k: v[:2] for k, v in statuses.items()}


def _compat_fetch_azahar() -> dict:
    """Fetch Azahar 3DS compatibility from GitHub JSON file."""
    import json as _json
    STATUS_MAP = {
        0: ('Perfect',  '#4a9eff'),
        1: ('Playable', GREEN),
        2: ('Ingame',   YELLOW),
        3: ('Ingame -', YELLOW),
        4: ('Intro',    '#ff8c00'),
        5: ('Nothing',  RED),
    }
    url = ('https://raw.githubusercontent.com/azahar-emu/compatibility-list'
           '/master/compatibility_list.json')
    req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
    with urllib.request.urlopen(req, timeout=30) as r:
        data = _json.loads(r.read())
    statuses = {}
    for entry in data:
        rating = entry.get('compatibility', 99)
        title  = entry.get('title', '').strip()
        if not title:
            continue
        if rating == 99:
            status, color = 'Unknown', '#9b59b6'
        elif rating not in STATUS_MAP:
            continue
        else:
            status, color = STATUS_MAP[rating]
        norm = _deaccent(normalize_title(title)).lower()
        if norm not in statuses:
            statuses[norm] = (status, color)
    return statuses


def _compat_fetch_pcsx2() -> dict:
    """Fetch PCSX2 PS2 compatibility from GameIndex.yaml via GitHub API."""
    import json as _json
    # compat: 0=Unknown, 1=Nothing, 2=Intro, 3=Menu, 4=Ingame, 5=Playable, 6=Perfect
    STATUS_MAP = {
        6: ('Perfect',    '#4a9eff'),
        5: ('Playable',   GREEN),
        4: ('Ingame',     YELLOW),
        3: ('Menu',       '#ff8c00'),
        2: ('Intro',      '#ff8c00'),
        1: ('Nothing',    RED),
        0: ('Unknown',    '#9b59b6'),
    }
    # Fetch GameIndex.yaml directly from raw GitHub (no API, no rate limit, no size limit)
    url = 'https://raw.githubusercontent.com/PCSX2/pcsx2/master/bin/resources/GameIndex.yaml'
    yaml_text = _fetch_html_cached(url, {'User-Agent': 'Mozilla/5.0'})
    statuses = {}
    # Parse YAML manually — each entry: "SERIAL-12345:\n  name: \"Game Title\"\n  compat: N"
    # GameIndex.yaml omits compat: for entries that are implicitly Playable (5).
    # We default current_compat to 5 at the start of each serial block so those
    # entries are correctly captured instead of silently dropped.
    current_name = None
    current_compat = 5  # implicit default: Playable
    for line in yaml_text.splitlines():
        stripped = line.strip()
        if stripped.startswith('name:') and not stripped.startswith('name-'):
            val = stripped[5:].strip().strip('"').strip("'")
            current_name = val
        elif stripped.startswith('compat:'):
            try:
                current_compat = int(stripped[7:].strip())
            except ValueError:
                current_compat = 5
        elif stripped == '' or (not line.startswith(' ') and not line.startswith('\t') and stripped.endswith(':')):
            # New serial block or blank line — store previous entry
            if current_name and current_compat in STATUS_MAP:
                norm = normalize_title(current_name).lower()
                if norm not in statuses or STATUS_MAP[current_compat][0] != 'Unknown':
                    statuses[norm] = STATUS_MAP[current_compat]
            if stripped.endswith(':'):
                current_name = None
                current_compat = 5  # reset to implicit default for next block
    # Store last entry
    if current_name and current_compat in STATUS_MAP:
        norm = normalize_title(current_name).lower()
        if norm not in statuses:
            statuses[norm] = STATUS_MAP[current_compat]
    return statuses


def _compat_fetch_cemu() -> dict:
    """Fetch CEMU Wii U compatibility from compat.cemu.info."""
    import html as _html
    STATUS_COLORS = {
        'Perfect': '#4a9eff', 'Playable': GREEN, 'Runs': YELLOW,
        'Loads': '#ff8c00', 'Unplayable': RED,
    }
    req = urllib.request.Request('https://compat.cemu.info/',
                                 headers={'User-Agent': 'Mozilla/5.0'})
    with urllib.request.urlopen(req, timeout=30) as r:
        html_body = r.read().decode('utf-8', errors='replace')
    statuses = {}
    # Status is an image: smiley-5=Perfect, smiley-4=Playable, smiley-3=Runs,
    #                      smiley-2=Loads, smiley-1=Unplayable
    IMG_STATUS = {
        'smiley-5': ('Perfect',    '#4a9eff'),
        'smiley-4': ('Playable',   GREEN),
        'smiley-3': ('Runs',       YELLOW),
        'smiley-2': ('Loads',      '#ff8c00'),
        'smiley-1': ('Unplayable', RED),
        'unknown':  ('Unknown',    '#9b59b6'),
    }
    table_m = re.search(r'<table[^>]*>(.*?)</table>', html_body, re.DOTALL)
    if table_m:
        for row in re.finditer(r'<tr[^>]*>(.*?)</tr>', table_m.group(1), re.DOTALL):
            cells = re.findall(r'<td[^>]*>(.*?)</td>', row.group(1), re.DOTALL)
            if len(cells) < 5:
                continue
            # td[1]: title link
            a_m = re.search(r'<a[^>]+>([^<]+)</a>', cells[0])
            if not a_m:
                continue
            title = _html.unescape(a_m.group(1)).strip()
            # td[5]: smiley image — extract key from src e.g. "smiley-4.png"
            img_m = re.search(r'(smiley-\d+|unknown)', cells[4])
            if not img_m:
                continue
            status, color = IMG_STATUS.get(img_m.group(1), (None, None))
            if title and status:
                norm = normalize_title(title).lower()
                if norm not in statuses:
                    statuses[norm] = (status, color)
    return statuses


def _compat_fetch_xenia() -> dict:
    """Fetch Xenia Xbox 360 compatibility via GitHub issues API."""
    import json as _json
    # Xenia canary uses state-* prefixed labels
    LABEL_MAP = {
        'state-playable':  ('Playable',  GREEN),
        'state-gameplay':  ('Gameplay',  YELLOW),
        'state-intro':     ('Intro',     '#ff8c00'),
        'state-starts':    ('Starts',    '#ff8c00'),
        'state-nothing':   ('Nothing',   RED),
    }
    statuses = {}
    page = 1
    while True:
        url = (f'https://api.github.com/repos/xenia-canary/game-compatibility'
               f'/issues?state={"all" if _github_token else "open"}&per_page=100&page={page}')
        req = urllib.request.Request(url, headers=_gh_headers())
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                issues = _json.loads(r.read())
        except urllib.error.HTTPError as e:
            if e.code == 403:
                raise RuntimeError('Github limit reached. Enter github token:')
            if e.code == 422:
                if not statuses:
                    raise RuntimeError('Github limit reached. Enter github token:')
                break
            raise
        if not issues:
            break
        for issue in issues:
            title  = issue.get('title', '')
            labels = [l['name'] for l in issue.get('labels', [])]
            # Match state-* label
            matched = next((LABEL_MAP[l] for l in labels if l in LABEL_MAP), None)
            if title and matched:
                status, color = matched
                # Strip game ID prefix e.g. "5553083B - Assassin's Creed II"
                clean = re.sub(r'^[0-9A-Fa-f]{8}\s*-\s*', '', title).strip()
                norm  = normalize_title(clean).lower()
                if norm not in statuses:
                    statuses[norm] = (status, color)
        if len(issues) < 100:
            break
        page += 1
    return statuses


def _compat_fetch_teknoparrot() -> dict:
    """Fetch TeknoParrot arcade compatibility from teknoparrot.com."""
    STATUS_COLORS = {
        'Perfect':   GREEN,
        'Great':     GREEN,
        'Issues':    YELLOW,
        'Unplayable': RED,
        'Unknown':   FG2,
    }
    req = urllib.request.Request(
        'https://teknoparrot.com/en/Compatibility/Index',
        headers={'User-Agent': 'Mozilla/5.0'})
    with urllib.request.urlopen(req, timeout=30) as r:
        html = r.read().decode('utf-8', errors='replace')
    # Parse rows: each row has two <td> with same game name, then status, genre, system
    statuses = {}
    for m in re.finditer(
            r'<tr[^>]*>.*?<td[^>]*>.*?</td>.*?<td[^>]*>(.*?)</td>.*?'
            r'<td[^>]*>(.*?)</td>',
            html, re.DOTALL):
        name   = re.sub(r'<[^>]+>', '', m.group(1)).strip()
        status = re.sub(r'<[^>]+>', '', m.group(2)).strip()
        if name and status in STATUS_COLORS:
            norm = normalize_title(name).lower()
            if norm not in statuses:
                mapped_status = 'Playable' if status == 'Great' else status
                statuses[norm] = (mapped_status, STATUS_COLORS[status])
    return statuses


def _compat_fetch_vita3k() -> dict:
    """Fetch Vita3K PS Vita compatibility via GitHub Issues API (state=open)."""
    import json as _json
    LABEL_MAP = {
        'Playable':  ('Playable',  GREEN),
        'Ingame +':  ('Ingame +',  GREEN),
        'Ingame -':  ('Ingame -',  YELLOW),
        'Menu':      ('Menu',      '#ff8c00'),
        'Intro':     ('Intro',     '#ff8c00'),
        'Bootable':  ('Bootable',  RED),
        'Nothing':   ('Nothing',   RED),
    }
    statuses = {}
    page = 1
    while True:
        url = ('https://api.github.com/repos/Vita3K/compatibility'
               f'/issues?state={"all" if _github_token else "open"}&per_page=100&page={page}')
        req = urllib.request.Request(url, headers=_gh_headers())
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                remaining = int(r.headers.get('X-RateLimit-Remaining', 999))
                issues = _json.loads(r.read())
        except urllib.error.HTTPError as e:
            if e.code == 403:
                raise RuntimeError(
                    'Github limit reached. Enter github token:')
            if e.code == 422:
                if not statuses:
                    raise RuntimeError('Github limit reached. Enter github token:')
                break
        if not issues:
            break
        for issue in issues:
            raw_title = issue.get('title', '')
            labels    = [l['name'] for l in issue.get('labels', [])]
            matched   = next((LABEL_MAP[l] for l in labels if l in LABEL_MAP), None)
            if raw_title and matched:
                status, color = matched
                # Strip title ID suffix: "Persona 4 Golden [PCSE00120]"
                clean = re.sub(r'\s*[\[(][A-Z]{4}\d{5}[\])]\s*$', '', raw_title).strip()
                clean = re.sub(r'\s+', ' ', clean).strip()
                norm  = normalize_title(clean).lower()
                if norm not in statuses:
                    statuses[norm] = (status, color)
        if len(issues) < 100:
            break
        page += 1
    return statuses



def _compat_fetch_ppsspp(progress_cb=None) -> dict:
    """Fetch PPSSPP PSP compatibility from report.ppsspp.org paginated HTML."""
    import html as _html

    STATUS_COLOR = {
        'Perfect':      '#4a9eff',
        'Playable':     GREEN,
        'Ingame':       YELLOW,
        'Menu':         '#ff8c00',
        'Intro':        '#ff8c00',
        'Broken':       RED,
        'Unknown':      '#9b59b6',
        'Unreported':   '#9b59b6',
    }

    _ROW_RE  = re.compile(
        r'<tr class="games">.*?<a href="[^"]*" class="title">(.*?)</a>.*?'
        r'<span class="label[^"]*">([^<]+)</span>',
        re.DOTALL)
    _PAGE_RE = re.compile(r'\?page=(\d+)')

    statuses = {}
    page = 1
    headers = {
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120.0',
        'Accept': 'text/html,application/xhtml+xml',
        'Accept-Language': 'en-US,en;q=0.9',
    }

    max_page = None
    while True:
        url = f'https://report.ppsspp.org/games?page={page}'
        req = urllib.request.Request(url, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                html_text = r.read().decode('utf-8', errors='replace')
        except urllib.error.HTTPError as e:
            if page == 1:
                raise RuntimeError(f'PPSSPP report site unavailable: {e.code}')
            break

        if max_page is None:
            pages_found = [int(p) for p in _PAGE_RE.findall(html_text)]
            max_page = max(pages_found) if pages_found else 1

        rows = _ROW_RE.findall(html_text)
        if not rows:
            break

        if progress_cb:
            _pg, _mx = page, max_page
            progress_cb(f'Fetching page {_pg}/{_mx}...')

        for raw_title, status_text in rows:
            title = _html.unescape(raw_title).strip()
            status = _html.unescape(status_text).strip()
            if status == 'Unreported':
                status = 'Unknown'
            color = STATUS_COLOR.get(status, '#9b59b6')
            if not title or not status:
                continue
            norm = normalize_title(title).lower()
            if norm not in statuses:
                statuses[norm] = (status, color)

        if page >= max_page:
            break
        page += 1

    return statuses


COMPAT_SOURCES = {
    'RPCS3 (PS3)':       {'fetch': _compat_fetch_rpcs3,  'platform': 'Sony PlayStation 3'},
    'Eden (Switch)':     {'fetch': _compat_fetch_eden,    'platform': 'Nintendo Switch'},
    'PCSX2 (PS2)':      {'fetch': _compat_fetch_pcsx2,   'platform': 'Sony PlayStation 2'},
    'Azahar (3DS)':     {'fetch': _compat_fetch_azahar,  'platform': 'Nintendo 3DS'},
    'CEMU (Wii U)':      {'fetch': _compat_fetch_cemu,    'platform': 'Nintendo Wii U'},
    'Xenia (Xbox 360)':  {'fetch': _compat_fetch_xenia,   'platform': 'Microsoft Xbox 360'},
    'TeknoParrot (Arcade)': {'fetch': _compat_fetch_teknoparrot, 'platform': 'Arcade'},
    'Vita3K (PS Vita)':  {'fetch': _compat_fetch_vita3k,  'platform': 'Sony PlayStation Vita'},
    'PPSSPP (PSP)':      {'fetch': _compat_fetch_ppsspp,  'platform': 'Sony PlayStation Portable'},
}

# ── Main App ──────────────────────────────────────────────────────────────────

