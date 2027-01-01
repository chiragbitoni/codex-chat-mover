# Codex Chat Mover

**Move your Codex desktop chats to another Windows PC. Full history, the folders they work in, and every file checked.**

The Codex app keeps your chats on one PC. There is no export, no import and no sync for them. Copying the data folder by hand looks easy, but it usually ends with missing history, or with chats that point at folders that are not there.

Codex Chat Mover does the move properly, over your home network, and proves that it worked.

## What you get

- **All your chats, with full history.** They show up in Codex on the new PC the way they look on the old one, pinned chats included.
- **The folders your chats work in.** The tool finds them for you and suggests other folders your chats mention.
- **Every file checked.** Each file is compared by fingerprint (SHA-256) between the two PCs. Anything that differs is fetched again.
- **Safe to interrupt.** Wi-Fi dropped? A PC went to sleep? Run the same step again and it carries on where it stopped.
- **Nothing is deleted.** The new PC's own Codex data is moved to a backup folder first.
- **Your sign-in stays where it is.** Sign-in files never leave the old PC.
- **Nothing to install on the new PC.** It uses what Windows already has: PowerShell, curl and tar.

## Built from a real move

This tool grew out of one real move between two Windows 11 PCs:

- 163 GB, 521,742 files, 7 chats (two of them very long).
- At the end, every file on the new PC matched the old PC, and all 7 chats opened with their full history.
- During that move the Wi-Fi dropped and one part never arrived. The file check noticed the 1,634 missing files and fetched them again. The cause is fixed, and it now has its own test.

What you download here is that tool made general, so it works with any user name and any folders. It passes a full rehearsal (`python selftest.py`) and plans that same move file for file. It has not yet been run between two PCs in exactly this form, so please open an issue and say how your move went.

## How it works

```
        OLD PC                                   NEW PC
 python codex_mover.py serve      <---->      .\get pull all

 - makes a safe copy of the                 - downloads 6 parts at a time
   chat databases                           - fingerprints every file
 - answers ONE PC only,                     - asks again for anything
   and only with the secret                   that does not match
```

## Before you start

- Two Windows PCs on the same home network. Tested on Windows 11.
- The Codex desktop app on both PCs, the same version if possible.
- On the new PC: open Codex once, sign in, then quit it.
- Python 3.12 or newer on the **old** PC. The new PC needs nothing extra.
- Quit Codex on both PCs before the final copy, so nothing changes half way.
- Set **Sleep** to **Never** on both PCs until the move is done (Settings > System > Power).
- Enough free disk space on the new PC for the folders you choose.

## Steps

### On the old PC

1. Download this project (**Code > Download ZIP**), unzip it, and open PowerShell in that folder.
2. Find the folders your chats use:
   ```
   python codex_mover.py scan
   ```
   This can take a minute or two. It writes `folders.txt`. Open it. The working folders of your chats are already listed. Below them are other folders your chats mention: remove the `# ` in front of the ones you want to take along.
3. See what will be sent:
   ```
   python codex_mover.py check
   ```
4. Find the new PC's address: on the new PC, run `ipconfig` and note the **IPv4 Address** (for example `192.168.1.20`).
5. Start serving, with that address:
   ```
   python codex_mover.py serve 192.168.1.20
   ```
   Windows may ask whether Python may use the network. Allow it for the kind of network you are on (Windows calls it **private** or **public**). The program then prints the exact commands for the new PC.

### On the new PC

Open PowerShell and run the printed commands, one at a time:

| Command | What it does |
|---|---|
| `mkdir codex-move; cd codex-move` | Makes a working folder. |
| `curl.exe -o get.cmd http://.../s/get.cmd` | Fetches the small helper. Copy this line from the old PC's window. |
| `.\get look` | Optional. Shows what is on this PC. Changes nothing. |
| `.\get aside` | Moves this PC's own Codex data into a dated backup folder. |
| `.\get pull all` | Copies everything and checks every file. Safe to run again. |
| `.\get link` | Makes the old PC's folder paths work here. Needs admin rights once: approve the Windows prompt if it shows. Does nothing if both PCs use the same user folder name. |
| `.\get switch` | Puts the chat history in place. |

### Finish

1. Open Codex on the new PC and sign in with the **same account** you used on the old PC.
2. Open each chat and scroll up. The full history should be there.
3. On the old PC, press **Ctrl+C** to stop the program.
4. From now on, use Codex on the new PC only. If you keep using both, the two copies drift apart.

## What is moved

| Moved | Not moved |
|---|---|
| Chats and their full history | Your sign-in |
| Pinned chats and the chat list | The Codex settings file (`config.toml`) |
| Attachments and generated images | Plugins (Codex downloads them again) |
| Pictures you pasted into chats | Programs your chats use (Python, Node, Blender, ...) |
| Skills, automations, memories | Website sign-ins inside Codex's browser |
| `AGENTS.md`, rules and prompts | |
| The folders you choose in `folders.txt` | |

## Good to know

- **Unofficial.** This is not made or supported by OpenAI. A future Codex version may store chats differently.
- **Young project.** The move it was built from used one pair of Windows 11 PCs and Codex app version 26.1218. Windows only.
- **Folder links stay links.** A folder link (junction) inside one of your folders is made again on the new PC. Its content is not copied twice.
- **It replaces, it does not merge.** The new PC ends up with the old PC's chats. What was on the new PC before goes into the backup folder.
- **Same drive letters.** A folder outside your user folder goes to the same path on the new PC. If the new PC has no such drive, that folder is skipped and the tool tells you.
- **Same account.** Chats belong to the ChatGPT account that made them.
- **Timed runs move too.** Let automations run on one PC only, or the same work is done twice.
- **Home network only.** The copy travels over plain HTTP inside your network. It is limited to one PC's address and protected by a random secret, but do not use it on public Wi-Fi.
- **Check the folder list yourself.** The scan cannot read older, compressed chat files, so it may miss a folder.
- **Pasted pictures** rely on Windows short file names lining up between the two PCs. They usually do. If a picture shows "Failed", the chat text is still complete.

## Questions

**"Could not get ... from the old PC."**
Most often this is the firewall on the old PC. When Python first listens, Windows asks whether to allow it. It must be allowed for the kind of network you are on, private or public (see Settings > Network & internet). Also check that `codex_mover.py serve` is still running there and that both PCs are on the same network.

**It stopped half way.**
Run `.\get pull all` again. Parts that already arrived are skipped, and every file is checked again.

**The chats do not show up.**
Sign in to Codex with the account you used on the old PC.

**A folder already exists on the new PC.**
Files with the same name are replaced. To never replace anything, run `.\get pull all keep`. Differences are then only reported.

**How do I remove the backup folder later?**
Use this, not PowerShell's `Remove-Item`:
```
cmd /c rd /s /q "%USERPROFILE%\.codex-before-move-DATE"
```
Codex data can contain a folder link into the live Codex folder. `rd` removes such a link safely. `Remove-Item -Recurse` in Windows PowerShell can follow it.

**Can I try it without touching my data?**
Yes. `python selftest.py` runs a complete move between two made-up PCs inside a temp folder.

## License

MIT. See [LICENSE](LICENSE).

This project is not affiliated with OpenAI. "Codex" and "ChatGPT" are trademarks of OpenAI.
