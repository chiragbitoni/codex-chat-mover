"""End-to-end rehearsal on one PC.

Builds a made-up old PC and a made-up new PC inside a temp folder, runs every step between them over
127.0.0.1 and checks the result. It touches nothing outside that temp folder.   Run:  python selftest.py
"""
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import urllib.error
import urllib.request
from pathlib import Path

import codex_mover as m

sys.stdout.reconfigure(errors="replace")  # the made-up names contain accents that some consoles cannot print
tmp = Path(tempfile.mkdtemp(prefix="mover-selftest-"))
old_home, new_home = tmp / "old" / "Old Us\u00e9r", tmp / "new" / "New Us\u00e9r"  # a space and an accent on purpose
codex = old_home / ".codex"
proj = old_home / "Documents" / "Codex" / "2026-01-01" / "proj"
outside, new_outside = tmp / "old" / "Drive D" / "w\u00f6rk", tmp / "new" / "Drive D" / "w\u00f6rk"
old_temp = tmp / "old" / "temp"
work = new_home / "codex-move"

# ---- the made-up old PC ----
(codex / "sessions" / "2026" / "01" / "01").mkdir(parents=True)
(codex / "sqlite").mkdir()
con = sqlite3.connect(codex / "state_5.sqlite")
con.execute("create table threads (id text, cwd text)")
con.execute("insert into threads values ('t1', ?)", ("\\\\?\\" + str(proj),))
con.execute("create table remote_control_enrollments (id text)")
con.execute("insert into remote_control_enrollments values ('this-pc-only')")
con.commit()
con.close()
sqlite3.connect(codex / "sqlite" / "codex.db").execute("create table t (x)").connection.close()
(codex / "sessions" / "2026" / "01" / "01" / "rollout-2026-01-01T00-00-00-t1.jsonl").write_text('{"text": "hello"}\n' * 3)
(codex / "sessions" / "2026" / "01" / "01" / "rollout-2025-12-31T00-00-00-t1.jsonl.zst").write_bytes(os.urandom(500))
(codex / "session_index.jsonl").write_text('{"id": "t1"}\n')
(codex / "AGENTS.md").write_text("be kind")
(codex / "auth.json").write_text("OLD-PC-SIGN-IN")  # must never travel
(codex / "config.toml").write_text("old pc settings")  # stays too
(proj / "sub" / "deep").mkdir(parents=True)
(proj / "empty").mkdir()
(proj / "a.txt").write_text("hello")
(proj / "zero.dat").write_bytes(b"")
(proj / "sub" / "big.bin").write_bytes(os.urandom(3_000_000))
(proj / "sub" / "deep" / "name with space \u00e9.txt").write_text("unicode name", encoding="utf-8")
subprocess.run(["cmd", "/c", "mklink", "/J", str(proj / "link"), str(proj / "sub")], check=True, capture_output=True)
subprocess.run(["cmd", "/c", "mklink", "/J", str(proj / "loop"), str(proj)], check=True, capture_output=True)  # points at its own parent
os.utime(proj / "a.txt", (1_700_000_000.5, 1_700_000_000.5))
outside.mkdir(parents=True)
(outside / "w1.bin").write_bytes(os.urandom(2_500_000))
(outside / "w2.txt").write_text("work file")
old_temp.mkdir()
(old_temp / "codex-clipboard-11111111-2222-3333-4444-555555555555.png").write_bytes(b"\x89PNG picture")

# ---- the made-up new PC ----
(new_home / ".codex" / "plugins").mkdir(parents=True)
(new_home / ".codex" / "auth.json").write_text("NEW-PC-SIGN-IN")
(new_home / ".codex" / "old-chat.txt").write_text("a chat that was here before")
work.mkdir()
env = dict(os.environ, USERPROFILE=str(new_home))

# ---- point the program at the made-up old PC ----
m.HOME, m.CODEX, m.TEMP = old_home, codex, old_temp
m.STATE, m.FOLDERS_FILE = tmp / "old" / "state", tmp / "old" / "folders.txt"
m.SNAP, m.REPORTS = m.STATE / "snapshot", m.STATE / "reports"
m.CHUNK_BYTES = 1_000_000  # force several parts
m.NEW_PC, m.TOKEN = "127.0.0.1", "selftest-secret"
real_dest = m.dest_for
m.dest_for = lambda p: str(new_outside) if m.inside(p, outside) else real_dest(p)  # one PC cannot copy a folder onto itself


class Flaky(m.Handler):
    """The first download of part 2 of every folder dies, the way a dropped Wi-Fi connection would."""
    died = set()

    def send_tar(self, fs, idx):
        if fs.root and idx == 1 and fs.name not in Flaky.died:
            Flaky.died.add(fs.name)
            self.close_connection = True
            self.connection.close()
            return
        super().send_tar(fs, idx)


class QuietServer(m.Server):
    def handle_error(self, request, client_address):
        pass


def run(*args):
    args = [str(work / "get.cmd") if a == "get.cmd" else a for a in args]  # on a real PC this is typed as .\get
    r = subprocess.run(args, cwd=work, env=env, capture_output=True, text=True, errors="replace")
    assert r.returncode == 0, f"{args}\n{r.stdout}\n{r.stderr}"
    return r.stdout


def same(a, b):
    return b.is_file() and a.read_bytes() == b.read_bytes()


server = None
try:
    # 1. scan: the chat's own working folder is found, and broad or missing folders are refused
    assert m.project_of(r"D:\Work\app\src\main.py") == r"D:\Work"
    assert m.project_of(str(old_home) + r"\Documents\Codex\2026-01-01\proj\a.txt") == str(proj)
    assert m.project_of(str(old_home) + r"\Desktop\thing\file.txt") == str(old_home / "Desktop" / "thing")
    assert m.project_of(str(old_home) + r"\AppData\Local\Temp\x.png") is None
    assert m.project_of(r"C:\Windows\System32\cmd.exe") is None
    assert m.project_of("D:\\      ") is None and m.project_of("D:\\   \\x.txt") is None  # never a whole drive
    assert m.project_of("D:\\Work  \\x.txt") == r"D:\Work"
    m.scan()
    assert str(proj) in m.read_folders(), m.FOLDERS_FILE.read_text()
    with open(m.FOLDERS_FILE, "a", encoding="utf-8") as f:  # what a user would add by hand
        f.write(f"{outside} | a note\n{old_home}\n{tmp / 'not-there'}\n{proj / 'sub'}\n")
    assert sorted(m.read_folders()) == sorted([str(proj), str(outside)]), m.read_folders()

    # 2. what would be sent
    sets = m.prepare()
    store, pasted = sets["store"], sets["pasted"]
    names = {rel for rel, _, _ in store.files}
    assert {"state_5.sqlite", "sqlite/codex.db", "AGENTS.md", "session_index.jsonl"} <= names, names
    assert not any("auth" in n or "config" in n for n in names), names
    assert len(pasted.files) == 1 and len(sets) == 4
    fp = next(fs for fs in sets.values() if fs.root == str(proj))
    fo = next(fs for fs in sets.values() if fs.root == str(outside))
    assert fp.dest == r"%HOME%\Documents\Codex\2026-01-01\proj" and len(fp.links) == 2 and len(fp.chunks) >= 2, (fp.dest, fp.links)
    assert fo.dest == str(new_outside) and len(fo.chunks) >= 2

    Flaky.sets = sets
    server = QuietServer(("127.0.0.1", 0), Flaky)
    m.BIND = server.server_address
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{m.BIND[1]}/{m.TOKEN}"

    # 3. the steps, typed the way the README says
    run("curl.exe", "-sS", "-f", "-o", "get.cmd", f"{base}/s/get.cmd")
    out = run("get.cmd", "look")
    assert "free " in out and "folder link:" in out, out
    # the old user folder's name travels inside the script: the accent must arrive intact
    assert str(old_home) in (m.REPORTS / "look.log").read_text(encoding="utf-8"), "a non-English letter in a path was garbled"
    out = run("get.cmd", "aside", "test")
    backup = next(new_home.glob(".codex-before-move-*"))
    assert (backup / "old-chat.txt").is_file() and (backup / "plugins").is_dir(), out
    assert (new_home / ".codex" / "auth.json").read_text() == "NEW-PC-SIGN-IN"

    out = run("get.cmd", "pull", "all")
    print(out)
    assert "FINISHED: all 4 sets" in out, out
    assert out.count("failed (try 1), will retry") == 2, "a dead download must be noticed and retried"
    assert "redo=1" not in out and "redo=2" not in out, "the retry should leave nothing for the check to repair"
    staged = new_home / ".codex-from-old-pc"
    for rel, path, _ in store.files:
        assert same(Path(m.plain(path)), staged / rel), rel
    assert not (staged / "auth.json").exists() and not (staged / "config.toml").exists()
    con = sqlite3.connect(staged / "state_5.sqlite")
    assert con.execute("select count(*) from remote_control_enrollments").fetchone()[0] == 0
    assert con.execute("select count(*) from threads").fetchone()[0] == 1
    con.close()
    assert len(list((new_home / ".codex-from-old-pc-pictures").glob("*.png"))) == 1
    new_proj = new_home / "Documents" / "Codex" / "2026-01-01" / "proj"
    for rel, path, _ in fp.files:
        assert same(Path(m.plain(path)), new_proj / rel), rel
    for rel, path, _ in fo.files:
        assert same(Path(m.plain(path)), new_outside / rel), rel
    assert (new_proj / "empty").is_dir()
    assert os.path.isjunction(new_proj / "link") and (new_proj / "link" / "big.bin").is_file()
    assert os.path.isjunction(new_proj / "loop") and os.path.samefile(new_proj / "loop", new_proj)
    assert abs((new_proj / "a.txt").stat().st_mtime - 1_700_000_000.5) < 2, "file time not kept"
    assert (m.REPORTS / f"verified-{fp.name}.tsv").is_file()

    # 4. after a restart of the old-PC program its list of sent fingerprints is gone: the check must still pass
    #    Also: the folder links exist now and one points at its own parent, so the check must not walk into them.
    #    And a chat file that is no longer on the old PC must not stay in the staging folder.
    for fs in sets.values():
        fs.sha.clear()
    (staged / "sessions" / "stale.jsonl").write_text("renamed away on the old PC")
    out = run("get.cmd", "pull", "all")
    assert "FINISHED: all 4 sets" in out and "redo=1" not in out, out
    assert "removed a stale staged file: sessions/stale.jsonl" in out and not (staged / "sessions" / "stale.jsonl").exists(), out
    assert f"{fp.name} check 1 (4 files here)" in out and "extra_on_new_pc=2" not in out, out

    # 5. damage one file and remove another: the check must notice and fetch both again
    accented = Path("sub") / "deep" / "name with space \u00e9.txt"
    (new_proj / "a.txt").write_text("HELLO")
    (new_proj / "sub" / "big.bin").unlink()
    (new_proj / accented).write_text("damaged")
    out = run("get.cmd", "pull", fp.name)
    assert "redo=3" in out and "FINISHED: all 1 sets" in out, out
    assert same(proj / "a.txt", new_proj / "a.txt") and same(proj / "sub" / "big.bin", new_proj / "sub" / "big.bin")
    assert same(proj / accented, new_proj / accented)
    assert abs((new_proj / "a.txt").stat().st_mtime - 1_700_000_000.5) < 2, "file time not kept on a re-fetch"

    # 6. "keep" must report a difference but never replace what is on the new PC
    (new_proj / "a.txt").write_text("mine")
    out = run("get.cmd", "pull", fp.name, "keep")
    assert "redo=1" in out and (new_proj / "a.txt").read_text() == "mine", out
    run("get.cmd", "pull", fp.name)

    # 7. the folder link (rehearsal mode: in the temp folder, no admin)
    out = run("get.cmd", "link", str(tmp / "new" / "Old User"), str(new_home), "user")
    assert "RESULT: OK, folder link" in out and os.path.isjunction(tmp / "new" / "Old User"), out
    assert "not needed" in run("get.cmd", "link", str(new_home), str(new_home), "user")

    # 8. switch: history into the Codex folder, pictures into the temp folder, sign-in untouched
    out = run("get.cmd", "switch", str(staged), str(new_home / ".codex"), "test")
    assert "RESULT: OK" in out and "pasted pictures moved" in out, out
    live = new_home / ".codex"
    assert (live / "state_5.sqlite").is_file() and (live / "sessions" / "2026" / "01" / "01").is_dir() and (live / "AGENTS.md").is_file()
    assert (live / "auth.json").read_text() == "NEW-PC-SIGN-IN"
    assert len(list((new_home / ".codex-temp").glob("*.png"))) == 1
    assert not staged.exists() and not (new_home / ".codex-from-old-pc-pictures").exists()
    assert "STOPPED" in run("get.cmd", "switch", str(staged), str(live), "test")  # nothing left to move

    # 9. a wrong secret gets nothing
    try:
        urllib.request.urlopen(f"http://127.0.0.1:{m.BIND[1]}/wrong/plan")
        raise AssertionError("a wrong secret was accepted")
    except urllib.error.HTTPError as err:
        assert err.code == 404

    print("SELFTEST PASSED")
finally:
    if server:
        server.shutdown()
    new_links = new_home / "Documents" / "Codex" / "2026-01-01" / "proj"
    for link in (proj / "link", proj / "loop", new_links / "link", new_links / "loop", tmp / "new" / "Old User"):  # folder links go first, so cleanup cannot follow them
        if os.path.isjunction(link):
            os.rmdir(link)
    shutil.rmtree(tmp, ignore_errors=True)
