"""Codex Chat Mover: run this on the OLD PC.

It lets ONE other PC on your home network download your Codex desktop chats and the folders they work in.
Nothing on this PC can be changed from the network: it only answers read requests from the one address you
name, and every request needs a random secret that is made on this PC and kept in the "state" folder.

  python codex_mover.py scan            find the folders your chats use and write folders.txt
  python codex_mover.py check           list what would be sent, without serving anything
  python codex_mover.py serve NEW-PC    serve it to that one PC (NEW-PC is its address, like 192.168.1.20)
"""
import ctypes
import hashlib
import http.server
import os
import re
import secrets
import socket
import sqlite3
import sys
import tarfile
import tempfile
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
STATE = HERE / "state"  # the secret, database copies and logs of your own move: never part of the project
SNAP = STATE / "snapshot"
REPORTS = STATE / "reports"
FOLDERS_FILE = HERE / "folders.txt"
HOME = Path.home()
CODEX = HOME / ".codex"
TEMP = Path(tempfile.gettempdir())
PORT = 8765
SILENCE_LIMIT = 3 * 3600  # seconds without any request from the new PC before this stops by itself
CHUNK_BYTES = 1 << 30  # about 1 GB of files per download stream
CHUNK_FILES = 20000
SCRIPTS = ("get.cmd", "look.ps1", "aside.ps1", "pull.ps1", "link.ps1", "switch.ps1")
STAGING = "%HOME%\\.codex-from-old-pc"  # the new PC swaps %HOME% for its own user folder

# Codex databases: copied with SQLite's own backup so the copy is consistent even while Codex is open.
STORE_DBS = (
    "state_*.sqlite",
    "thread_history_*.sqlite",
    "turn_metadata_*.sqlite",
    "goals_*.sqlite",
    "memories_*.sqlite",
    ".codex-global-state.sqlite",
    "sqlite/codex.db",
)
# The rest of the chat store, taken as it is. Left out on purpose: the sign-in (auth.json), this PC's identity
# (installation_id, cap_sid, .sandbox*), config.toml, plugins, caches, logs and lock files.
STORE_PARTS = (
    "sessions",
    "archived_sessions",
    "attachments",
    "generated_images",
    "visualizations",
    "skills",
    "automations",
    "dictation-history",
    "rules",
    "prompts",
    "AGENTS.md",
    "session_index.jsonl",
    "transcription-history.jsonl",
    ".codex-global-state.json",
    ".codex-global-state.json.bak",
)

TOKEN = ""
BIND = ("127.0.0.1", PORT)
NEW_PC = ""
log_lock = threading.Lock()


def log(name, text):
    REPORTS.mkdir(parents=True, exist_ok=True)
    with log_lock, open(REPORTS / name, "a", encoding="utf-8") as f:
        f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {text}\n")


def long(path):
    """Windows long-path form, so deep folders can be read."""
    path = os.path.abspath(str(path))
    return path if path.startswith("\\\\?\\") else "\\\\?\\" + path


def plain(path):
    return path[4:] if path.startswith("\\\\?\\") else path


def inside(path, parent):
    path, parent = os.path.normpath(str(path)).lower(), os.path.normpath(str(parent)).lower().rstrip("\\")
    return path == parent or path.startswith(parent + "\\")


def dest_for(path):
    """Where a folder goes on the new PC: the same path, with this PC's user folder swapped for the new one."""
    path = os.path.normpath(str(path))
    return "%HOME%" + path[len(str(HOME)):] if inside(path, HOME) else path


class FileSet:
    def __init__(self, name, dest, root=None):
        self.name, self.dest, self.root = name, dest, root
        self.dirs = []  # relative folder paths, "/" separated
        self.files = []  # (relative path, absolute path on this PC, size when listed)
        self.links = []  # (relative path, target path on this PC) for folder links, which are not entered
        self.chunks = []  # lists of indexes into self.files
        self.sha = {}  # relative path -> (sha256, size) of the bytes actually sent
        self.unreadable = {}  # relative path -> error

    def add_tree(self, root, rel=""):
        with os.scandir(long(root)) as it:
            entries = sorted(it, key=lambda e: e.name.lower())
        for e in entries:
            r = f"{rel}/{e.name}" if rel else e.name
            if e.is_junction() or (e.is_symlink() and e.is_dir()):  # never entered: a link can point back at its parent
                self.links.append((r, plain(os.readlink(e.path))))
            elif e.is_dir():
                self.dirs.append(r)
                self.add_tree(e.path, r)
            else:  # a file, or a file link: its content is sent
                try:
                    size = e.stat().st_size
                except OSError as err:
                    self.unreadable[r] = str(err)
                    continue
                self.files.append((r, e.path, size))

    def add_file(self, path, rel):
        self.files.append((rel, long(path), os.path.getsize(path)))

    def make_chunks(self):
        chunk, size = [], 0
        for i, (_, _, n) in enumerate(self.files):
            if chunk and (size + n > CHUNK_BYTES or len(chunk) >= CHUNK_FILES):
                self.chunks.append(chunk)
                chunk, size = [], 0
            chunk.append(i)
            size += n
        if chunk or self.dirs:
            self.chunks.append(chunk)

    @property
    def total(self):
        return sum(n for _, _, n in self.files)


def store_dbs():
    """The chat databases that exist on this PC, as paths relative to the Codex folder."""
    names = []
    for pattern in STORE_DBS:
        names += sorted(p.relative_to(CODEX).as_posix() for p in CODEX.glob(pattern))
    return names


def snapshot_dbs():
    names = store_dbs()
    for name in names:
        dst = SNAP / name
        dst.parent.mkdir(parents=True, exist_ok=True)
        for old in (dst, Path(str(dst) + "-wal"), Path(str(dst) + "-shm")):
            old.unlink(missing_ok=True)
        src = sqlite3.connect(f"file:///{(CODEX / name).as_posix()}?mode=ro", uri=True)
        out = sqlite3.connect(dst)
        src.backup(out)
        out.close()
        src.close()
        if Path(name).name.startswith("state_"):
            # This table is the old PC's own remote-control identity; the new PC has to make its own.
            con = sqlite3.connect(dst)
            if con.execute("select 1 from sqlite_master where name='remote_control_enrollments'").fetchone():
                con.execute("DELETE FROM remote_control_enrollments")
                con.commit()
            con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            con.close()
    for name in names:  # prove each copy is a healthy database before it is sent anywhere
        con = sqlite3.connect(f"file:///{(SNAP / name).as_posix()}?mode=ro", uri=True)
        result = con.execute("PRAGMA quick_check").fetchone()[0]
        con.close()
        print(f"  {name}: {result}", flush=True)
        if result != "ok":
            raise SystemExit(f"The copy of {name} is damaged. Close Codex on this PC and try again.")
    return names


def read_folders():
    """folders.txt: one folder per line. A line starting with # is ignored, and so is anything after ' | '."""
    found = []
    if not FOLDERS_FILE.exists():
        return found
    for line in FOLDERS_FILE.read_text(encoding="utf-8-sig").splitlines():
        line = line.split(" | ")[0].strip().strip('"')
        if not line or line.startswith("#"):
            continue
        path = os.path.normpath(os.path.expandvars(line))
        if any(path.lower() == p.lower() for p in found):
            continue
        if not os.path.isdir(path):
            print(f"  skipped, not a folder on this PC: {path}")
        elif inside(CODEX, path):  # a drive, the whole user folder ...: it would carry the sign-in file along
            print(f"  skipped, too broad (it contains your Codex sign-in files): {path}")
        else:
            found.append(path)
    return [p for p in found if not any(q != p and inside(p, q) for q in found)]  # drop folders inside listed ones


def build_sets(db_names):
    sets = {}
    store = FileSet("store", STAGING)
    for name in db_names:
        store.add_file(SNAP / name, name)
    for part in STORE_PARTS:
        path = CODEX / part
        if path.is_dir():
            store.dirs.append(part)
            store.add_tree(path, part)
        elif path.is_file():
            store.add_file(path, part)
    sets["store"] = store
    # Pictures pasted into chats live in this PC's temp folder, and the chats point at them there.
    pasted = FileSet("pasted", STAGING + "-pictures")
    for p in sorted(TEMP.glob("codex-clipboard-*.png")):
        pasted.add_file(p, p.name)
    sets["pasted"] = pasted
    folders = []
    for path in read_folders():
        # the name has to stay the same from run to run, because the new PC remembers which parts it has
        fs = FileSet("f" + hashlib.sha1(path.lower().encode("utf-8")).hexdigest()[:6], dest_for(path), path)
        fs.add_tree(path)
        folders.append(fs)
    for fs in sorted(folders, key=lambda fs: fs.total):  # small ones first
        sets[fs.name] = fs
    for fs in sets.values():
        fs.make_chunks()
    return sets


def to_pc(path, sets):
    """Where an old-PC path lives on the new PC, for a folder link that points into a copied folder."""
    for fs in sets.values():
        if fs.root and inside(path, fs.root):
            return fs.dest + os.path.normpath(path)[len(os.path.normpath(fs.root)):]
    return dest_for(path)


def fingerprint(path):
    h, size = hashlib.sha256(), 0
    with open(path, "rb") as f:
        while data := f.read(1 << 20):
            h.update(data)
            size += len(data)
            Handler.last_seen = time.time()
    return h.hexdigest(), size


class Hashing:
    def __init__(self, f, h):
        self.f, self.h = f, h

    def read(self, n=-1):
        data = self.f.read(n)
        self.h.update(data)
        Handler.last_seen = time.time()  # a long download counts as the new PC being alive
        return data


class Handler(http.server.BaseHTTPRequestHandler):
    server_version = "codex-chat-mover"
    sets = {}
    last_seen = time.time()

    def log_message(self, fmt, *args):
        pass

    def reply(self, code, body=b"", ctype="text/plain; charset=utf-8"):
        if isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def route(self):
        if self.client_address[0] != NEW_PC:
            log("denied.log", f"{self.client_address[0]} {self.command}")
            self.reply(403, "no")
            return None
        parts = [p for p in self.path.split("?", 1)[0].split("/") if p]
        if not parts or not secrets.compare_digest(parts[0], TOKEN):
            log("denied.log", f"{self.client_address[0]} bad secret")
            self.reply(404, "no")
            return None
        Handler.last_seen = time.time()
        log("server.log", f"{self.command} /{'/'.join(parts[1:])}")
        return parts[1:]

    def do_GET(self):
        parts = self.route()
        if parts is None:
            return
        try:
            if parts == ["ping"]:
                self.reply(200, "pong\n")
            elif parts == ["plan"]:
                rows = [f"{fs.name}\t{fs.dest}\t{len(fs.chunks)}\t{len(fs.files)}\t{fs.total}" for fs in self.sets.values()]
                self.reply(200, "\n".join(rows) + "\n")
            elif parts == ["links"]:
                rows = [
                    f"{fs.name}\t{fs.dest}\\{rel.replace('/', chr(92))}\t{to_pc(target, self.sets)}"
                    for fs in self.sets.values()
                    for rel, target in fs.links
                ]
                self.reply(200, "\n".join(rows) + ("\n" if rows else ""))
            elif len(parts) == 2 and parts[0] == "s" and parts[1] in SCRIPTS:
                text = (HERE / parts[1]).read_text(encoding="ascii")
                old_home = str(HOME).replace("'", "''")  # it lands inside a single-quoted PowerShell string
                text = text.replace("__BASE__", f"http://{BIND[0]}:{BIND[1]}/{TOKEN}").replace("__OLD_HOME__", old_home)
                # a .ps1 gets a byte-order mark: without it Windows PowerShell misreads non-English letters in the path
                mark = "\ufeff" if parts[1].endswith(".ps1") else ""
                self.reply(200, mark + text.replace("\r\n", "\n").replace("\n", "\r\n"))
            elif len(parts) == 3 and parts[0] == "tar":
                self.send_tar(self.sets[parts[1]], int(parts[2]))
            elif len(parts) == 3 and parts[0] == "file":
                self.send_file(self.sets[parts[1]], int(parts[2]))
            else:
                self.reply(404, "unknown\n")
        except (KeyError, IndexError, ValueError, FileNotFoundError) as err:
            self.reply(404, f"{type(err).__name__}\n")

    def send_tar(self, fs, idx):
        chunk = fs.chunks[idx]
        self.send_response(200)
        self.send_header("Content-Type", "application/x-tar")
        self.end_headers()
        # gzip on the way: the network is usually the slow part; tar on the new PC unpacks it
        with tarfile.open(fileobj=self.wfile, mode="w|gz", compresslevel=6, format=tarfile.PAX_FORMAT, bufsize=1 << 20) as tar:
            tar.copybufsize = 1 << 20
            if idx == 0:
                for d in fs.dirs:
                    info = tarfile.TarInfo(d)
                    info.type, info.mode, info.mtime = tarfile.DIRTYPE, 0o755, time.time()
                    tar.addfile(info)
            for i in chunk:
                rel, path, _ = fs.files[i]
                try:
                    f = open(path, "rb")
                except OSError as err:
                    fs.unreadable[rel] = str(err)
                    continue
                with f:
                    st = os.fstat(f.fileno())
                    info = tarfile.TarInfo(rel)
                    info.size, info.mtime, info.mode = st.st_size, st.st_mtime, 0o644
                    h = hashlib.sha256()
                    tar.addfile(info, Hashing(f, h))
                    fs.sha[rel] = (h.hexdigest(), st.st_size)
                    fs.unreadable.pop(rel, None)

    def send_file(self, fs, i):
        rel, path, _ = fs.files[i]
        try:
            f = open(path, "rb")
        except OSError as err:
            fs.unreadable[rel] = str(err)
            self.reply(404, "unreadable\n")
            return
        with f:
            left = size = os.fstat(f.fileno()).st_size
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Length", str(size))
            self.end_headers()
            h = hashlib.sha256()
            while left:
                data = f.read(min(left, 1 << 20))
                if not data:
                    return  # the file shrank while reading: the new PC sees a short download and asks again
                h.update(data)
                self.wfile.write(data)
                left -= len(data)
            fs.sha[rel] = (h.hexdigest(), size)

    def do_POST(self):
        parts = self.route()
        if parts is None:
            return
        body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        if len(parts) == 2 and parts[0] == "report":
            name = Path(parts[1]).name
            text = body.decode("utf-8-sig", "replace").rstrip()
            log(f"{name}.log", "\n" + text)
            for line in text.splitlines()[:30]:
                print(f"  new PC, {name}: {line}", flush=True)
            self.reply(200, "ok\n")
        elif len(parts) == 2 and parts[0] == "verify" and parts[1] in self.sets:
            self.reply(200, self.verify(self.sets[parts[1]], body))
        else:
            self.reply(404, "unknown\n")

    def verify(self, fs, body):
        """Compare the new PC's list (sha256, size, path) with what was sent; answer with what it must fetch again."""
        got = {}
        for line in body.decode("utf-8-sig", "replace").splitlines():
            sha, size, rel = line.split("\t", 2)
            got[rel.lower()] = (sha.lower(), int(size))
        known = set()
        redo, ok = [], 0
        for i, (rel, path, _) in enumerate(fs.files):
            known.add(rel.lower())
            if rel in fs.unreadable:
                continue
            if rel not in fs.sha and rel.lower() in got:
                # sent by an earlier run of this program: fingerprint this PC's own file now
                try:
                    fs.sha[rel] = fingerprint(path)
                except OSError as err:
                    fs.unreadable[rel] = str(err)
                    continue
            if rel in fs.sha and got.get(rel.lower()) == fs.sha[rel]:
                ok += 1
            else:
                try:
                    mtime = os.path.getmtime(path)
                except OSError:
                    mtime = 0
                redo.append(f"R\t{i}\t{mtime}\t{rel}")
        extra = sorted(r for r in got if r not in known)
        head = f"SUMMARY set={fs.name} files={len(fs.files)} ok={ok} redo={len(redo)} extra_on_new_pc={len(extra)} unreadable_on_old_pc={len(fs.unreadable)}"
        detail = [head] + redo + [f"EXTRA\t{r}" for r in extra] + [f"UNREADABLE\t{r}\t{e}" for r, e in fs.unreadable.items()]
        (REPORTS / f"verify-{fs.name}.txt").write_text("\n".join(detail) + "\n", encoding="utf-8")
        if not redo:  # keep the proof: every file of this set with the fingerprint both sides agree on
            with open(REPORTS / f"verified-{fs.name}.tsv", "w", encoding="utf-8") as f:
                for rel, (sha, size) in sorted(fs.sha.items()):
                    f.write(f"{sha}\t{size}\t{rel}\n")
        log("server.log", head)
        print(f"  checked: {head}", flush=True)
        return "\n".join([head] + redo + [f"X\t{r}" for r in extra]) + "\n"


class Server(http.server.ThreadingHTTPServer):
    daemon_threads = True


# ---- scan: which folders do the chats need? ----

PATH = re.compile(rb'[A-Za-z]:[\\/]+(?:[^\\/"<>|:*?\r\n\x00-\x1f]{1,80}[\\/]+){0,5}[^\\/"<>|:*?\r\n\x00-\x1f]{1,80}')
SYSTEM = ("windows", "program files", "program files (x86)", "programdata", "users", "$recycle.bin")


def chat_folders():
    """The working folder Codex recorded for each chat."""
    found = {}
    for db in sorted(CODEX.glob("state_*.sqlite")):
        con = sqlite3.connect(f"file:///{db.as_posix()}?mode=ro", uri=True)
        try:
            if "cwd" in {row[1] for row in con.execute("pragma table_info(threads)")}:
                for (cwd,) in con.execute("select distinct cwd from threads where cwd is not null"):
                    path = os.path.normpath(plain(cwd))
                    if os.path.isdir(path) and not inside(CODEX, path):
                        found[path.lower()] = path
        finally:
            con.close()
    return sorted(found.values(), key=str.lower)


def project_of(path):
    """The folder a mentioned path most likely belongs to, or None for system and settings places."""
    parts = [p.strip(" .") for p in re.split(r"[\\/]+", path)]
    if "" in parts[:-1]:  # a name made only of spaces or dots: Windows would quietly read it as its parent
        return None
    parts = [p for p in parts if p]
    path = "\\".join(parts)
    if inside(path, HOME):
        rel = parts[len(HOME.parts):]
        if len(rel) < 2 or rel[0].startswith(".") or rel[0].lower() == "appdata":
            return None
        deep = 4 if [r.lower() for r in rel[:2]] == ["documents", "codex"] else 2  # Codex's own workspaces sit deeper
        return str(HOME.joinpath(*rel[:deep])) if len(rel) >= deep else None
    if len(parts) < 2 or parts[1].lower() in SYSTEM:
        return None
    return parts[0].upper() + "\\" + parts[1]


def measure(root, limit=500_000):
    """Files and bytes in a folder; stops counting at the limit so a huge unrelated folder does not hold up the scan."""
    files = size = 0
    stack = [long(root)]
    while stack and files < limit:
        try:
            with os.scandir(stack.pop()) as it:
                for e in it:
                    if e.is_junction() or e.is_symlink():
                        continue
                    if e.is_dir():
                        stack.append(e.path)
                    else:
                        files += 1
                        size += e.stat().st_size
        except OSError:
            pass
    return files, size


def scan():
    if not CODEX.is_dir():
        raise SystemExit(f"No Codex data found at {CODEX}")
    chat = chat_folders()
    print(f"Working folders of your chats: {len(chat)}")
    counts, names, skipped = {}, {}, 0
    for p in sorted((CODEX / "sessions").rglob("rollout-*")):
        if p.suffix != ".jsonl":
            skipped += 1  # older parts of long chats are stored compressed; those are not read here
            continue
        for m in PATH.finditer(p.read_bytes()):
            root = project_of(m.group(0).decode("utf-8", "replace"))
            if root:
                counts[root.lower()] = counts.get(root.lower(), 0) + 1
                names[root.lower()] = root
    others = []
    for key, n in sorted(counts.items(), key=lambda kv: -kv[1]):
        root = names[key]
        if n < 5 or len(others) >= 20 or any(inside(root, c) for c in chat) or inside(CODEX, root) or not os.path.isdir(root):
            continue
        files, size = measure(root)
        more = "more than " if files >= 500_000 else ""
        others.append(f"# {root} | {more}{size / 1e9:.1f} GB, {more}{files} files, mentioned {n} times")
    lines = [
        "# Folders to copy to the new PC, one per line. Lines that start with # are ignored.",
        "# Each folder goes to the same place on the new PC (folders inside your user folder go into the new one).",
        "",
        "# Working folders of your chats:",
        *chat,
        "",
        '# Other folders your chats mention. Remove the "# " in front of the ones they need:',
        *others,
    ]
    text = "\n".join(lines) + "\n"
    print(text)
    if skipped:
        print(f"Note: {skipped} older, compressed chat files were not read for folder names.")
    if FOLDERS_FILE.exists():
        print(f"{FOLDERS_FILE.name} already exists and was left as it is. Delete it and scan again to start over.")
    else:
        FOLDERS_FILE.write_text(text, encoding="utf-8")
        print(f"Saved as {FOLDERS_FILE}. Open it, keep the folders you want, then run:  python codex_mover.py check")


# ---- check and serve ----

def prepare():
    if not CODEX.is_dir():
        raise SystemExit(f"No Codex data found at {CODEX}")
    REPORTS.mkdir(parents=True, exist_ok=True)
    print("Taking a consistent copy of the Codex databases ...", flush=True)
    names = snapshot_dbs()
    print("Listing files ...", flush=True)
    sets = build_sets(names)
    for fs in sets.values():
        what = fs.root or {"store": "chat history", "pasted": "pictures pasted into chats"}[fs.name]
        line = f"{fs.name:8} {len(fs.files):7} files {fs.total / 1e9:8.2f} GB  {what} -> {fs.dest}"
        print("  " + line, flush=True)
        log("server.log", line)
        for rel, err in fs.unreadable.items():
            print(f"    cannot read {rel}: {err}")
    print(f"  TOTAL    {sum(len(fs.files) for fs in sets.values()):7} files {sum(fs.total for fs in sets.values()) / 1e9:8.2f} GB")
    return sets


def serve(new_pc):
    global TOKEN, BIND, NEW_PC
    try:
        NEW_PC = socket.gethostbyname(new_pc)
        probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        probe.connect((NEW_PC, 9))  # sends nothing: only asks Windows which of this PC's addresses faces the new PC
        BIND = (probe.getsockname()[0], PORT)
        probe.close()
    except OSError as err:
        raise SystemExit(f"Cannot work out how to reach {new_pc}: {err}")
    Handler.sets = prepare()
    token_file = STATE / "token.txt"
    if not token_file.exists():
        token_file.write_text(secrets.token_hex(16))
    TOKEN = token_file.read_text().strip()
    try:
        server = Server(BIND, Handler)
    except OSError as err:
        raise SystemExit(f"Cannot listen on {BIND[0]}:{BIND[1]}: {err}")
    ctypes.windll.kernel32.SetThreadExecutionState(0x80000001)  # keep this PC awake while this runs
    threading.Thread(target=server.serve_forever, daemon=True).start()
    print(f"""
Ready. This PC now answers {NEW_PC} only. On the NEW PC, open PowerShell and run these one at a time:

  mkdir codex-move; cd codex-move
  curl.exe -o get.cmd http://{BIND[0]}:{BIND[1]}/{TOKEN}/s/get.cmd
  .\\get look        (optional: shows what is there, changes nothing)
  .\\get aside       (moves the new PC's own Codex data into a backup folder)
  .\\get pull all    (copies and checks everything; safe to run again)
  .\\get link        (makes the old folder paths work; asks for admin once)
  .\\get switch      (puts the chat history in place)

Leave this window open until the last step is done. Press Ctrl+C to stop.
""", flush=True)
    Handler.last_seen = time.time()
    try:
        while time.time() - Handler.last_seen < SILENCE_LIMIT:
            time.sleep(5)
        print("Stopped: the new PC has been silent for a long time.")
    except KeyboardInterrupt:
        print("Stopped.")
    server.shutdown()


def main():
    if sys.version_info < (3, 12) or os.name != "nt":
        raise SystemExit("This needs Windows and Python 3.12 or newer.")
    command = sys.argv[1] if len(sys.argv) > 1 else ""
    if command == "scan":
        scan()
    elif command in ("check", "serve"):
        if not FOLDERS_FILE.exists():
            scan()
            raise SystemExit(0)
        if command == "check":
            prepare()
        elif len(sys.argv) < 3:
            raise SystemExit("Give the new PC's address:  python codex_mover.py serve 192.168.1.20")
        else:
            serve(sys.argv[2])
    else:
        print(__doc__)


if __name__ == "__main__":
    main()
