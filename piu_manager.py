"""PIUDSM Download Manager - interactive.

  python piu_manager.py            check the blog, start nothing until you press Enter
  python piu_manager.py --auto     check the blog and auto-start everything not downloaded

Keys:     Up/Down  select
          Enter        grey (downloading) -> pause    grey (paused) -> resume
                       red -> start       queued -> start now
          Shift+Enter  stop completely               then Enter on it restarts from scratch
          Q            quit (stops running downloads)
Each download runs as its own process (piu_dl_worker.py), so pause = freeze it, stop = kill it.
"""
import contextlib, ctypes, io, json, msvcrt, os, re, shutil, subprocess, sys, threading, time
import piu_sync as S

HERE = S.HERE
WORKER = os.path.join(HERE, 'piu_dl_worker.py')
HEART = os.path.join(HERE, 'status.json')
FRAME = os.path.join(HERE, 'frame.txt')        # plain-text copy of the screen, only if PIU_DEBUG is set
OUT = sys.stdout
LOCK = threading.RLock()
EXTRACT = threading.Lock()
P = {}                                          # key -> pack dict
NEW = set()                                     # packs that appeared on the blog since the last launch
SEEN = os.path.join(HERE, 'seen.json')
SIZES_FILE = os.path.join(HERE, 'sizes.json')   # pack key -> size in bytes, shown on downloaded rows
SIZES = {}
CHECK = ['']                                    # 'Checked blog: ...' line
SETTINGS = os.path.join(HERE, 'settings.json')  # remembers the RARs / Organized folders you pick
KEEP = {}                                       # saved paths that were not found at launch; kept in settings.json until the user picks a new one
EDIT = [None]                                   # {'target': 'rars'|'out', 'text': str} while a path is being edited
NOTE = ['', 0.0, '']                            # temporary message shown under the title: text, show-until, colour
PENDING = []
PAGE = [10]                                     # setting: how many packs the list shows at a time (5 / 10 / 20, default 10)
DELETE_RAR = [True]                             # setting: delete the downloaded archive once its songs are unpacked (default ON)
HIDE = [False]                                  # setting: hide packs whose download link was removed (default OFF)
SCAN = [False]                                  # True after a player's own folder was adopted: scan it once after the blog check
MANUAL = '--auto' not in sys.argv              # default: start nothing until you press Enter
k32, nt = ctypes.windll.kernel32, ctypes.windll.ntdll
QUIET = subprocess.DEVNULL
FIRST = 6                                       # selection index of the first pack row (0-5 are the settings rows)


S.UNRAR_QUIET = True                             # keep UnRAR from writing over the screen
S.PREFER_BGA = False                              # download mode is fixed to NO BGA for now


# ------------------------------------------------------------------ process control
def _signal(proc, fn):
    h = k32.OpenProcess(0x800, False, proc.pid)          # PROCESS_SUSPEND_RESUME
    if h:
        fn(h)
        k32.CloseHandle(h)


def suspend(proc): _signal(proc, nt.NtSuspendProcess)
def resume(proc): _signal(proc, nt.NtResumeProcess)


def friendly(msg):
    if 'EBLOCKED' in msg:
        return 'MEGA says this link was taken down (EBLOCKED)'
    if 'EOVERQUOTA' in msg or 'quota' in msg.lower() or 'local variable' in msg:
        return 'MEGA/Drive quota or temporary error - try again later'
    return msg[:90]


# ------------------------------------------------------------------ MEGA link check
def check_mega(keys):
    """Ask MEGA about each link without downloading: sets p['avail'] to ok / bad / unknown."""
    import asyncio, types
    asyncio.coroutine = types.coroutine
    try:
        from mega import Mega
        m = Mega().login()
    except Exception:
        for k in keys:
            P[k]['avail'] = 'unknown'
        return
    for k in keys:
        p = P[k]
        try:
            info = m.get_public_url_info(p['url'])
            p.update(avail='ok', size=info['size'])
        except Exception as ex:
            t = str(ex)
            if 'EBLOCKED' in t or 'ENOENT' in t:
                p.update(avail='bad', msg='MEGA link removed')
            else:
                p['avail'] = 'unknown'


DRIVE_SIZE = re.compile(r'\[null,null,"(\d{5,})"\]')      # the file size as it appears in a Drive file page


def drive_file_size(fid):
    import urllib.request
    r = urllib.request.urlopen(urllib.request.Request(f'https://drive.google.com/file/d/{fid}/view',
                                                       headers={'User-Agent': 'Mozilla/5.0'}), timeout=20)
    m = DRIVE_SIZE.search(r.read(300000).decode('utf8', 'ignore'))
    return int(m.group(1)) if m else 0


def drive_folder_size(url):
    """Size of the file(s) the worker would download from a folder (always the NO BGA build for now)."""
    import gdown
    files = gdown.download_folder(url, quiet=True, skip_download=True, use_cookies=False) or []
    want = [f for f in files if ('NO BGA' in f.path.upper()) != S.PREFER_BGA] or files
    return sum(drive_file_size(f.id) for f in want)


def check_drive(keys):
    """Open each Drive link's page (no download): 404 / 'request access' means it is gone or private."""
    import urllib.request, urllib.error
    for k in keys:
        p = P[k]
        try:
            m = re.search(r'/(file/d|folders)/([\w-]+)', p['url'])
            kind, fid = m.groups()
            u = f'https://drive.google.com/file/d/{fid}/view' if kind == 'file/d' else f'https://drive.google.com/drive/folders/{fid}'
            r = urllib.request.urlopen(urllib.request.Request(u, headers={'User-Agent': 'Mozilla/5.0'}), timeout=20)
            body = r.read(300000).decode('utf8', 'ignore')
            if 'Request access' in body or 'You need access' in body:
                p.update(avail='bad', msg='Drive link private')
            else:
                p['avail'] = 'ok'
                sz = DRIVE_SIZE.search(body) if kind == 'file/d' else None
                if sz:
                    p['size'] = int(sz.group(1))
                elif kind == 'folders':
                    try:
                        p['size'] = drive_folder_size(p['url'])
                    except Exception:
                        pass                                   # size is optional
        except urllib.error.HTTPError as ex:
            if ex.code in (404, 410):
                p.update(avail='bad', msg='Drive link removed')
            else:
                p['avail'] = 'unknown'
        except Exception:
            p['avail'] = 'unknown'


def load_sizes():
    try:
        SIZES.update({k: int(v) for k, v in json.load(open(SIZES_FILE)).items()})
    except Exception:
        pass


def save_sizes():
    try:
        json.dump(SIZES, open(SIZES_FILE, 'w'), indent=1)
    except OSError:
        pass


def by_source(keys):
    return [k for k in keys if P[k]['src'] == 'mega'], [k for k in keys if P[k]['src'] == 'drive']


def fill_sizes(keys):
    """Sizes for packs that are already downloaded: the saved record, else the archive still in the RARs
    folder, else ask the link (the link answer only supplies a size; it never changes the pack's status)."""
    need = []
    try:
        files = [(f.name, f.stat().st_size) for f in os.scandir(S.RARS) if f.is_file() and '.part' not in f.name]
    except OSError:
        files = []
    for k in keys:
        size = SIZES.get(k) or sum(n for name, n in files if name.startswith(k))
        if size:
            P[k]['size'] = SIZES[k] = size
        else:
            need.append(k)
    save_sizes()
    if not need:
        return

    def run():
        saved = {k: (P[k]['avail'], P[k]['msg']) for k in need}
        mk, dk = by_source(need)
        if mk:
            check_mega(mk)
        if dk:
            check_drive(dk)
        for k in need:
            P[k]['avail'], P[k]['msg'] = saved[k]
            if P[k]['size']:
                SIZES[k] = P[k]['size']
        save_sizes()
    threading.Thread(target=run, daemon=True).start()


def check_links(keys):
    mk, dk = by_source(keys)
    for fn, ks in ((check_mega, mk), (check_drive, dk)):
        if ks:
            threading.Thread(target=fn, args=(ks,), daemon=True).start()


# ------------------------------------------------------------------ jobs
def set_progress(p, n, total):
    now = time.time()
    h = p['hist']
    h.append((now, n))
    while len(h) > 1 and now - h[0][0] > 4:
        h.pop(0)
    p.update(n=n, total=total or p['total'], last=now,
             speed=(h[-1][1] - h[0][1]) / (h[-1][0] - h[0][0]) if len(h) > 1 and h[-1][0] > h[0][0] else 0)


def mega_temp():
    import glob, tempfile
    return set(glob.glob(os.path.join(tempfile.gettempdir(), 'megapy_*')))


def drop_mega_temp(p):
    """Remove the partial MEGA download file that a stopped / failed / quit download left in the temp folder."""
    for f in mega_temp() - p.get('mega_before', set()):
        try: os.remove(f)
        except OSError: pass


def start_job(key):
    with LOCK:
        p = P[key]
        if p['status'] in ('downloading', 'paused', 'extracting') or p['avail'] in ('bad', None):   # None = link still being checked
            return
        try:
            S.require_unrar()
        except S.UnrarMissing as ex:
            p.update(status='failed', msg=str(ex))
            return
        for f in os.scandir(S.RARS):                 # stale partial files from an earlier stop
            if f.name.startswith(key) and '.part' in f.name:
                try: os.remove(f.path)
                except OSError: pass
        p.update(status='downloading', n=0, total=0, speed=0, hist=[], msg='', stop_req=False, last=time.time())
        if p['src'] == 'mega':
            p['mega_before'] = mega_temp()
    threading.Thread(target=run_job, args=(key,), daemon=True).start()


def run_job(key):
    p = P[key]
    have = S.find_archive(S.RARS, key)
    if have:                                                 # the archive is already in the RARs folder: just unpack it
        finish_job(key, [have])
        return
    proc = subprocess.Popen([sys.executable, '-I', '-u', WORKER, p['src'], p['url'], key, S.RARS,
                             '1' if S.PREFER_BGA else '0'],
                            stdout=subprocess.PIPE, stderr=QUIET, text=True, bufsize=1,
                            creationflags=0x08000000)       # no console window
    p['proc'] = proc
    files, err = None, ''
    for line in proc.stdout:
        line = line.strip()
        with LOCK:
            if line.startswith('P '):
                _, n, total = line.split()
                set_progress(p, int(n), int(total))
            elif line.startswith('DONE '):
                files = json.loads(line[5:])
            elif line.startswith('ERR '):
                err = line[4:]
    proc.wait()
    with LOCK:
        p['proc'] = None
        if (p['stop_req'] or files is None) and p['src'] == 'mega':
            drop_mega_temp(p)
        if p['stop_req']:
            p.update(status='stopped', msg='stopped at %d%%' % (p['n'] * 100 // p['total']) if p['total'] else 'stopped')
            return
        if files is None:
            p.update(status='failed', msg=friendly(err or 'download process ended unexpectedly'))
            return
    finish_job(key, files)


def finish_job(key, files):
    p = P[key]
    with LOCK:
        p['status'] = 'extracting'
        dl_size = sum(os.path.getsize(f) for f in files if os.path.exists(f))
    with EXTRACT:
        buf = io.StringIO()
        try:
            with contextlib.redirect_stdout(buf):
                ok = all(S.organize(f, key.split('_')[0], key) for f in files)
        except Exception as ex:
            ok, buf = False, io.StringIO('!! ' + str(ex))
    with LOCK:
        if ok:
            state = json.load(open(S.STATE)) if os.path.exists(S.STATE) else {}
            state[key] = p['url']
            json.dump(state, open(S.STATE, 'w'), indent=1)
            p.update(status='done', msg='', size=dl_size)
            if DELETE_RAR[0]:                                # unpacked fine: the archive is no longer needed
                for f in files:
                    try: os.remove(f)
                    except OSError: pass
            if dl_size:
                SIZES[key] = dl_size
                save_sizes()
        else:
            bad = [l.strip() for l in buf.getvalue().splitlines() if '!!' in l]
            p.update(status='failed', msg=(bad[0].replace('!!', '').strip() if bad else 'extract failed') + ' - Enter to retry')


# ------------------------------------------------------------------ user actions
def press_enter(key):
    with LOCK:
        p = P[key]
        s = p['status']
        if s == 'downloading' and p['proc']:
            suspend(p['proc']); p.update(status='paused', speed=0)
        elif s == 'paused' and p['proc']:
            resume(p['proc']); p.update(status='downloading', last=time.time(), hist=[])
        elif p['avail'] == 'bad':
            p['avail'] = None
            check_links([key])                                   # re-check the link
        elif s in ('queued', 'stopped', 'failed', 'notdl'):
            start_job(key)


def press_stop(key):
    with LOCK:
        p = P[key]
        if p['status'] in ('downloading', 'paused') and p['proc']:
            p['stop_req'] = True
            p['proc'].kill()
        elif p['status'] == 'queued':
            p.update(status='stopped', msg='stopped')


def schedule():
    """One active download per source at a time; paused ones don't hold a slot."""
    with LOCK:
        for src in ('drive', 'mega'):
            if any(p['src'] == src and p['status'] == 'downloading' for p in P.values()):
                continue
            nxt = [k for k in P if P[k]['src'] == src and P[k]['status'] == 'queued' and P[k]['avail'] in ('ok', 'unknown')]
            if nxt:
                start_job(sorted(nxt, key=vkey)[0])


# ------------------------------------------------------------------ folder settings
def valid_dir(text):
    """The folder path if it is an existing folder, else None. Never creates anything."""
    t = os.path.expandvars(os.path.expanduser(text.strip().strip('"').strip("'")))
    if not t or not os.path.isabs(t):
        return None
    t = os.path.normpath(t)
    return t if os.path.isdir(t) else None


def load_settings():
    try:
        cfg = json.load(open(SETTINGS))
    except Exception:
        return
    if cfg.get('rars'):
        if os.path.isdir(cfg['rars']):
            S.RARS = cfg['rars']
        else:
            KEEP['rars'] = cfg['rars']                       # not found now (drive unplugged?): use the default but remember it
    songs = cfg.get('songs') or (os.path.join(cfg['organized'], S.ALL_DIR) if cfg.get('organized') else '')   # older settings kept the parent
    if songs:
        if os.path.isdir(songs) or os.path.isdir(os.path.dirname(songs)):
            S.set_songs_dir(songs)
        else:
            KEEP['songs'] = songs
    SCAN[0] = bool(cfg.get('scan_pending'))
    HIDE[0] = bool(cfg.get('hide_removed'))
    DELETE_RAR[0] = cfg.get('delete_archives', True) is not False
    PAGE[0] = cfg.get('page_size') if cfg.get('page_size') in (5, 10, 20) else 10


def save_settings():
    cfg = dict(rars=KEEP.get('rars', S.RARS), songs=KEEP.get('songs', S.songs_dir()), hide_removed=HIDE[0], page_size=PAGE[0], delete_archives=DELETE_RAR[0])
    if SCAN[0]:
        cfg['scan_pending'] = True
    tmp = SETTINGS + '.tmp'
    with open(tmp, 'w') as f:                                # write to a temp file first so a crash can't leave it empty
        json.dump(cfg, f, indent=1)
    os.replace(tmp, SETTINGS)


def needs_setup():
    try:
        cfg = json.load(open(SETTINGS))
        return not (cfg.get('songs') or cfg.get('organized'))
    except Exception:
        return True


def first_run_setup(ask=input, say=print):
    """First launch: use the player's existing song folder as it is, or start fresh."""
    say("Ensure your PIUIDSM songs are all in one folder. If you don't have a folder, pressing enter will create an empty one for you.")
    while True:
        try:
            text = ask('Paste the PATH of your PIUIDSM folder (I.e., C:\\StepMania\\Songs\\Pump It Up ID): ').strip().strip('"').strip("'")
        except EOFError:
            text = ''                                        # no console input: start fresh
        if not text:
            break                                            # new player: the manager makes its own folder
        path = valid_dir(text)
        if path is None:
            say('  Not an existing folder - paste the full path, like the example above.')
            continue
        ok, msg, count = S.inspect_song_folder(path)
        if not ok:
            say('  ' + msg)
            continue
        use_songs_folder(path)
        say(f'  Using {path}' + (f'  ({count} songs found)' if count else ''))
        break
    save_settings()


def use_songs_folder(path):
    S.set_songs_dir(path)
    KEEP.pop('songs', None)
    SCAN[0] = True                                           # match that folder's songs to packs


def visible_keys():
    """Pack keys in order; with the filter ON, packs whose link was found removed / private are left out."""
    with LOCK:
        return [k for k in sorted(P, key=vkey) if not (HIDE[0] and P[k]['avail'] == 'bad')]


def reconcile_sel(sel, selkey, keys):
    """Rows can appear/disappear (link checks with the filter on): keep the cursor on the same pack."""
    if sel >= FIRST and selkey in keys:
        sel = keys.index(selkey) + FIRST
    return min(sel, len(keys) + FIRST - 1)


def cycle_page():
    PAGE[0] = {5: 10, 10: 20, 20: 5}.get(PAGE[0], 10)
    save_settings()
    note(f'Showing {PAGE[0]} packs at a time', GREY)


def run_scan():
    """Match the songs already in the songs folder to packs (needs the blog lists, so it runs after the blog check)."""
    try:
        with EXTRACT:
            matched, total, new = S.scan_existing()
        note(f'Scanned your songs: {matched} of {total} matched to a pack' + (f' ({new} new)' if new else ''), GREEN, 15)
        SCAN[0] = False
        save_settings()
    except Exception as ex:
        note(f'Could not scan your songs (will try again next time): {ex}', RED, 15)


def toggle_delete_rar():
    DELETE_RAR[0] = not DELETE_RAR[0]
    save_settings()
    note('Delete archives: ' + ('ON - the archive is deleted once its songs are unpacked' if DELETE_RAR[0] else 'OFF - archives are kept in the RAR output folder'), GREY)


def toggle_hide():
    HIDE[0] = not HIDE[0]
    save_settings()
    note('Hide removed links: ' + ('ON - packs with a removed or private link are hidden' if HIDE[0] else 'OFF - all packs are shown'), GREY)


def note(text, colour, secs=5):
    NOTE[:] = [text, time.time() + secs, colour]


def start_edit(idx):
    EDIT[0] = dict(target='rars' if idx == 0 else 'out', text=S.RARS if idx == 0 else S.songs_dir())


def commit_edit():
    e, EDIT[0] = EDIT[0], None
    old = S.RARS if e['target'] == 'rars' else S.songs_dir()
    path = valid_dir(e['text'])
    if path is None:
        note(f'Not a valid path - keeping {old}', RED)
        return
    if os.path.normcase(path) == os.path.normcase(old):
        return
    if e['target'] == 'out':
        ok, msg, _ = S.inspect_song_folder(path)
        if not ok:
            note(f'{msg} Keeping {old}', RED, 10)
            return
    if e['target'] == 'rars':
        S.RARS = path
        KEEP.pop('rars', None)
        save_settings()
        note('Saved RAR output folder: ' + path, GREEN)
    else:
        use_songs_folder(path)
        save_settings()
        threading.Thread(target=run_scan, daemon=True).start()
        note('Saved PIUIDSM pack folder: ' + path, GREEN)


# ------------------------------------------------------------------ screen
WHITE = '\x1b[97m'
RED, GREEN, GREY, BLUE, RST = '\x1b[31m', '\x1b[32m', '\x1b[38;5;247m', '\x1b[96m', '\x1b[0m'
YELLOW = '\x1b[33m'
LINK_W = 17                                       # width of the blog link column (fits its header)
LINK = '\x1b[4;38;5;33m'                          # underlined hyperlink blue
vkey = S.vtuple


def short_path(path):
    """Long folder paths shown as C:\\...\\last\\three\\folders (display only)."""
    drive, rest = os.path.splitdrive(path)
    parts = [x for x in re.split(r'[\\/]+', rest) if x]
    return drive + '\\...\\' + '\\'.join(parts[-3:]) if len(parts) > 3 else path


def clip(text, n):
    """Cut a coloured line to n visible characters without splitting an escape sequence (colours, links)."""
    out, seen = [], 0
    for tok in re.split(r'(\x1b\[[0-9;]*m|\x1b\]8;;[^\x07\x1b]*\x1b\\)', text):
        if tok.startswith('\x1b'):
            out.append(tok)
        elif seen < n:
            out.append(tok[:n - seen]); seen += len(tok[:n - seen])
    return ''.join(out)


def row(key, p, selected):
    s, name = p['status'], key.replace('_', ' ')
    if s == 'done':
        col, detail = GREEN, 'downloaded' + (f"  [{p['size'] / 1048576:,.0f} MB]" if p['size'] else '')
    elif s in ('downloading', 'paused'):
        col = GREY
        n, total = p['n'], p['total']
        frac = n / total if total else 0
        bar = '#' * int(frac * 20) + '-' * (20 - int(frac * 20))
        pct = f'{frac * 100:3.0f}%' if total else '  ?%'
        size = f'{n / 1048576:,.0f}/{total / 1048576:,.0f} MB' if total else f'{n / 1048576:,.0f} MB'
        if s == 'paused':
            rate = 'PAUSED'
        elif time.time() - p['last'] > 30:
            rate = 'STALLED - Shift+Enter, then Enter to restart'
        else:
            rate = f"{p['speed'] / 1048576:.1f} MB/s"
        detail = f'[{bar}] {pct}  {size:<16} {rate}'
    elif s == 'extracting':
        col, detail = GREY, 'extracting...'
    elif s == 'queued' and p['avail'] != 'bad':
        col, detail = WHITE, 'queued'
    elif p['avail'] == 'bad':
        col, detail = RED, p['msg']
    elif s == 'stopped':
        col, detail = GREY, 'not downloaded  (' + (p['msg'] or 'stopped') + ')'
    elif s == 'failed':
        col, detail = RED, 'FAILED: ' + p['msg']
    elif s == 'notdl' and p.get('archive'):
        col, detail = YELLOW, f"[downloaded {p['archive'] / 1048576:,.0f} MB, needs extracting]"
    else:
        col, detail = GREY, 'not downloaded'
    if s in ('notdl', 'stopped', 'failed', 'queued') and not (s == 'notdl' and p.get('archive')):
        if p['avail'] == 'ok' and p['size']:
            detail += f"  [link ok, {p['size'] / 1048576:,.0f} MB]"
        elif p['avail'] == 'ok' and p['src'] == 'drive':
            detail += '  [link ok]'
        elif p['avail'] is None:
            detail += '  [checking link...]'
    name_p = f'{name:<15}'
    blog = S.BLOGS.get(key, '')
    new = 'NEW  ' if key in NEW else '     '
    head_c = f" {p.get('date', ''):<10}     {p['src']:<6} "
    link_c = (f'\x1b]8;;{blog}\x1b\\' + LINK + 'blog link' + RST + '\x1b]8;;\x1b\\' + ' ' * (LINK_W - 9)) if blog else ' ' * LINK_W   # clickable in Windows Terminal etc.
    mid = head_c + link_c + ' ' + new
    mid_plain = head_c + (('blog link' if blog else '').ljust(LINK_W)) + ' ' + new
    # version / date / source / NEW use the normal text colour; only the status text carries the status colour
    arrow = (BLUE + '>' + RST) if selected else ' '        # cyan arrow + cyan version number on the selected row
    nm = (BLUE + name_p + RST) if selected else name_p
    plain = ('>' if selected else ' ') + ' ' + name_p + mid_plain + detail
    if s in ('done', 'failed') or p['avail'] == 'bad':     # downloaded (green) and error (red) rows are coloured end to end
        arrow = (BLUE + '>' + col) if selected else ' '
        nm = (BLUE + name_p + col) if selected else name_p
        return col + arrow + ' ' + nm + mid + col + detail + RST, plain
    return RST + arrow + ' ' + nm + mid + col + detail + RST, plain


def frame(sel, offset_holder):
    """sel: 0 = RAR output, 1 = PIUIDSM pack folder, 2 = download mode, 3 = hide removed links, 4 = packs shown, 5 = delete archives, 6+ = packs."""
    cols, lines = shutil.get_terminal_size((100, 30))
    with LOCK:
        keys = visible_keys()
        psel = sel - FIRST
        vis = min(PAGE[0], max(3, lines - 21))     # packs shown at a time (setting; fewer if the window is short)
        off = offset_holder[0]
        off = min(max(off, psel - vis + 1), max(psel, 0)) if keys else 0
        off = max(0, min(off, max(0, len(keys) - vis)))
        offset_holder[0] = off
        body = [row(keys[i], P[keys[i]], i == psel) for i in range(off, min(off + vis, len(keys)))]
        more = off + vis < len(keys)
        above = off > 0
    head = 'PIUDSM Download Manager'
    e = EDIT[0]
    paths = []
    for i, (label, tgt, val) in enumerate((('RAR output:', 'rars', S.RARS), ('PIUIDSM Pack Folder:', 'out', S.songs_dir()),
                                           ('Download mode:', None, 'NO BGA'),
                                           ('Hide removed links:', None, 'ON' if HIDE[0] else 'OFF'),
                                           ('Packs shown:', None, str(PAGE[0]) + (f'  (only {vis} fit - make the window taller)' if vis < PAGE[0] else '')),
                                           ('Delete archives:', None, 'ON' if DELETE_RAR[0] else 'OFF'))):
        shown = (e['text'] + '_') if (e and e['target'] == tgt) else (short_path(val) if tgt else val)
        arrow = (BLUE + '>' + RST) if sel == i else ' '
        label = label.ljust(20)
        lab = (BLUE + label + RST) if sel == i else label
        paths.append(f'{arrow} {lab} {shown}')
    if e:
        foot = ['Typing a folder path', 'Enter: save', 'Esc: cancel', '']
    else:
        foot = ['Up/Down: select',
                'Enter: start / pause / resume / edit path',
                'Shift+Enter: stop',
                'Q: quit']
    cols_hdr = '\x1b[1m' + '  ' + f"{'VERSION':<15} {'DATE':<10}     {'SOURCE':<6} {'BLOG (ctrl+click)':<{LINK_W}} {'':<5}STATUS" + RST
    head_hint = GREY + ('...press up to show more' if above else 'start of list') + RST
    tail = GREY + ('...press down to show more' if more else 'end of list') + RST
    w = max(40, min(cols - 1, 110))
    ch = '\u2500' if (getattr(OUT, 'encoding', '') or '').lower().startswith('utf') else '-'
    rule = GREY + ch * w + RST
    strip = lambda t: re.sub(r'\x1b\[[0-9;]*m|\x1b\]8;;[^\x07\x1b]*\x1b\\', '', t)
    topline = (NOTE[2] + NOTE[0] + RST) if time.time() < NOTE[1] else CHECK[0]
    colored = [f'\x1b[1m{head}{RST}', topline, rule, '\x1b[1mEDITABLE SETTINGS' + RST] + paths + [rule, cols_hdr, head_hint] + [clip(c, cols) for c, _ in body] + [tail, rule] + foot
    plain = [strip(x) for x in colored[:12]] + [t for _, t in body] + [strip(tail), strip(rule)] + [strip(f) for f in foot]
    return colored, plain


def draw(sel, offset_holder):
    colored, plain = frame(sel, offset_holder)
    OUT.write('\x1b[H' + '\x1b[K\n'.join(colored) + '\x1b[K\n\x1b[J')
    OUT.flush()
    if os.environ.get('PIU_DEBUG'):
        open(FRAME, 'w', encoding='utf-8').write('\n'.join(plain))


# ------------------------------------------------------------------ keys
scripted = [k for k in os.environ.get('PIU_KEYS', '').split(',') if k]     # for testing only


def next_key():
    if scripted:
        return scripted.pop(0) if time.time() % 1 < 0.2 else None
    if EDIT[0]:                                      # typing a path: text, 'enter', 'esc', 'bs'
        if PENDING:
            return PENDING.pop(0)
        buf = ''
        while msvcrt.kbhit():
            ch = msvcrt.getwch()
            if ch in ('\x00', '\xe0'):
                msvcrt.getwch()
                continue
            tok = 'enter' if ch in ('\r', '\n') else 'esc' if ch in ('\x1b', '\x03') else 'bs' if ch == '\x08' else None
            if tok:
                if buf:
                    PENDING.append(tok)
                    return 'type=' + buf
                return tok
            if ch >= ' ':
                buf += ch
        return 'type=' + buf if buf else None
    if not msvcrt.kbhit():
        return None
    ch = msvcrt.getwch()
    if ch in ('\x00', '\xe0'):
        return {'H': 'up', 'P': 'down', 'G': 'home', 'O': 'end'}.get(msvcrt.getwch())
    if ch in ('\r', '\n'):
        return 'shift_enter' if ctypes.windll.user32.GetAsyncKeyState(0x10) & 0x8000 else 'enter'
    if ch.lower() == 'q' or ch == '\x03':
        return 'q'
    return None


# ------------------------------------------------------------------ main
def another_running():
    try:
        d = json.load(open(HEART))
        return time.time() - d['updated'] < 5 and d['pid'] != os.getpid()
    except Exception:
        return False


def main():
    os.system('')                                   # enable ANSI on Windows
    load_settings()
    os.makedirs(S.RARS, exist_ok=True)
    if another_running():
        print('A download manager is already running in another window - use that one.')
        return
    if needs_setup():
        first_run_setup()
    S.clean_stale_temp()                            # leftovers of a crashed extraction
    OUT.write('\x1b[?1049h\x1b[?25l')
    ran = False
    try:
        OUT.write('\x1b[H\x1b[J\x1b[1mPIUDSM Download Manager\x1b[0m\nChecking the blog...\n')
        OUT.flush()
        S.update_index()                                     # newest song lists from GitHub; offline or failed: keep the local file
        try:
            packs = S.fetch_posts()
        except Exception as ex:
            OUT.write(f'\nCould not read the blog: {ex}\n'); OUT.flush(); time.sleep(4)
            return
        if SCAN[0]:
            run_scan()
        load_sizes()
        try:
            found = S.find_packs(S.BLOG_SONGS)               # downloaded = its songs (per songs_index.json) are on disk
        except Exception:
            found = set()
        for k, url in packs.items():
            P[k] = dict(src='mega' if 'mega.nz' in url else 'drive', url=url,
                        status='done' if k in found else ('notdl' if MANUAL else 'queued'),
                        n=0, total=0, speed=0, hist=[], msg='', proc=None, stop_req=False, last=time.time(),
                        date=S.DATES.get(k, ''), avail='ok' if k in found else None, size=SIZES.get(k, 0) if k in found else 0)
        if not P:
            OUT.write('\nNo packs found on the blog.\n'); OUT.flush(); time.sleep(3)
            return
        seen = json.load(open(SEEN)) if os.path.exists(SEEN) else None
        if seen is not None:
            NEW.update(k for k in P if k not in seen and k not in found)
        json.dump(sorted(set(seen or []) | set(P)), open(SEEN, 'w'))
        CHECK[0] = ('Checked blog: %d NEW pack(s) found' % len(NEW)) if NEW else 'Checked blog: no new packs'
        try:
            S.require_unrar()
        except S.UnrarMissing as ex:
            note(str(ex), RED, 3600)
        for k in P:
            if k not in found:
                arc = S.find_archive(S.RARS, k)             # archive already in the RARs folder but not unpacked yet
                P[k]['archive'] = os.path.getsize(arc) if arc else 0
        check_links([k for k in P if P[k]['avail'] is None])
        fill_sizes([k for k in P if P[k]['status'] == 'done'])
        sel, off, selkey = FIRST, [0], None
        ran = True
        tick = 0
        while True:
            schedule()
            key = next_key()
            keys = visible_keys()
            last = len(keys) + FIRST - 1
            sel = reconcile_sel(sel, selkey, keys)
            if EDIT[0]:                                  # typing a folder path
                e = EDIT[0]
                if key == 'enter': commit_edit()
                elif key == 'esc': EDIT[0] = None
                elif key == 'bs': e['text'] = e['text'][:-1]
                elif key and key.startswith('type='): e['text'] += key[5:]
            elif key == 'q':
                if any(p['status'] == 'extracting' for p in P.values()):
                    note('A pack is extracting - wait until it finishes, then quit', RED, 6)
                else:
                    break
            elif key == 'up': sel = max(0, sel - 1)
            elif key == 'down': sel = min(last, sel + 1)
            elif key == 'home': sel = 0
            elif key == 'end': sel = last
            elif key == 'enter':
                if sel < 2: start_edit(sel)
                elif sel == 2: note('Download mode: only NO BGA is available for now', GREY)
                elif sel == 3: toggle_hide()
                elif sel == 4: cycle_page()
                elif sel == 5: toggle_delete_rar()
                else: press_enter(keys[sel - FIRST])
            elif key == 'shift_enter' and sel >= FIRST: press_stop(keys[sel - FIRST])
            selkey = keys[sel - FIRST] if FIRST <= sel < len(keys) + FIRST else None
            if tick % 5 == 0 or key:
                draw(sel, off)
                json.dump(dict(pid=os.getpid(), updated=time.time()), open(HEART, 'w'))
            tick += 1
            time.sleep(0.1)
    finally:
        with LOCK:
            for p in P.values():
                if p['proc']:
                    p['stop_req'] = True
                    try: p['proc'].kill(); p['proc'].wait(timeout=5)
                    except Exception: pass
                    if p['src'] == 'mega':
                        drop_mega_temp(p)
        OUT.write('\x1b[?25h\x1b[?1049l')
        try: os.remove(HEART)
        except OSError: pass
        if ran:
            print('Stopped. Partial downloads are discarded on restart; finished packs are kept.')


if __name__ == '__main__':
    main()
