"""Check the PIUIDSM blog for new packs, download what's missing (NO BGA), and organize every song into one folder:
<PIUIDSM folder>/Pump It Up ID - StepMania/song_folder/files  (older copies of repeated songs go to outdated_songs).

  python piu_sync.py            # check + download + organize anything new
  python piu_sync.py --dry-run  # only list what it would do
  python piu_sync.py --bga      # prefer BGA builds instead of NO BGA
  python piu_sync.py --redo V.3.3.0   # forget a pack's state and fetch it again

State lives in state.json next to this script. A pack is only marked done after it
downloaded AND extracted cleanly.
"""
import asyncio, html, json, os, re, shutil, subprocess, sys, tempfile, types, urllib.request, zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
RARS = os.path.join(HERE, 'rars')
ORGANIZED = os.path.join(HERE, 'organized')   # fixed: holds outdated_songs and the temporary extraction folders
OUT = ORGANIZED      # the folder that CONTAINS the songs folder (by default; outdated_songs always lives in <program folder>/organized)
STATE = os.path.join(HERE, 'state.json')
FEED = 'https://pumpitupidstepmania.blogspot.com/feeds/posts/default?alt=json&max-results=500'
def find_unrar():
    for c in (r'C:\Program Files\WinRAR\UnRAR.exe', r'C:\Program Files (x86)\WinRAR\UnRAR.exe'):
        if os.path.exists(c):
            return c
    return shutil.which('UnRAR') or shutil.which('unrar') or r'C:\Program Files\WinRAR\UnRAR.exe'


UNRAR = find_unrar()
UNRAR_QUIET = False          # the manager sets this so UnRAR does not write over its screen
SIM = ('.sm', '.ssc')
# links that appear on every post (common pack, fixes) - never a version's own download
SHARED_IDS = {'1iwms8-DBJJXFfOGk2jedpZats0-tlIJU', '18MhKccycoflUlu4k1Ndk354GD35D1V0T',
              '1bSm4LVYkypd4LOtNbSsmf5iP0HaLoO3o', '1JNCr3OzRuJGEinWjkOEx8LIsOGcWWX8g'}
BLOG_SONGS = {}              # pack key -> song titles listed in the blog post (filled by fetch_posts)
BLOGS = {}                   # pack key -> URL of the blog post (filled by fetch_posts)
DATES = {}                   # pack key -> post date as MM/DD/YYYY (filled by fetch_posts)
DRY = '--dry-run' in sys.argv
PREFER_BGA = '--bga' in sys.argv


# ---------------------------------------------------------------- blog
def fetch_posts():
    req = urllib.request.Request(FEED, headers={'User-Agent': 'Mozilla/5.0'})
    data = json.load(urllib.request.urlopen(req, timeout=60))
    packs = {}
    for e in data['feed']['entry']:
        body = e.get('content', {}).get('$t', '')
        text = html.unescape(re.sub(r'<[^>]+>', ' ', body))
        text = re.sub(r'\s+', ' ', text)
        m = re.search(r'V\.\s*(\d+\.\d+\.\d+)(?:\s*PART\s*(\d))?', text, re.I)
        if not m:
            continue
        key = 'V.' + m.group(1) + (f'_PART{m.group(2)}' if m.group(2) else '')
        links = []
        for href, label in re.findall(r'<a[^>]+href="([^"]+)"[^>]*>(.*?)</a>', body, re.S | re.I):
            label = re.sub(r'\s+', ' ', html.unescape(re.sub(r'<[^>]+>', ' ', label))).strip()
            links.append((html.unescape(href), label))
        url = pick_link(links)
        if url:
            packs[key] = url
            y, mo, d = e['published']['$t'][:10].split('-')      # the blog's own calendar date
            DATES[key] = f'{mo}/{d}/{y}'
            BLOGS[key] = next((l['href'] for l in e.get('link', []) if l.get('rel') == 'alternate'), '')
            BLOG_SONGS[key] = post_titles(body)
    return packs


def post_titles(body):
    """Song titles ('Artist - Title (BPM n)' lines) listed in a post, without the shared Unreleased Songs Pack."""
    text = html.unescape(re.sub(r'<[^>]+>', '', re.sub(r'<br\s*/?>|</p>|</div>|</li>', '\n', body))).replace('\xa0', ' ')
    head = re.split(r'DOWNLOAD|OLD VERSION|UNRELEASE', text)[0]       # the button text is upper-case; intro prose says 'Download and play'
    if re.search(r'^\s*NEW SONGS\b.*$', head, re.M):
        head = re.split(r'^\s*NEW SONGS\b.*$', head, 1, re.M)[1]       # patch posts: skip the "What's new" changelog above the list
    out = []
    for line in head.splitlines():
        line = re.sub(r'\s*\|.*$|\s*\(BPM[^)]*\).*$', '', re.sub(r'^[-*\u2022]\s+', '', line.strip()))
        if ' - ' in line and len(line) < 120 and not re.match(r'^[SD]\d', line):
            out.append(line.split(' - ', 1)[1].strip())
    return out


def link_id(url):
    m = re.search(r'/(?:file/d|folders)/([\w-]+)', url)
    return m.group(1) if m else None


def pick_link(links):
    cands = []
    for href, label in links:
        up = label.upper()
        if not (up.startswith('DOWNLOAD LINK') or re.match(r'DOWNLOAD V\.', up)):
            continue
        if 'mega.nz' not in href and 'drive.google.com' not in href:
            continue
        if link_id(href) in SHARED_IDS:
            continue
        cands.append((href, up))
    if not cands:
        return None
    nobga = [h for h, l in cands if 'NO BGA' in l and 'WITH BGA' not in l]
    bga = [h for h, l in cands if 'BGA' in l and 'NO BGA' not in l]
    if PREFER_BGA and bga:
        return bga[0]
    return (nobga or [cands[0][0]])[0]


# ---------------------------------------------------------------- download
def find_archive(rars, key):
    """An archive of this pack already in the RARs folder: 'V.3.3.0.rar', 'V.3.3.0 (No BGA).zip', ... (never a .part file).
    The exact 'KEY.rar' wins. 'V.3.5.0' does not match the files of 'V.3.5.0_PART1'."""
    try:
        names = os.listdir(rars)
    except OSError:
        return None
    pat = re.compile(re.escape(key) + r'(?:[ (\-].*)?\.(?:rar|zip)', re.I)
    hits = sorted(n for n in names if pat.fullmatch(n) and os.path.isfile(os.path.join(rars, n)))
    hits.sort(key=lambda n: n.lower() != (key + '.rar').lower())
    return os.path.join(rars, hits[0]) if hits else None


def gdrive(url, dest_dir, name):
    import gdown
    os.makedirs(dest_dir, exist_ok=True)
    if '/folders/' in url:
        files = gdown.download_folder(url, output=dest_dir, quiet=True, skip_download=True,
                                      use_cookies=False) or []
        want = [f for f in files if ('NO BGA' in f.path.upper()) != PREFER_BGA] or files
        for f in want:
            target = os.path.join(dest_dir, os.path.basename(f.path))
            if not os.path.exists(target):
                gdown.download(id=f.id, output=target + '.part', quiet=False) and os.replace(target + '.part', target)
        return [os.path.join(dest_dir, os.path.basename(f.path)) for f in want]
    target = os.path.join(dest_dir, name + '.rar')
    if not os.path.exists(target):
        ok = gdown.download(id=link_id(url), output=target + '.part', quiet=False)
        if not ok:
            raise RuntimeError('gdown failed (quota or permission?)')
        os.replace(target + '.part', target)
    return [target]


def mega(url, dest_dir, name):
    asyncio.coroutine = types.coroutine          # mega.py needs this on Python 3.11+
    from mega import Mega
    os.makedirs(dest_dir, exist_ok=True)
    target = os.path.join(dest_dir, name + '.rar')
    if not os.path.exists(target):
        path = Mega().login().download_url(url, dest_path=dest_dir, dest_filename=name + '.rar.part')
        os.replace(str(path), target)
    return [target]


# ---------------------------------------------------------------- organize
def merge(src, dst):
    """Move src into dst, adding only files that are missing. Existing files are never overwritten."""
    os.makedirs(dst, exist_ok=True)
    for e in os.listdir(src):
        s, d = os.path.join(src, e), os.path.join(dst, e)
        if os.path.isdir(s) and e.lower() == 'backups':
            continue                              # StepMania editor autosaves
        if os.path.isdir(s):
            merge(s, d)
        elif os.path.exists(d):
            continue                              # a file is already there: keep the player's copy, never overwrite
        else:
            shutil.move(s, d)


class UnrarMissing(Exception):
    pass


def require_unrar():
    if not os.path.exists(UNRAR) and not shutil.which(UNRAR):
        raise UnrarMissing('WinRAR (UnRAR.exe) not found - install WinRAR, then press Enter to retry')


def is_zip(path):
    """Judge by the file's content, not its name: some Drive packs are ZIP files saved as '.rar'."""
    try:
        return zipfile.is_zipfile(path)
    except OSError:
        return False


def unrar(archive, out):
    require_unrar()
    quiet = subprocess.DEVNULL if UNRAR_QUIET else None
    return subprocess.run([UNRAR, 'x', '-y', '-idq', archive, out + os.sep],
                          stdout=quiet, stderr=quiet).returncode in (0, 1)       # 1 = warning only


# ---------------------------------------------------------------- consolidation
# Every song folder lives in ONE folder (OUT/ALL_DIR). A small record file inside it notes which pack each song
# came from; older copies of repeated songs are moved to OUTDATED (<program folder>/organized/outdated_songs).
ALL_DIR = 'Pump It Up ID - StepMania'      # name of the songs folder (a colon is not allowed in Windows folder names)
MANIFEST = '.piu_consolidation.json'
vtuple = lambda v: tuple(int(x) for x in re.findall(r'\d+', v))
VERSION_DIR = re.compile(r'^v\.?\s*\d+\.\d+\.\d+', re.I)


def _manifest_path():
    return os.path.join(songs_dir(), MANIFEST)


def load_manifest():
    old = os.path.join(OUT, MANIFEST)                      # earlier versions kept the record file next to the songs folder
    if os.path.exists(old) and not os.path.exists(_manifest_path()) and os.path.isdir(songs_dir()):
        try:
            os.replace(old, _manifest_path())
        except OSError:
            pass
    try:
        m = json.load(open(_manifest_path(), encoding='utf-8'))
        return m if isinstance(m.get('songs'), dict) else None
    except Exception:
        return None


def save_manifest(m):
    os.makedirs(songs_dir(), exist_ok=True)
    tmp = _manifest_path() + '.tmp'
    json.dump(m, open(tmp, 'w', encoding='utf-8'), indent=1)
    os.replace(tmp, _manifest_path())


def songs_dir():
    return os.path.join(OUT, ALL_DIR)


def set_songs_dir(path):
    """Point the tool at the player's songs folder, whatever it is called."""
    global OUT, ALL_DIR
    path = os.path.normpath(path)
    OUT, ALL_DIR = os.path.dirname(path), os.path.basename(path)


def _unique(folder_names, all_dir, name, version):
    """Folder name to use inside the single folder: the song's own name, or 'name (VERSION)' if that is taken."""
    cand, n = name, 1
    while cand in folder_names or os.path.exists(os.path.join(all_dir, cand)):
        cand = f'{name} ({version})' + (f' {n}' if n > 1 else '')
        n += 1
    return cand


SUPERSEDED_DIR = 'outdated_songs'      # older copies of a song that a newer pack replaced (kept, never deleted)
OUTDATED = os.path.join(ORGANIZED, SUPERSEDED_DIR)   # fixed place, whatever songs folder is chosen


def _supersede(m, path, version, name, own=False):
    """Move a song folder into outdated_songs/VERSION/ and remember it in the manifest.
    own=True means the folder is the player's (never merged or deleted: it gets a numbered name if the place is taken);
    own=False means a freshly extracted temp copy (merged into what is already there, then dropped)."""
    base = os.path.join(OUTDATED, version)
    folder, dst = name, os.path.join(base, name)
    if os.path.isdir(dst) and not own:
        merge(path, dst)                                      # temp copy: only add missing files
        shutil.rmtree(path, ignore_errors=True)
    else:
        n = 2
        while os.path.exists(dst):
            folder = f'{name} ({n})'
            dst = os.path.join(base, folder)
            n += 1
        os.makedirs(base, exist_ok=True)
        try:
            shutil.move(path, dst)                            # may cross drives (copy, then delete)
        except Exception:
            if os.path.isdir(path):
                shutil.rmtree(dst, ignore_errors=True)        # source still here: drop the half-copy so a retry starts clean
            raise
    m.setdefault('superseded', {})[f'{version}/{folder}'] = dict(version=version, name=name, folder=folder)


def _forget_missing(m, all_dir):
    """Drop manifest entries whose folder a player deleted or renamed by hand."""
    for folder in [f for f in m['songs'] if not os.path.isdir(os.path.join(all_dir, f))]:
        del m['songs'][folder]
    sup = m.get('superseded', {})
    for key in [k for k in sup if not os.path.isdir(os.path.join(OUTDATED, sup[k]['version'], sup[k].get('folder', sup[k]['name'])))]:
        del sup[key]


def norm(title):
    """Song name for comparing: lower case, no punctuation or spaces ("Movin'" == "Movin", "[full song]" == "-FULL SONG-")."""
    return re.sub(r'[\W_]+', '', title.lower()) or title.lower()


def _pack_lists(exclude=None):
    """Base version -> lowercase song names (parts merged), from the exact folder lists and the blog posts."""
    lists = dict(BLOG_SONGS)
    lists.update(load_index())                              # exact folder lists beat the blog titles
    packs = {}
    for key, names in lists.items():
        if key.split('_')[0] != exclude:
            packs.setdefault(key.split('_')[0], set()).update(norm(n) for n in names)
    return packs


def _guess_pack(name, packs, have):
    """Which pack a song folder most likely came from. Candidates are the packs that contain a song of that name.
    The evidence is the player's OTHER songs: a candidate that has songs of its own (in no other pack) on disk
    wins, newest first; with no evidence at all, the newest candidate. None if no pack is known to have the song."""
    low = norm(name)
    cands = [v for v, names in packs.items() if low in names]
    if not cands:
        return None
    def own_songs_on_disk(v):
        elsewhere = set().union(*(n for k, n in packs.items() if k != v)) if len(packs) > 1 else set()
        return sum(1 for n in packs[v] if n != low and n not in elsewhere and n in have)
    cands.sort(key=vtuple, reverse=True)
    for v in cands:
        if own_songs_on_disk(v):
            return v
    return cands[0]


def scan_existing():
    """One-time scan of a song folder the player already had: record which pack each song most likely came from,
    so it is treated like songs this tool downloaded. Returns (matched, total, new): matched = songs that now have a
    pack (already recorded or newly matched), new = songs matched by this scan."""
    m = load_manifest() or dict(all_dir=ALL_DIR, songs={})
    all_dir = songs_dir()
    if not os.path.isdir(all_dir):
        return 0, 0, 0
    packs, have, matched, total, new = _pack_lists(), _songs_on_disk(), 0, 0, 0
    for folder in sorted(os.listdir(all_dir)):
        if not os.path.isdir(os.path.join(all_dir, folder)) or folder.startswith('.'):
            continue
        total += 1
        if folder in m['songs']:
            matched += 1                                     # recorded by an earlier scan or download
            continue
        v = _guess_pack(folder, packs, have)
        if v:
            m['songs'][folder] = dict(version=v, name=folder)
            matched += 1
            new += 1
    save_manifest(m)
    return matched, total, new


def place_song(src, version, name, have=None):
    """Move a freshly extracted song folder into the songs folder. The newest version of a song takes the plain name;
    older copies go to 'outdated_songs'. have = the song names on disk before this pack was placed."""
    m = load_manifest()
    if m is None:                                            # first run here: start an empty record for the songs folder
        m = dict(all_dir=ALL_DIR, songs={})
        save_manifest(m)
    all_dir = songs_dir()
    _forget_missing(m, all_dir)
    for folder, info in m['songs'].items():                  # same song, same version: re-download -> merge
        if info['version'] == version and info['name'] == name:
            merge(src, os.path.join(all_dir, folder))
            save_manifest(m)
            return
    holders = [(f, i) for f, i in m['songs'].items() if i['name'] == name]
    if not holders and os.path.isdir(os.path.join(all_dir, name)):
        o = _guess_pack(name, _pack_lists(), have if have is not None else _songs_on_disk())   # which pack was their copy from?
        if o and vtuple(o) > vtuple(version.split('_')[0]):
            _supersede(m, src, version, name)                # theirs is newer than the incoming pack: keep theirs
        elif o and vtuple(o) < vtuple(version.split('_')[0]):
            _supersede(m, os.path.join(all_dir, name), o, name, own=True)      # incoming is newer: theirs steps aside
            merge(src, os.path.join(all_dir, name))
            m['songs'][name] = dict(version=version, name=name)
        else:
            merge(src, os.path.join(all_dir, name))          # same pack (or unknown): keep theirs, add missing files
        save_manifest(m)
        return
    if holders and max(vtuple(i['version']) for _, i in holders) > vtuple(version):
        _supersede(m, src, version, name)                    # a newer copy is already in place: this one is the older
        save_manifest(m)
        return
    for folder, info in holders:                             # this one is newer: the existing copies step aside
        _supersede(m, os.path.join(all_dir, folder), info['version'], info['name'], own=True)
        del m['songs'][folder]
    folder = _unique(m['songs'], all_dir, name, version)     # plain name, unless a folder of the player's uses it
    merge(src, os.path.join(all_dir, folder))
    m['songs'][folder] = dict(version=version, name=name)
    save_manifest(m)


# ---------------------------------------------------------------- adopting a player's existing song folder
def _has_chart(folder):
    try:
        return any(f.lower().endswith(SIM) for f in os.listdir(folder))
    except OSError:
        return False


def inspect_song_folder(path):
    """Is this a folder of song folders that is safe to adopt? Returns (ok, message, song_count)."""
    if not os.path.isdir(path):
        return False, 'That is not an existing folder.', 0
    parent = os.path.dirname(path)
    if parent == path:
        return False, 'That is a drive root - pick the folder that holds your songs.', 0
    if os.path.dirname(parent) == parent:
        return False, 'The songs folder is directly on a drive. Put it inside another folder first (for example D:\\Games\\PIU).', 0
    try:
        entries = [k for k in os.listdir(path) if k != SUPERSEDED_DIR and not k.startswith('.')]
    except OSError as ex:
        return False, f'Cannot read that folder: {ex}', 0
    kids = [k for k in entries if os.path.isdir(os.path.join(path, k)) and not k.startswith('.')]
    if any(VERSION_DIR.match(k) for k in kids):
        return False, 'It has version folders (V.x.x.x) inside. Move all the song folders into this one folder first.', 0
    songs = [k for k in kids if _has_chart(os.path.join(path, k))]
    if not entries:
        return True, '', 0                                   # an empty folder is fine: songs get added to it
    if not songs or len(songs) * 2 < len(kids):
        return False, 'That does not look like a folder of songs (most folders in it have no .sm / .ssc file).', len(songs)
    return True, '', len(songs)


# ---------------------------------------------------------------- finding packs a player already has
# songs_index.json lists the song folder names of each pack (recorded whenever a pack is organized here). A song that
# is in several packs counts for the NEWEST pack that has it. A pack is "found" if at least one of its songs is on disk.
INDEX_FILE = os.path.join(HERE, 'songs_index.json')


def load_index():
    try:
        return {k: list(v) for k, v in json.load(open(INDEX_FILE, encoding='utf-8')).items()}
    except Exception:
        return {}


def record_index(key, names):
    idx = load_index()
    idx[key] = sorted(set(idx.get(key, [])) | set(names))
    tmp = INDEX_FILE + '.tmp'
    json.dump(idx, open(tmp, 'w', encoding='utf-8'), indent=1)
    os.replace(tmp, INDEX_FILE)


INDEX_URL = 'https://raw.githubusercontent.com/joshua-fonseca/piu-id-stepmania-downloader/main/songs_index.json'


def update_index():
    """Merge the newest published songs_index.json into the local one. Any problem (offline, bad data): keep the local file."""
    try:
        req = urllib.request.Request(INDEX_URL, headers={'User-Agent': 'Mozilla/5.0', 'Cache-Control': 'no-cache'})
        remote = json.load(urllib.request.urlopen(req, timeout=10))
        if not isinstance(remote, dict) or not all(isinstance(k, str) and isinstance(v, list) and all(isinstance(x, str) for x in v)
                                                   for k, v in remote.items()):
            return False
        local = load_index()
        merged = {k: sorted(set(local.get(k, [])) | set(remote.get(k, []))) for k in set(local) | set(remote)}
        if merged == local:
            return False
        tmp = INDEX_FILE + '.tmp'
        json.dump(merged, open(tmp, 'w', encoding='utf-8'), indent=1)
        os.replace(tmp, INDEX_FILE)
        return True
    except Exception:
        return False


def _songs_on_disk():
    have = set()
    label = re.compile(r'\s*\(V\.[\d.]+\)(\s\d+)?$|\s*\(restored( \d+)?\)$')
    def add(folder):
        if os.path.isdir(folder):
            have.update(norm(label.sub('', x)) for x in os.listdir(folder) if os.path.isdir(os.path.join(folder, x)))
    try:
        add(songs_dir())
        sup = OUTDATED
        if os.path.isdir(sup):
            for v in os.listdir(sup):
                add(os.path.join(sup, v))
    except OSError:
        pass
    return have


def find_packs(blog=None):
    """Pack keys that look present on disk. Part-level entries only match their own part; version-level entries
    (seeded from folders) are only used for single-part packs."""
    idx = load_index()
    known = {norm(x) for names in idx.values() for x in names}      # songs of packs we have real folder lists for
    for key, titles in (blog or {}).items():          # packs never organized here: use the blog post's song list
        titles = [t for t in titles if norm(t) not in known]       # a song that is also in a known pack proves nothing
        if key not in idx and not any(k.startswith(key + '_') or k == key for k in idx) and titles:
            idx[key] = titles
    have = _songs_on_disk()
    newest = {}
    for key, names in idx.items():
        for n in names:
            n = norm(n)
            if n not in newest or vtuple(key) > vtuple(newest[n]):
                newest[n] = key
    # a pack also counts when every one of its songs is on disk (e.g. all its songs were re-released in a newer pack)
    return {key for key, names in idx.items()
            if any(newest.get(norm(n)) == key and norm(n) in have for n in names) or (names and all(norm(n) in have for n in names))}


def unpack_nested(root):
    left = []
    for _ in range(10):
        found = [os.path.join(d, x) for d, _, fs in os.walk(root) for x in fs
                 if x.lower().endswith(('.rar', '.zip', '.7z'))]
        if not found:
            break
        for a in found:
            out = os.path.splitext(a)[0]
            os.makedirs(out, exist_ok=True)
            ok = False
            try:
                if is_zip(a):
                    zipfile.ZipFile(a).extractall(out); ok = True
                elif a.lower().endswith(('.rar', '.zip')):
                    ok = unrar(a, out)
            except Exception as ex:
                print('   !! nested', os.path.basename(a), ex)
            if ok:
                os.remove(a)
            else:
                left.append(os.path.basename(a)); os.rename(a, a + '.unextracted')
    for a in left:
        print('   !! could not extract nested archive:', a)
    return not left


def clean_stale_temp():
    """Remove extraction folders (piu_xxxxxxxx) left behind by a crash."""
    try:
        for base in {ORGANIZED, OUT}:                        # OUT: older versions put temp folders beside the songs folder
            for d in os.listdir(base):
                p = os.path.join(base, d)
                if re.fullmatch(r'piu_[a-z0-9_]{8}', d) and os.path.isdir(p):
                    shutil.rmtree(p, ignore_errors=True)
    except OSError:
        pass


def organize(archive, version, key=None):
    os.makedirs(ORGANIZED, exist_ok=True)
    tmp = tempfile.mkdtemp(prefix='piu_', dir=ORGANIZED)    # never inside the songs folder's parent (StepMania could see it)
    try:
        if is_zip(archive):
            try:
                zipfile.ZipFile(archive).extractall(tmp); ok = True
            except Exception as ex:
                print('   !! zip error:', ex); ok = False
        else:
            ok = unrar(archive, tmp)
        if not ok:
            print('   !! archive incomplete or corrupt - deleting it so the next run re-downloads')
            try: os.remove(archive)
            except OSError: pass
        ok = unpack_nested(tmp) and ok
        have = _songs_on_disk()                              # what the player had before this pack is placed
        songs = []
        for root, dirs, files in os.walk(tmp):
            if any(x.lower().endswith(SIM) for x in files):
                songs.append(root)
                dirs[:] = []
        names = [os.path.basename(x) if x != tmp else os.path.splitext(os.path.basename(archive))[0] for x in songs]
        for s, name in zip(songs, names):
            place_song(s, version, name, have)
        try:
            record_index(key or version, names)
        except OSError:
            pass
        print(f'   {len(songs)} songs -> {version}')
        return ok and bool(songs)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ---------------------------------------------------------------- main
def main():
    sys.stdout.reconfigure(line_buffering=True)
    state = json.load(open(STATE)) if os.path.exists(STATE) else {}
    if '--redo' in sys.argv:
        for k in sys.argv[sys.argv.index('--redo') + 1:]:
            state.pop(k, None)
    print('Reading blog...')
    packs = fetch_posts()
    new = [k for k in sorted(packs, key=lambda k: ('mega.nz' in packs[k], vtuple(k))) if k not in state]  # Drive first, MEGA last
    print(f'{len(packs)} packs on the blog, {len(packs) - len(new)} already done, {len(new)} to do.')
    for k in new:
        print(f'\n{k}: {packs[k]}')
        if DRY:
            continue
        version = k.split('_')[0]
        try:
            files = (mega if 'mega.nz' in packs[k] else gdrive)(packs[k], RARS, k)
            ok = all(organize(f, version, k) for f in files)
        except Exception as ex:
            print('   !! failed:', ex)
            ok = False
        if ok:
            state[k] = packs[k]
            json.dump(state, open(STATE, 'w'), indent=1)
        else:
            print(f'   {k} NOT marked done - it will be retried next run')
    print('\nFinished.')


if __name__ == '__main__':
    main()
