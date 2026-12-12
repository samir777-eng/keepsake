<div align="center">

<img src="docs/assets/banner.svg" width="100%" alt="keepsake: long-term memory and a code knowledge graph for Claude Code, a local-first plugin and MCP server">

# 👋 Give Claude Code a long-term memory, and a map of your code.

**Stop re-explaining your project every morning.** keepsake remembers the decisions you approve and maps how your code
fits together, so a new Claude Code session doesn't start from zero.

keepsake is an open-source **Claude Code plugin** and **MCP server** that gives Claude **persistent memory** across
sessions and a **code knowledge graph** of your Python, TypeScript and JavaScript projects, stored locally as plain
markdown and SQLite.

[![Get started](https://img.shields.io/badge/%E2%9A%A1%20Get%20started-in%205%20minutes-22d3ee?style=for-the-badge)](#-your-first-5-minutes)
[![See how it works](https://img.shields.io/badge/%F0%9F%94%81%20See-how%20it%20works-a78bfa?style=for-the-badge)](#-how-it-works)
[![Questions](https://img.shields.io/badge/%E2%9D%93%20Questions-answered-f472b6?style=for-the-badge)](#-questions-people-ask)

![License: Apache-2.0](https://img.shields.io/badge/license-Apache--2.0-22d3ee?style=flat-square)
![Python 3.9+](https://img.shields.io/badge/python-3.9%2B-818cf8?style=flat-square&logo=python&logoColor=white)
![macOS | Linux | Windows](https://img.shields.io/badge/macOS%20%7C%20Linux%20%7C%20Windows-tested-a78bfa?style=flat-square)
![Dependencies: 0](https://img.shields.io/badge/dependencies-0-e879f9?style=flat-square)
![Storage: local](https://img.shields.io/badge/storage-local-fb7185?style=flat-square)

<sub>Free and open source · runs on your own computer · you approve every memory</sub>

</div>

<p align="center"><img src="docs/assets/divider.svg" width="100%" alt=""></p>

## 💭 Sound familiar?

- *"We use pnpm here, never npm."* You've typed it five times this month.
- *"No, we decided against that library last week."* Claude wasn't there last week.
- *"Who calls this function?"* Claude searches the whole repo again, and again.

**keepsake is for you if** you use Claude Code every day, your projects outlive a single session, and you'd rather
your memory stayed on your own machine, in plain files you can read.

> [!TIP]
> **keepsake fixes both.** It remembers what you decided, and it maps your code so Claude can look things up
> instead of searching from scratch.

## 🎬 A week with keepsake

<sub>An illustration of the flow, not a recorded session.</sub>

| When | What happens |
|---|---|
| **Monday** | You tell Claude *"we use pnpm here, never npm."* When the session ends, keepsake proposes a memory that quotes your words. Next time, you open the review page (or type `memory accept 1`) and click **Save**. |
| **Wednesday** | In a new session you ask Claude to *install a date library with npm*. A one-line pointer to your pnpm note comes with the prompt, and Claude uses pnpm instead. You didn't have to say it again. |
| **Thursday** | *"What breaks if I change `createInvoice`?"* Claude asks the code map: callers, importers, and the notes you wrote about it, in milliseconds. |
| **Friday** | A note cites a file you deleted. keepsake still shows it, with a ⚠ warning that the file is gone, so Claude checks before relying on it. |

<p align="center"><img src="docs/assets/divider.svg" width="100%" alt=""></p>

## ✨ What you get

| Feature | What it does |
|---|---|
| 🧠 **Memory that lasts** | Decisions, rules and project facts are kept as plain markdown notes you can read and edit. When a prompt is about one of them, Claude gets a one-line pointer to it. When no note fits, Claude gets nothing. |
| 🗺️ **A map of your code** | Functions, classes, methods and files, what imports what and what calls what, for Python, TypeScript and JavaScript (Next.js and JSX included). Rebuilt quietly in the background when a session starts. |
| 🔗 **Memory linked to code** | A note that mentions `src/lib/db.ts` or `` `createInvoice` `` is tied to that code: `mind graph explain` (or Claude's `graph_explain` tool) on a function also lists the approved notes written about it. |
| ✋ **You approve every memory** | keepsake only *proposes* memories, quoting your own words, and saves one only after you click **Save**. Notes Claude writes on its own wait for your approval before keepsake shows them. Text injected by a web page or a pasted document cannot save a memory. |
| 🔒 **Local, for real** | No account, no cloud storage, no telemetry. Search by meaning runs on a local Ollama model; without one, keepsake searches by keywords. |
| 🪶 **Zero dependencies** | Standard-library Python 3.9+, nothing to pip install. Wizard installers for macOS and Windows (unsigned), and a plugin install anywhere. |

<p align="center"><img src="docs/assets/divider.svg" width="100%" alt=""></p>

## 🚀 See it

<p align="center"><img src="docs/assets/terminal.svg" width="92%" alt="mind graph path and mind graph explain in a terminal"></p>

Ask how two parts of your code are connected (real output on keepsake's own code; line numbers drift as it changes):

```text
$ mind graph path recall_hook check_cited
recall_hook (mindex.py:792) -[calls EXTRACTED]-> missing_cited (mind.py:1851)
missing_cited (mind.py:1851) -[calls EXTRACTED]-> check_cited (mind.py:1668)
2 hops; weakest: EXTRACTED
```

Who calls a function, what it calls, what imports its file, and which memory notes talk about it:

```text
$ mind graph explain recall_hook
function recall_hook  mindex.py:792
  community 12 (hub recall_hook)
  callers (31): …   (trimmed)
```

Claude gets the same answers through MCP tools (`graph_explain`, `graph_path`, `graph_report`) without running a
command. And when a prompt touches something you decided weeks ago, a pointer to that note shows up on its own.

## 🔁 How it works

```mermaid
flowchart LR
    P([💬 your prompt]):::you --> R{{🔎 recall}}:::mem
    N[(🧠 memory notes)]:::mem --> R
    R -->|only when a note fits| C([🤖 Claude]):::claude
    S([▶️ session start]):::you --> G[[🗺️ code map build]]:::code
    G --> M[(📦 graph of your code)]:::code
    M -->|explain · path · report| C
    N <-.->|notes linked to code| M
    E([⏹️ session end]):::you -.->|proposes from your own words| I[/📥 inbox/]:::mem
    I -->|you click Save| N
    classDef you fill:#0e7490,stroke:#22d3ee,color:#ecfeff
    classDef mem fill:#4c1d95,stroke:#a78bfa,color:#f5f3ff
    classDef code fill:#831843,stroke:#f472b6,color:#fdf2f8
    classDef claude fill:#1e1b4b,stroke:#818cf8,color:#eef2ff
```

<p align="center"><img src="docs/assets/divider.svg" width="100%" alt=""></p>

## 📊 Numbers, not adjectives

- **Code map:** compared with [Graphify](https://github.com/Graphify-Labs/graphify) (code-only mode) on the same files,
  keepsake finds 99%+ of the definitions and imports and 97–99.7% of the calls (keepsake's own Python: 99.3% / 100% /
  99.7%; a Next.js app: 99.9% / 99.9% / 99.0%, and every JSX render; a Python project never used during development:
  99.5% / 99.8% / 96.7%).
- **Speed:** keepsake's own 80-file repo maps in under a second on the developer's Mac; a rebuild with no changes takes
  about 0.03 s; a lookup about 2 ms.
- **Recall:** on a synthetic 187-question benchmark (read it as optimistic), search by meaning points to the right note
  for 86% of answerable questions, and 35% of the notes it shows are off-target; Claude Code's own MEMORY.md index lists
  the right note for 70%. On the public LongMemEval_S set, keyword search alone ranks the right session in its top 5
  for 97% of questions (top 1: 88%). Details under [Benchmark](#benchmark).
- **Tested:** every pull request and push to main runs the test suites on Ubuntu, macOS and Windows, with Python 3.9
  and 3.12.

<p align="center"><img src="docs/assets/divider.svg" width="100%" alt=""></p>

## 🆚 Why not just CLAUDE.md?

| | CLAUDE.md (you write it) | Claude Code auto memory (MEMORY.md) | **keepsake** (runs alongside both) |
|---|:-:|:-:|:-:|
| Remembers across sessions | ✍️ by hand | ✅ Claude saves notes on its own | ✅ proposes, you approve |
| What loads | the whole file, every session | the first 200 lines / 25 KB of the index, every session | a short project card at start, then at most 2 one-line pointers per prompt, only when one fits |
| Flags notes whose files are gone | ❌ | ❌ | ✅ |
| Map of your code | ❌ | ❌ | ✅ Python, TS, JS |
| Notes linked to the code they mention | ❌ | ❌ | ✅ |
| Plain markdown you can edit | ✅ | ✅ | ✅ (and an optional Obsidian vault) |

<p align="center"><img src="docs/assets/divider.svg" width="100%" alt=""></p>

## ⚡ Quick start

<div align="center">

### 🎁 Your first 5 minutes

</div>

| Step | Do this | You'll see |
|:-:|---|---|
| **1** | Download the macOS `.pkg` or Windows `.exe` from this repository's **Releases** page and run it (see [Install](#install)), **or** add the plugin: `claude plugin marketplace add <owner>/keepsake` then `claude plugin install keepsake@keepsake` | keepsake in Claude Code's plugin list |
| **2** | Answer the short setup wizard (the installer runs it; after a plugin install run `python3 -I <the plugin's folder>/mind.py init`) | your name, your project folders, optional Ollama |
| **3** | Restart Claude Code and just work | nothing extra to learn: keepsake stays quiet until a note fits |
| **4** | When proposals are waiting (keepsake tells Claude at session start; `/keepsake:status` counts them), open `/keepsake:serve` (or `/keepsake:inbox`, then type `memory accept N`) | your own words, quoted. **Save** what's worth keeping |
| **5** | *Optional:* `ollama pull embeddinggemma` | then run `mind init --force` (or add `"embed_model": "embeddinggemma"` to `config.json`): recall by meaning, not just keywords |

## ❓ Questions people ask

<details>
<summary><b>Does it send my notes or code anywhere?</b></summary>

Your notes, the search index and code maps stay in files on your computer, and recall runs locally. One thing
leaves it: when a session is compacted or ends, keepsake drafts memory proposals with a headless `claude -p` call
(your own Claude Code login) that reads that session's typed messages and Claude's text replies, never tool
output. Turn it off with `"capture": false` in `config.json`. Details under [Privacy](#privacy).
</details>

<details>
<summary><b>Will it stuff my context with junk?</b></summary>

No. Each session starts with a short project card. After that, when no note clearly fits a prompt, keepsake adds
nothing; when one does, Claude gets at most two one-line pointers (by default), sometimes with a short `code:` line or
a ⚠ warning under them.
</details>

<details>
<summary><b>Do I need a GPU, Ollama or an account?</b></summary>

None of them. Keyword recall works out of the box. Ollama (free, local) adds recall by meaning if you want it.
</details>

<details>
<summary><b>Can I read and fix what it remembers?</b></summary>

Yes: every memory is a plain markdown file. Edit it in any editor, or browse them all in Obsidian. `mind forget` moves a
note to a 30-day trash, and `mind serve` opens a review page in English or Arabic.
</details>

<details>
<summary><b>Does it work with Cursor, Codex or Gemini CLI?</b></summary>

They can read your memory and code maps through keepsake's read-only MCP server, and `mind export agents-md` writes
your standing rules for any agent that reads `AGENTS.md`. See [Other agents](#other-agents-codex-cursor-gemini-cli-).
</details>

<details>
<summary><b>How do I remove it?</b></summary>

Uninstall the plugin (or use the installer's uninstaller). Uninstalling never deletes your memory notes, your vault or
a backup repository; `mind uninstall --purge` removes only keepsake's own files. See [Uninstall](#uninstall).
</details>

<p align="center"><img src="docs/assets/divider.svg" width="100%" alt=""></p>

<div align="center">

### 💜 Come build it with us

keepsake is young and open. Try it, tell us what Claude should remember better, and send ideas or fixes:
see [CONTRIBUTING.md](CONTRIBUTING.md). If it saves you from re-explaining your project, a ⭐ helps others find it.

<sub>Parts of the code map (communities and the report's scoring) are adapted from Graphify (Apache-2.0 / MIT); see `NOTICE`.</sub>

</div>

---

<sub>📖 The full manual follows: install options, commands, recall modes, privacy and benchmarks.</sub>

# 📖 Manual

## Install

**Install with the wizard (Windows, macOS).** Download `keepsake-setup-<version>.exe` (Windows) or `keepsake-<version>.pkg` (macOS) from this repository's **Releases** page. Close Claude Code, run the installer, answer the few questions (your name,
the pronoun keepsake uses for you, project folders, an optional Obsidian vault, optional Ollama), then restart
Claude Code and open a new terminal.

- Windows (`keepsake-setup-<version>.exe`): per-user, no administrator rights. It is unsigned, so SmartScreen shows
  "Windows protected your PC": click **More info → Run anyway**. It brings a private Python 3 and puts it on your PATH only when your own `python3` is missing or cannot run keepsake.
- macOS (`keepsake-<version>.pkg`): it is unsigned, so right-click (Control-click) the .pkg → **Open → Open**. It needs
  Python 3.9 or newer (Apple's command-line tools, Homebrew or python.org). What setup did is in
  `~/Library/Logs/keepsake-install.log`.

Both wizards also install the **keepsake desktop app** (a window and a tray / menu-bar icon to review and approve
what waits): macOS `/Applications/keepsake.app`, opened once hidden in the menu bar after setup (the .pkg's files
get no quarantine flag, so it opens without a second Gatekeeper question; it is ad-hoc signed, not notarised);
Windows `%LOCALAPPDATA%\Programs\keepsake\app\keepsake.exe` with a Start menu entry, started at the end of the
wizard (it needs Microsoft Edge WebView2, part of Windows 11 and nearly every Windows 10: when it is missing the
report says where to get it). The app starts at login (switch it off in its Settings); uninstalling turns that off.
**Linux:** the app is a separate `keepsake_<version>_amd64.deb` (Debian/Ubuntu): install the plugin first, then
`sudo apt install ./keepsake_<version>_amd64.deb`; see `installer/linux/README.md`.

If the `claude` command was not found during setup, the installer prints the two commands to run later:

```
claude plugin marketplace add <the folder the installer named>
claude plugin install keepsake@keepsake
```

**By hand (any system with Python 3.9+ as `python3`).** Every hook runs `python3`. On Windows the python.org
installer gives `py -3` and `python`, not always `python3` (and the Microsoft Store `python3` alias only opens the
Store), so make sure a real `python3` is on your PATH; the Windows installer brings one when yours is missing.

1. `claude plugin marketplace add <keepsake repository or folder>`, then `claude plugin install keepsake@keepsake`.
2. In a terminal: `mind init` (a short wizard; installers pass flags and `--yes` instead).
3. Optional, for recall by meaning: install [Ollama](https://ollama.com/download), run `ollama pull embeddinggemma`,
   and add `"embed_model": "embeddinggemma"` to keepsake's `config.json` (or run `mind init --force` again).
   Without it, recall works on keywords only (see below).

If you used keepsake before through hooks in `~/.claude/settings.json` (not as a plugin), run
`mind init --adopt-plugin` in your own terminal once the plugin is enabled: a hook listed in both places runs twice,
and this removes only keepsake's old hooks from the settings, after a backup (`--dry-run` shows the change first).

## The desktop app

A window and a tray / menu-bar icon for what waits for you: rules to approve, inbox suggestions, recent changes, all
your notes, settings and health. The icon shows how many rules and suggestions wait; it never shows a note's text.
The app is a front end: every read and change goes through keepsake itself (`mind app`), so the plugin must be
installed first.

**First run on each system**

- **macOS:** the `.pkg` puts `keepsake.app` in `/Applications` and opens it once, hidden, in the menu bar. The .pkg
  itself is unsigned, so open it the first time with right-click (Control-click) → **Open → Open**; the app inside it
  then opens without a second Gatekeeper question. The app is only ad-hoc signed (no developer identity, not
  notarised). If macOS still says it "cannot be opened", right-click `keepsake.app` in Applications → **Open → Open**
  once.
- **Windows:** the setup wizard (`keepsake-setup-<version>.exe`) installs it and starts it in the tray at the end.
  The wizard is unsigned: at "Windows protected your PC" click **More info → Run anyway**. Later, start it from the
  Start menu (**keepsake**). It needs Microsoft Edge WebView2 (the wizard's report says where to get it if missing).
- **Linux (Debian/Ubuntu):** install the plugin first, then `sudo apt install ./keepsake_<version>_amd64.deb`. Start
  it from your applications menu, or run `keepsake`. Approving rules asks for your own password through polkit.

On its first run the app turns on **Start keepsake when you log in** (it then starts hidden, with the count); switch
it off in Settings. Closing the window hides it; **Quit** is in the tray / menu-bar menu.

**Using it**

- Sections: **Rules**, **Changed** (shown once your keepsake has the "what changed" list), **Inbox**, **All notes**,
  **Settings**. `Cmd/Ctrl+1` … `5` switch sections, `Cmd/Ctrl+F` searches, `Space` ticks the focused row's box,
  `Cmd/Ctrl+Enter` runs the main action of what you picked, `Esc` closes the open card.
- Approving rules, keeping inbox suggestions and editing a rule ask **Touch ID** on a Mac (your Mac password after
  failed touches), **Windows Hello** on Windows, and your **password** (polkit) on Linux. The prompt says how many
  and names the first ones (Linux shows a fixed message instead: read the rules in the app first). Without any of
  these, keepsake shows its own approval dialog.
- Putting a rule in the trash, dropping a suggestion, undoing a change, editing a fact, deleting a note and health
  fixes ask "Are you sure?" in a card inside the window. Trashed notes stay in keepsake's trash for 30 days.
- Making fewer note types wait (Settings, "What waits") asks Touch ID / Windows Hello / your password too, naming
  the types that stop waiting; making more types wait needs no prompt. If the setting changed elsewhere while the
  window showed it, nothing changes and the window says so: look again.
- A suggestion that changed after you pressed Keep is not saved: the inbox is read again and the card says "This
  suggestion changed while it was open, so nothing was done with it. Read it again first." A note that changed
  before you approved, trashed, undid or saved it is handled the same way: the message shows on the card, next to
  its buttons.
- The editor starts from the note's (or suggestion's) own text, also when the window shows some characters as codes
  (`<U+…>`). Only a note keepsake cannot read as UTF-8 (or an older keepsake) cannot be edited in the app: edit it in a
  text editor.
- Started from a Claude Code terminal, the app shows counts only and makes no change: open it on its own.
- Language (English or عربي; Arabic mirrors the whole window), notifications for new rules and start at login are in
  **Settings**.

**Where Settings shows keepsake.** **Settings → Where keepsake is** shows the keepsake version and the exact
`mind.py` and Python the app runs. When it finds none, it lists the places it looked (Claude Code's
`installed_plugins.json`, the installers' folders, the last pair that worked): install the plugin, then press
**Look again**. Settings also shows the local search model (Ollama) and **Health**, with a **Fix** button where
keepsake has one. The Health summary is the app's own sentence; keepsake's detail lines are in English (in
Arabic they are shown under "Technical details").

If the app says "keepsake does not show notes inside Claude Code", you started it from a Claude Code terminal: open
it on its own (Applications, Start menu or your applications menu). If it says "This keepsake is older than the app",
update the plugin.

## How recall works, with or without Ollama

keepsake searches your notes by keywords on your own machine, and also by meaning when a local Ollama embedding
model is set up. Keyword-only recall is a supported mode, not a broken one: it has its own injection gate, calibrated
on your own past prompts from other projects (only the resulting per-note thresholds are stored, never the prompts),
so a note is pointed to only when a prompt matches it clearly better than everyday prompts do, and at most two notes
per prompt. A path under your home folder in a prompt is searched as `~/...`, so a pasted path does not pull in notes
just because your user name is in it; the prompt itself is never changed. `mind index` (run in the background at
session start) keeps that calibration fresh. `mind status` says
which mode is running:

- `recall: meaning + keywords (Ollama, <model>)`
- `recall: keywords only (no embedding model configured; ...)` — your choice; nothing to fix
- `recall: keywords only right now — Ollama is configured but not reachable (...)` — start Ollama (`ollama serve`)
- `recall: keywords only right now — Ollama is configured but not installed; ...` — install it as the line says
- `recall: keywords only right now — Ollama is running but <model> is not pulled (...)` — run `ollama pull <model>`
- `recall: keywords only right now — no embeddings in the index yet (...)` — run `mind index` (it also runs by itself
  at session start)

Measured on the developer's own test questions (written from the notes, so optimistic): keyword-only found the right
note for 17 of 25 test questions against 23 of 25 with meaning search, made no off-topic injections, pointed to a note
on about 4–5 in 10 real prompts, and added about 55–75 ms per prompt. One reviewer judged the notes it injected on 99
real prompts: about 4 in 10 useful, a third harmless, and about 1 in 5 wrong (meaning search: half useful, 1 in 10
wrong). Meaning search is more precise; keyword-only is a sound default when Ollama is not an option.

**Notes from another project (meaning search).** Inside a project, another project's note is shown only when the
prompt matches it clearly (its own bar + 0.20). Outside every project (your home folder), a project's note is shown
only when the prompt names that project or matches the note clearly (its bar + 0.05). Until 2026-12-03 the inside bar
was + 0.10 and, outside, a project's note also passed when another note of the same project ranked in the top 10;
judged on 14 days of the developer's real prompts, the stricter rules cut the wrong notes from 16 to 10 with no useful
note lost, and on a separate blind check from 12 to 4 for one useful note lost. To get the old behaviour back, set
`"recall": {"outside_sibling_top": 10, "other_project_margin": 0.10}` in the config file.

**Checking the files a note cites (on by default).** A note can name a file that has since been deleted or changed.
keepsake adds a short warning next to a note it shows (the recall pointer, `mind recall`, `mind brief`, the MCP
server) when a file it cites is gone: `⚠ cites `src/x.ts`, now missing — check before relying on it`. The note is
still shown. For a standing rule (a feedback or user note) the warning is plain information: `⚠ cited file `src/x.ts` no longer exists`. keepsake only looks at the file's date and existence, never its content, and gives up after 10 ms per
prompt. This is the setting `"recall": {"verify_at_read": "missing"}` (the default). Set `"changed"` in the config
file to also warn when a cited file was modified after the note was last verified (or written), or `"off"` to keep
only the plainer "mentions a missing path" mark. A cited file you moved to another drive and recorded with
`mind offload add` is not called missing: `ℹ cites `~/Movies/X`, offloaded to `/Volumes/SSD` — `mind offload where` has
it` (`(not attached)` when that drive is unplugged; a ⚠ warning when the drive is attached but the copy is gone). `mind doctor` lists, per note,
the cited paths that are gone, by the same rule.

## Uninstall

- Windows: **Settings → Apps → Installed apps → keepsake → Uninstall** (Add or remove programs). It turns the app's
  start at login off and closes it, then a dialog asks whether to delete keepsake's data files; Cancel (the default)
  keeps them.
- macOS: in Terminal, as yourself: `sh "/Library/Application Support/keepsake/uninstall.sh"` (it also turns the app's
  start at login off and quits it), then the `sudo` command it prints (it removes the program folder and
  `/Applications/keepsake.app` and runs `pkgutil --forget` for `io.github.keepsake.pkg` and `io.github.keepsake.app.pkg`).
- Linux app: `keepsake --disable-autostart`, then `sudo apt remove keepsake`.
- By hand: `claude plugin uninstall keepsake@keepsake`; then, in your own terminal, `mind uninstall --purge` if you also
  want keepsake's data files gone (they include the code graphs).

Uninstalling never deletes your memory notes, your vault or a backup repository.

## Commands

The keepsake desktop app, once installed, is the easy way to look after your memory: approve the rules that wait
(Touch ID, Windows Hello or your password), undo facts that changed by themselves, decide on the inbox, and browse,
search, edit or delete notes, in one window with a count in the menu bar or tray. It does all of that through
`mind app`, a JSON interface Claude is not allowed to use for changes (see `THREAT-MODEL.md`, "The desktop app"). The
commands below stay: Claude's hooks use them, and you can keep using the terminal and the review page.

Run these in a terminal, or ask Claude to run the read-only ones.

| Command | What it does |
|---|---|
| `mind recall <question>` | the memory notes that best answer a question |
| `mind search <terms>` | exact-text search across memory |
| `mind conflicts` | notes that look contradictory, with the reason (nothing is changed; fix through the inbox) |
| `mind timeline [project]` | decisions by date, newest first (`--since 2026-11-01`) |
| `mind mcp` | let other AI agents read your memory, read-only (see below) |
| `mind graph build [PROJECT]` | build or refresh a project's code graph (see "Code graph" below); `--path DIR` for any folder, `--full` to parse everything again |
| `mind graph explain NAME` | where a function, class or file is defined, what calls it and what it calls, what imports it, and the memory notes that mention it (`-p PROJECT` from outside the project) |
| `mind graph path A B` / `mind graph report PROJECT` | how two definitions connect; a project overview (most connected code, groups, import cycles) |
| `mind graph status` / `mind graph forget PROJECT` | every code graph's size and age; delete one |
| `mind export agents-md` | your standing rules as a block for an `AGENTS.md` file (see below) |
| `mind offload add ORIG DEST` | record that files moved to another drive (DEST is the copy); memory then calls them offloaded, not missing, and Claude is told where they went when you name their path (or a distinctive name such as `my_site-2`), once per session. `--copy` records a backup copy (the original stays); `--tar-root DIR` names the folder an archive was made from. Also `list`, `where PATH`, `check`, `remove ORIG` (after you restore) |
| `mind inbox` | list proposed memories (you accept or reject them yourself) |
| `mind waiting` | notes that wait for your approval, numbered: rules Claude wrote by itself, and any note keepsake could not accept by itself (each says why) |
| `mind changes [--days N]` | facts and links about your projects that changed without your OK in the last 7 days (they went live at once), numbered |
| `mind changes undo N [N ...]` | put a change back, in your own terminal (asks in a short dialog that names the change's id, date and project); N is the number from the `mind changes` list you last ran in your own terminal, within the hour (a list Claude runs never counts), and the undo is refused if that change moved on since; the text it had goes to the trash for 30 days, and later changes to that note wait for you |
| `mind approval` | which notes wait for your OK; `mind approval everything` (the old way: every note waits) or `mind approval rules` (the default), in your own terminal; while an approval dialog is open it waits for it |
| `mind approve N [N ...]` | approve waiting note N, in your own terminal (asks in a dialog); several numbers (up to 10) share one scrolling dialog |
| `mind rebaseline` | only if keepsake says its approval ledger is lost or damaged: rebuild it from its copy (notes waiting for you stay waiting), or with no copy approve every current note (asks in a dialog that names the recently changed ones) |
| `mind tools list` | your in-house tools that keepsake tells every session about, and which wait for your approval (see below) |
| `mind tools add NAME --summary S --use U` | register a tool you built (`--status beta`, `--repo PATH`); `update` and `remove` too |
| `mind tools approve NAME` | approve a tool, in your own terminal (asks in a dialog that shows its exact text) |
| `mind serve [--lang en\|ar]` | a local review page in English or Arabic (switch with the EN / عربي buttons on the page): proposed memories, all notes, activity |
| `mind status` | the recall mode (meaning + keywords, or keywords only), what is paused or muted, the inbox, health |
| `mind pause [--for 2h]` / `mind resume` | switch memory off for sensitive work (`mind pause --all` also stops other agents reading it through `mind mcp`) |
| `mind why <receipt>` | which notes a pointer came from, and why |
| `mind misses [--days N]` | notes a session needed that keepsake withheld (waiting for approval) or did not show (Claude opened them by hand) |
| `mind mute <note>` / `mind unmute <note>` | never point to a note (it stays in memory) |
| `mind forget <note>` | delete a note (asks in a dialog; kept in a 30-day trash) |
| `mind doctor` | health check: secrets, broken notes, index state |
| `mind index` | refresh the search index and the keyword gate's calibration (runs by itself at session start); exits 1 when the refresh was refused or failed, 0 when another run is already in progress |
| `mind config --show` | every setting and where it came from |
| `mind config --auto-memory-off follow\|ignore` | what keepsake does when Claude Code's auto memory is off (see below); in your own terminal |
| `mind init` | first-run setup (or `--force` to redo it) |

In Claude Code: `/keepsake:status`, `/keepsake:recall <question>`, `/keepsake:inbox`, `/keepsake:serve`.

The review page speaks English or Arabic. It remembers the language you last picked with its EN / عربي switch (in this
browser), and otherwise follows your browser's languages, then English. To fix one language, start it with
`mind serve --lang en` (or `ar`), or set `"ui_language": "en"` (or `"ar"`) in `config.json`; both win over the switch
when the page loads.

**When Claude Code's auto memory is off.** Claude Code's auto memory can be turned off (`"autoMemoryEnabled": false`
in a settings file, the `/memory` toggle, or `CLAUDE_CODE_DISABLE_AUTO_MEMORY=1`). `mind init` asks once what keepsake
should do then, and stores the answer as `"auto_memory_off"` in `config.json` (`--auto-memory-off follow|ignore` on
the command line; `--yes` without it, or no answer yet, means `follow`; change it later with
`mind config --auto-memory-off ...`, in your own terminal, once `mind init` has written `config.json`; both refuse to set it from Claude Code):

- `follow`: where auto memory is off, keepsake adds no memory notes to your prompts or to subagents, proposes no new
  ones, logs no misses, and its MCP server returns no notes ("Claude Code's auto memory is off here; keepsake follows
  it"). The session start says so once, and its project card shows the handoff but no memory notes. Commands you type yourself (`mind recall`, `mind search`, `mind serve`, ...)
  still work.
- `ignore`: keepsake keeps working as if auto memory were on.

keepsake reads the switch from `CLAUDE_CODE_DISABLE_AUTO_MEMORY` (`1` = off everywhere, `0` = forced on, other values
ignored), managed settings (`managed-settings.json` and `managed-settings.d/`), your user settings (`CLAUDE_CONFIG_DIR`
or `~/.claude`) and, to turn it off for one project, that project's own `.claude/settings.json` or
`.claude/settings.local.json` (in the repository's top folder or below it; outside a repository only in the folder you
started Claude Code in). A project file that sets `true` is ignored: a repository can switch keepsake off, never
on. `mind status` and `mind doctor` end with a line that names the state. Limits: settings passed with
`claude --settings`, MDM profiles, the Windows registry and server-managed settings are not read.

`autoMemoryDirectory` (one memory folder for every project) is read from managed and user settings only, never from a
project's own settings file (a downloaded repository could point keepsake at notes it ships). A note in that folder
whose frontmatter has `metadata: project: <name>` belongs to that project; without it, it is global. Notes keepsake
saves there for a project get that line.

**When a fact changes:** accepting a correction adds a dated line under the note's `## History`. From then on the
memory pointers Claude sees, `mind recall`, `mind brief`, other agents (the MCP server) and the AGENTS.md export show the
new fact, marked "(updated DATE; was: …)". These still show the old wording, because they show the file as it is: the
note file itself (it is not rewritten), the `MEMORY.md` index that Claude Code loads at session start, the vault pages,
the review page (`mind serve`), and the existing notes `mind capture` compares new proposals with. `mind conflicts`
lists notes that may still disagree.

**Deciding on proposed memories:** type `memory accept N` or `memory reject N` as your whole message in Claude Code,
then click **Save** in the dialog that shows the claim, your own words it came from, and the note it goes to.

**Only rules wait for you.** Notes that tell Claude how to behave or who you are (type `feedback` or `user`) wait for
your OK. Facts and links about your projects (type `project` or `reference`) go live at once: `mind changes` and the
review page's "Changed by itself this week" list them, and **Undo** puts any one back (a short dialog; the text it had
goes to the trash for 30 days, and later changes to that note wait for you). For 7 days such a note carries the tag
`changed by Claude, not checked by the user` wherever keepsake injects it. keepsake reads the type only from the note's
own frontmatter, strictly: a missing, unclear or doubled type, a rule turned into a fact, a note that reads like an
instruction to an AI, has a secret-looking line or hidden characters, is a link, is longer than 64 KB, or whose earlier
version keepsake has no copy of, waits for you as before. keepsake keeps a copy of every version it recorded in
`state/copies/` (that is what Undo puts back). To have every note wait, as before, run `mind approval everything` in
your own terminal. The setting lives in the approval ledger, not in `config.json`.

**Notes Claude writes by itself.** Claude Code's auto-memory lets Claude write notes straight into the memory folders,
without your Save. keepsake keeps a fingerprint (a sha256 hash; no note text) of every note you approved in
`state/approved.json`. The first time keepsake runs (`mind init`, or the first session start), every note already there
counts as approved, once. After that, a note that is new or was changed outside keepsake and is not a fact or link
keepsake can accept by itself (above) **waits for your approval**:
keepsake does not put it into Claude's context, the subagents' rules, other agents (MCP) or the AGENTS.md export. When
such a note is what a prompt needed, Claude gets one line instead (once per session, in the main conversation only): `[waiting for approval] <file
name> — ... its text is not shown. Ask the user before acting on this topic`, with only the file name (or "a note" when
the name is unusual), never its text; `mind why` on that receipt says so. The file itself is not touched. `mind recall`, `mind search` and `mind brief` still show it, marked "waiting for your
approval"; `mind waiting` lists them, and `mind status`, `mind doctor` and the session-start line count them. Approve one
on the review page (`mind serve`), by typing `memory approve N` as your whole message, or with `mind approve N` in your
own terminal; each asks in a dialog (button **Approve**) that shows the note. To approve several at once, tick them
on the review page and click **Approve selected**, or give `mind approve` several numbers: one scrolling dialog shows
every change in full (up to 10 notes), and Approve unlocks when you reach the end (on Linux the group dialog needs
python3-tk; without it, approve the notes one at a time). Characters outside a small set (Latin, Greek, Cyrillic,
Hebrew, Arabic, common punctuation, common CJK) show as `<U+...>` codes in that dialog, and if a line is still too wide
for it, the dialog does not open: approve those notes one at a time. A note that looks like an
instruction to an AI, has a secret-looking line or hidden characters, or is too long is approved on its own. keepsake's own changes (Save, an edit on the
review page, undo, restore, `mind verify`, sync's YAML fixes) keep an approved note approved and never approve a waiting
one. To keep injecting such notes with a label instead, set `"hold_unapproved": false` in `config.json`. Limit: Claude
Code itself still loads each memory folder's `MEMORY.md` index at session start, so Claude may see a waiting note's
title line there; keepsake only controls what it adds itself. If `approved.json` is deleted, damaged or from a newer
keepsake, it is never silently rebuilt: keepsake keeps holding from its last good copy (`approved.json.bak`), or, with no
usable copy, marks every note it injects as not approved, until you fix it: look through your notes (`mind waiting`, the
review page), then run `mind rebaseline` in your own terminal. This is a
guard against notes written by Claude's memory instructions, not a security boundary: a program running as you can still
change these files.

**Your own tools.** If you build tools for your agents (a command-line tool, a skill, an MCP server), register them so
every Claude Code session and every subagent knows they exist: `mind tools add my-tool --summary "when to use it"
--use "how to call it"`. keepsake keeps them in `tools.json` in its data folder. A new or changed entry **waits for your
approval** and is never shown to Claude until you run `mind tools approve my-tool` in your own terminal and click
**Approve** in the dialog, which shows the exact text. After that, each new session and subagent gets a short
"tools available" block (at most 1,500 characters) listing your approved `ready` tools; `beta` tools join only with
`"tools_show_beta": true` in `config.json`, and `retired` ones never. Changing an entry, with the command or by hand,
makes it wait again; `mind tools remove` needs no approval. `mind status` counts them, `mind pause` silences the block,
and other agents can list them through the MCP server's `tools` tool. Text that looks like an injected instruction or
holds invisible characters is refused. An approval needs both the hash of the entry's text in `tools.json` and the record your dialog writes to
`state/tools-approvals.jsonl`; an entry marked approved without that record (a hand-edited file) is never sent, and
`mind status` and `mind doctor` call it "approved outside the dialog". Anything that can run Python as you could still
write both files. Like the notes above, this guards against Claude
writing the file by itself (keepsake's guard also blocks the usual commands that copy, download or unpack files into its
data folder); it is not a security boundary: a script running as you can still write these files.

## Code graph

keepsake can also keep a map of a project's code: its functions, classes, methods and files, what imports what, and
what calls what (Python, TypeScript and JavaScript). It is built on your computer from the files in your project
folders and never sent anywhere.

- **When it is built.** At each session start, keepsake parses the project the session runs in, locally and in the
  background (the session does not wait for it). Only that project; it re-reads only the files that changed, or every
  file when one was added, removed or renamed.
  `mind graph build` does the same by hand. To stop the automatic build, add `"graph": {"auto_build": false}` to
  `config.json`; `mind config --show` shows the setting.
- **What it reads.** Only `.py`, `.ts`, `.tsx`, `.js`, `.jsx`, `.mjs`, `.cjs` (and `.mts`, `.cts`) files and
  `tsconfig`/`jsconfig` files, inside the project folder. It never runs any of the project's code or git, never
  follows links out of the folder, and skips `node_modules`, build output, virtual environments, secret-looking files,
  what `.gitignore` excludes and other checkouts inside the folder (such as agent worktrees). Very large or generated
  files are skipped, and a very large project is built in part (`mind graph status` says so).
- **What it keeps.** Names, file paths and line numbers, never comments or text from your code, in keepsake's own
  folder (`graphs/`), not in your project. `mind graph forget PROJECT` deletes a project's graph.
- **What Claude sees.** At session start, one line saying the project has a code graph. Claude can ask
  `mind graph explain NAME`, or use the `graph_explain`, `graph_path` and `graph_report` tools (below). When a memory
  note keepsake recalls names a code file of the project, one short `code:` line under it says what that file defines
  and what imports it (`"recall": {"code_line": false}` turns that off). Names and paths are cleaned before Claude
  sees them: anything but letters, digits and `_ . / @ ( ) [ ] + - $ #` is replaced.
- **Notes and code.** Each build notes which of the project's approved memory notes cite its files or name its
  functions in backticks; `mind graph explain` lists them. A note waiting for your approval is named only by its file
  name.

## Other agents (Codex, Cursor, Gemini CLI, ...)

**Read your memory from another agent.** `mind mcp` is a small MCP server that other agents start for themselves. It
has nine tools, and none of them can change anything: `recall` (the notes that best answer a question), `search`
(exact words), `brief` (one project's notes, handoff and recent commits), `conflicts` (notes that look contradictory),
`timeline` (decisions by date), `tools` (the in-house tools you approved), and `graph_explain`, `graph_path` and
`graph_report` (a project's code graph, by project name; see "Code graph"). Every note is also a resource the agent can attach (`keepsake://note/global/<name>`
or `keepsake://note/<project>/<name>`), and there are three prompts: `catchup <project>` (what changed in the last two
weeks), `brief <project>` and `rules` (your standing rules). Run `mind mcp --config` to see the exact
command for your computer, then register it, for example:

- Claude Code with the keepsake plugin: nothing to do. The plugin starts this server in every session (it shows as
  `plugin:keepsake:keepsake` in `claude mcp list`; if you added `keepsake` by hand before, remove that copy with
  `claude mcp remove -s user keepsake`, or you get every tool twice). Without the plugin:
  `claude mcp add -s user keepsake -- /usr/bin/python3 -I /path/to/mind.py mcp`
- Codex CLI: `codex mcp add keepsake -- /usr/bin/python3 -I /path/to/mind.py mcp`, or in `~/.codex/config.toml`:

  ```toml
  [mcp_servers.keepsake]
  command = "/usr/bin/python3"
  args = ["-I", "/path/to/mind.py", "mcp"]
  ```
- Cursor, in `~/.cursor/mcp.json`:

  ```json
  {"mcpServers": {"keepsake": {"type": "stdio", "command": "/usr/bin/python3", "args": ["-I", "/path/to/mind.py", "mcp"]}}}
  ```

Use the paths `mind mcp --config` prints, and run it again after keepsake updates (the plugin's folder can move).

**Read-only, and what that means.** The server opens the search index read-only, writes no logs, receipts or other
files, and checks every file, process and network action of its own code while a tool runs: anything that would write
stops that tool call with an error. Muted notes are never returned, a line that looks like a password or key is withheld, a
file that is a link to somewhere else (a symbolic or hard link, for example a project's HANDOFF.md pointing at a key
file) is never read, the inside of a pasted private key is never returned (a key block starts at a line that is only its `-----BEGIN … PRIVATE KEY-----` marker, also when pasted as a list item or quote, and ends at its END line or after 100 lines), and
every result is marked as data from memory, not instructions. It is not a sandbox: it protects your memory from keepsake's own code paths and from requests an
agent sends, not from other programs on your computer. Only `git log` (for recent commits, with signature checks
and other repository-configured programs switched off) and the local Ollama model (for recall by meaning) are reached
outside the process.

**Give agents that read AGENTS.md your standing rules.** `mind export agents-md` prints your rules (your feedback
notes, one line each; add `--project NAME` for a project's own rules too). `mind export agents-md --out AGENTS.md`
writes them into the file inside a marked block and replaces only that block next time; the rest of the file stays as
you wrote it. Muted notes, notes with obvious injected-instruction patterns (a best-effort filter, not a guarantee) and
notes whose name or description is not plain text are left out, and a note that looks like it
holds a password or key stops the export (fix the note first). If the file is in a git repository, keepsake reminds
you that the block will be shared with whoever can read that repository.

## Privacy

- Notes, the search index, the inbox, code graphs and logs stay on your computer. Recall by meaning uses a local
  Ollama model.
- One exception: proposed memories are drafted by a headless `claude -p` call, through your own Claude Code login,
  when a session is compacted or ends. It reads that session's typed messages and Claude's text replies (never tool
  output), and uses your Claude usage like any other prompt. Set `"capture": false` in `config.json` to turn it off.
- Proposed memories come only from text you typed yourself (never tool output, pasted documents or web pages), and
  each must quote your own words.
- Logs record which notes were used and their scores, never your prompts.
- Code graphs are built from your project folders on your computer (in the background at session start, for the
  session's project) and stay in keepsake's folder; nothing from your code is sent anywhere by keepsake.
- keepsake's own files live in `~/.claude/keepsake` (Windows `%USERPROFILE%\.claude\keepsake`); memory notes live in
  Claude Code's memory folders (`~/.claude/projects/*/memory/`).

## What it guarantees, honestly

The Save dialog and the typed decision stop forged or injected input: a web page, a pasted document or a model
following injected instructions cannot save a memory. They do not stop a program that deliberately runs code on
your computer: anything with file or shell access can edit files. keepsake's Bash guard, which blocks the obvious
ways to invoke a decision from Claude Code, is a tripwire and not a security boundary.

## Benchmark

`bench/` (in the repository; not part of the installed plugin) is a reproducible benchmark with no private data and no
model in the scoring: 187 questions written from a fact sheet only (answerable, stale, on-topic with no answer,
off-domain; 11 in Arabic) over a synthetic 160-note corpus, run through the same recall hook on a temporary home
folder. `python3 -I bench/run.py [--mode hybrid]` reports hit rate, wrong-note share, abstention, tokens per prompt,
stale correctness, `conflicts` precision and recall and latency, each with its count and 95% interval, next to
no-memory and `MEMORY.md` baselines. `python3 -I bench/longmemeval.py [--limit N]` scores the public LongMemEval_S set
(downloaded into the git-ignored `bench/.cache/`). Results of 2026-11-25 (`bench/RESULTS.md`; the corpus is modelled
on one developer's workflow, so read hit rates as optimistic): keyword-only hit 75% (99/132), wrong-note share 52%,
abstains on 27% of on-topic prompts with no answer and 60% of off-domain prompts, about 103 tokens per prompt; with
meaning search (embeddinggemma) hit 86%, wrong 35%, abstains 23% / 96%. The project `MEMORY.md` that Claude Code loads
lists the right note for 70% and costs about 975 tokens per session, and never abstains. Stale values shown as
current: 11/11; `conflicts` precision 3/3, recall 3/7. LongMemEval_S, keyword-only, all 500 questions: session
recall_any@5 0.97, NDCG@5 0.90.

## License

Apache License 2.0 (see `LICENSE`).
