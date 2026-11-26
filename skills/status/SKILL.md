---
name: status
description: Show keepsake's memory status — the recall mode (meaning + keywords, or keywords only, and why), what is paused or muted, today's injected memory tokens, pending memory candidates and hook health. Use when the user asks whether memory is on, working, paused, or healthy.
allowed-tools: Bash(mind status), Bash(mind doctor)
---

Run `mind status` with the Bash tool (on Windows without Git Bash, the PowerShell tool) and show the user its output as is.

If it reports hook errors or degradations, also run `mind doctor` and summarise the lines marked `[error]` or `[warn]`, with the fix each one names. Do not change any file to fix them unless the user asks.
