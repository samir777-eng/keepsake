# Security policy

## Reporting a vulnerability

Please report security problems privately, not in a public issue: use **Report a vulnerability** on this repository's
**Security** tab (GitHub private vulnerability reporting).
<!-- Maintainers: enable private vulnerability reporting in the repository settings before publishing, or replace this
section with a contact address. -->

Include what you did, what happened, what you expected, your operating system and Python version, and the keepsake
version (the `VERSION` file). Please do not include real memory notes or secrets; a small made-up
example is enough.

keepsake is maintained by volunteers. We aim to acknowledge a report within a week and to fix confirmed problems in
the next release; we will tell you when it ships and credit you if you wish.

## Supported versions

| Version | Supported |
|---|---|
| the latest release (0.1.x) | yes |
| anything older | no: please update first |

## Scope

In scope: anything that breaks a guarantee in `THREAT-MODEL.md`. For example:

- a memory saved, changed or approved without your own decision in the dialog, from injected content (a web page, a
  document, tool output, a model following injected instructions);
- a dialog showing something other than what is recorded, including a group approval whose dialog lets a note pass
  for another note's boundary, an `@ line`, a removed or added line or the ending, or hides part of a change;
- a note written outside keepsake reaching Claude's context, the subagent rules, the MCP server or the `AGENTS.md`
  export while it waits for approval;
- a `feedback` or `user` note, or a note that fails one of the checks `THREAT-MODEL.md` lists, going live without your
  approval; a change undone or the approval setting loosened without your own decision in the dialog;
- the MCP server writing anything, returning muted or waiting notes, secrets it should withhold, or files outside
  memory;
- a `mind app` change command (the desktop app's interface) that Claude Code can run, that accepts a weaker
  confirmation than the gate table in `THREAT-MODEL.md` allows, or that approves, rejects, undoes, edits or deletes
  something other than the version the app showed;
- the review page (`mind serve`) reachable from another machine or usable by a web page without its token;
- keepsake sending your notes or prompts anywhere other than what `THREAT-MODEL.md` describes;
- prompts or note text appearing in keepsake's logs.
- the code graph running anything from a repository, following a link out of the project folder, reading outside
  it, storing comments or string literals, hanging past its budgets, or letting a name or path reach Claude outside
  the allow-list `THREAT-MODEL.md` describes.
- the desktop app approving rules, keeping inbox suggestions, editing a rule or loosening what waits for approval
  without Touch ID, Windows Hello, the polkit password or keepsake's own dialog; the app's page choosing its own
  confirmation method; the Touch ID or Windows Hello prompt naming other items than the ones approved;
- the desktop app reading or writing notes, the ledger, the inbox or the config other than through `mind app`, note
  text running as markup or script in its window, the window loading anything remote, or note text in a
  notification;
- a release build of the app reading `KEEPSAKE_MIND`, or a test build's fake confirmation passing for a real keepsake.

Out of scope (documented non-guarantees, see `THREAT-MODEL.md`): a program or agent that already runs code as your
user account (it can edit any file keepsake can, or send `mind app` a confirmation itself), the Bash guard missing an
indirect command form (it is a tripwire, not a boundary), Claude Code loading `MEMORY.md` itself, unsigned installer and
app warnings, page script skipping the desktop app's card-styled confirm for reversible actions, the Linux polkit prompt
showing a fixed message, and the best-effort negation, injection and secret filters missing a case that the dialog
still shows you.
