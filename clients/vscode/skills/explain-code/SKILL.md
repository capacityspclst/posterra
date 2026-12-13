---
name: explain-code
description: Explain what a piece of code does, how it fits into the project and why it might be written that way, in plain words. Use when someone wants to understand code before changing it, or is new to a project.
license: Apache-2.0
---

# Explain this code

1. Work out what to explain. If the developer named a file or lines, start there. If they left it empty, explain how the project is organised: its main folders, entry points and how a request or command flows through it.
2. Read the code, then the code it calls and the code that calls it, until you can explain it accurately. Search for where its functions are used. Don't guess at code you haven't read.
3. Answer in this order:
   - **In one sentence:** what it does.
   - **How it works:** the main steps, in order, naming the functions or classes involved as `file:line` references.
   - **How it fits in:** what uses it and what it depends on.
   - **Worth knowing:** anything surprising, fragile or easy to get wrong, if there is something.
4. Match the developer's level. If the guidance level is Guided, explain programming terms the first time you use them. Keep it short: a few paragraphs, not an essay.
