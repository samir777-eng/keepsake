---
name: serve
description: Open keepsake's local review page (127.0.0.1 only) for the memory inbox, all memory notes and recall activity.
disable-model-invocation: true
---

Start `mind serve` with the Bash tool in the background (it keeps running until stopped), so the session is not blocked. It opens the page in the user's browser by itself.

Tell the user the review page is open in their browser. Do not repeat the printed link unless they say the browser did not open: it carries the page's access token.

Never click, call or script anything on the page: every decision there is the user's, and saving asks for their confirmation in a dialog. When the user is done, stop the background command.
