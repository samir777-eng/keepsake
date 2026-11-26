---
name: inbox
description: List the memory candidates waiting in keepsake's inbox (proposed from the user's own words, never saved yet). Use when the user asks what memories are waiting for a decision.
allowed-tools: Bash(mind inbox), Bash(mind inbox list)
---

Run `mind inbox` with the Bash tool (on Windows without Git Bash, the PowerShell tool) and show the user the list as is: each candidate's number, what it would change, the claim and the user's own words it came from.

Deciding is the user's alone. Tell the user how they decide, and do nothing else:
- type `memory accept N` or `memory reject N` as their whole message in the chat, then click **Save** in the dialog that appears (the dialog shows the claim and their words in full), or
- open the review page (`/keepsake:serve`) and decide there; saving also asks for the dialog.

Notes written outside keepsake (by Claude Code's auto-memory) wait for the user's approval before keepsake uses them: they type `memory approve N` (the numbers `mind waiting` shows) as their whole message and click **Approve** in the dialog, or approve them on the review page.

Never decide for the user: never run a command, script or tool that accepts, rejects, edits, forgets or saves a candidate or a note, and never type a decision on their behalf. If they ask you to decide, explain that the decision has to be typed by them in the chat and confirmed with Save.
