---
name: find-where
description: Find where something happens in the code, such as where an email is sent or where a setting is read, and show the path through the code. Use when someone asks "where does…" or "which file handles…".
license: Apache-2.0
---

# Find where something happens

1. Turn the question into a few likely names and words: function names, messages shown to users, settings keys, routes, table names. Think of synonyms (for example "email", "mail", "send", "notify").
2. Search for them with search_files. Narrow by folder or file type when there are many matches. Read the most likely files to confirm; a name match alone isn't an answer.
3. Follow the path: from where it starts (a route, a command, a button, a scheduled job) to where it actually happens.
4. Answer with:
   - **Where:** the main place, as a `file:line` reference, with one sentence on what that code does.
   - **The path:** the steps from start to finish, each as `file:line` with a few words.
   - **Also related:** other places that matter (tests, configuration), if any.
5. If you can't find it, say what you searched for and where, and suggest what to try next. Don't invent a location.
