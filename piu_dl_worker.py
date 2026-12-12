"""One download, run as its own process so the manager can pause (suspend), stop (kill) or restart it.
usage: piu_dl_worker.py KIND(drive|mega) URL KEY RARS_DIR BGA(0|1)
prints:  P <bytes> <total>   progress
         DONE <json list of files>
         ERR <message>
"""
import asyncio, glob, json, os, re, sys, tempfile, threading, time, types

kind, url, key, rars, bga = sys.argv[1:6]
bga = bga == '1'
last = [0.0]


def out(*a):
    print(*a, flush=True)


def move_into_place(src, dst):
    """os.replace, retrying while Windows still has the file open (antivirus scanning a fresh download: WinError 32)."""
    for attempt in range(60):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if attempt == 59:
                raise
            time.sleep(2)


def prog(n, total):
    now = time.time()
    if now - last[0] > 0.4:
        last[0] = now
        out('P', int(n), int(total or 0))


def drive():
    import gdown
    m = re.search(r'/(?:file/d|folders)/([\w-]+)', url)
    fid = m.group(1)
    if '/folders/' in url:
        files = gdown.download_folder(url, quiet=True, skip_download=True, use_cookies=False) or []
        want = [f for f in files if ('NO BGA' in f.path.upper()) != bga] or files
        done = []
        for f in want:
            target = os.path.join(rars, os.path.basename(f.path))
            if not os.path.exists(target):
                if not gdown.download(id=f.id, output=target + '.part', quiet=True, progress=prog):
                    raise RuntimeError('Drive refused the download (quota?)')
                move_into_place(target + '.part', target)
            done.append(target)
        return done
    target = os.path.join(rars, key + '.rar')
    if not os.path.exists(target):
        if not gdown.download(id=fid, output=target + '.part', quiet=True, progress=prog):
            raise RuntimeError('Drive refused the download (quota?)')
        move_into_place(target + '.part', target)
    return [target]


def mega():
    asyncio.coroutine = types.coroutine          # mega.py needs this on Python 3.11+
    from mega import Mega
    target = os.path.join(rars, key + '.rar')
    if os.path.exists(target):
        return [target]
    m = Mega().login()
    total = m.get_public_url_info(url)['size']
    out('P', 0, total)
    before = set(glob.glob(os.path.join(tempfile.gettempdir(), 'megapy_*')))
    stop = threading.Event()

    def watch():                                  # mega.py has no progress hook: watch its temp file
        while not stop.is_set():
            new = [p for p in glob.glob(os.path.join(tempfile.gettempdir(), 'megapy_*')) if p not in before]
            if new:
                try:
                    out('P', os.path.getsize(max(new, key=os.path.getmtime)), total)
                except OSError:
                    pass
            time.sleep(0.7)
    threading.Thread(target=watch, daemon=True).start()
    part = os.path.join(rars, key + '.rar.part')
    try:
        path = m.download_url(url, dest_path=rars, dest_filename=key + '.rar.part')
    except OSError as ex:
        # mega.py moves its finished temp file while still holding it open, so on Windows the copy into rars succeeds
        # but deleting the temp file fails (WinError 32). The integrity check ran before the move, so the copy is good.
        if getattr(ex, 'winerror', None) == 32 and os.path.exists(part) and os.path.getsize(part) >= total:
            path = part
        else:
            raise
    finally:
        stop.set()
    move_into_place(str(path), target)
    for f in set(glob.glob(os.path.join(tempfile.gettempdir(), 'megapy_*'))) - before:     # leftover temp copy
        try:
            os.remove(f)
        except OSError:
            pass
    return [target]


try:
    files = mega() if kind == 'mega' else drive()
    out('DONE', json.dumps(files))
except Exception as ex:
    out('ERR', str(ex).replace('\n', ' ')[:200])
    sys.exit(1)
