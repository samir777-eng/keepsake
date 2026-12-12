# keepsake desktop app on Linux (.deb)

The app is a window and a tray icon for keepsake: it shows the memory rules waiting for you, your notes and the inbox,
and asks for your password before it approves anything. It does not contain keepsake itself: every read and change
goes through the keepsake plugin's `mind app`. Debian and Ubuntu only (a `.deb`, amd64); there is no AppImage.

## 1. Install the keepsake plugin first

```
claude plugin marketplace add <keepsake repository or folder>
claude plugin install keepsake@keepsake
```

then run `mind init` in a terminal (see keepsake's README). The app finds the plugin through Claude Code's
`~/.claude/plugins/installed_plugins.json` (or `$CLAUDE_CONFIG_DIR/plugins/...`) and runs it with `/usr/bin/python3`.

## 2. Install the app

Download `keepsake_<version>_amd64.deb` from the repository's **Releases** page, then:

```
sudo apt install ./keepsake_<version>_amd64.deb
```

`apt` also installs what it needs (WebKitGTK, `python3`). It puts:

- `/usr/bin/keepsake` and a **keepsake** entry in your applications menu;
- `/usr/share/polkit-1/actions/io.github.keepsake.app.policy`, the polkit action `io.github.keepsake.app.approve`
  (see below);
- the fonts' licence (SIL Open Font License), NOTICE and LICENSE under `/usr/lib/keepsake/licenses/`.

The package is not signed with a repository key; check where you downloaded it from.

Check that it finds keepsake: `keepsake --self-test` prints one line such as
`{"keepsake":"0.2.1","contract":1,"counts":{...}}`.

## The password prompt (polkit)

Approving a memory rule, keeping an inbox suggestion, editing a rule or loosening what waits for approval asks for
**your own** password through polkit (`auth_self`: only you, in an active local session; never another account's
password, nothing granted without it). Your desktop's polkit agent draws the prompt, and it always shows the same
fixed message, "Approve memory rules for Claude": it does **not** list which rules you are approving. Read them in the
app's card before you type your password. The app asks through `/usr/bin/pkcheck` (package `polkitd`, part of every
Ubuntu and Debian desktop). Without it, without a polkit agent (some minimal window managers) or without the policy
file, the app uses keepsake's own confirmation dialog instead; a prompt you cancel or fail cancels the approval.

## Start at login

The first start turns on start at login (`~/.config/autostart/keepsake.desktop`, started with `--hidden`: tray only);
switch it off in the app's Settings.

## Uninstall

Turn start at login off first (the package cannot reach your home folder), then remove the package:

```
keepsake --disable-autostart
sudo apt remove keepsake
```

This removes the app and the polkit action; keepsake (the plugin) and your notes are not touched.
