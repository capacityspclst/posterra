---
name: add-small-feature
description: Add a small, well-defined feature or change in behaviour that fits the existing code, with tests. Use for changes of a few files, such as a new option, field, endpoint or command.
license: Apache-2.0
---

# Add a small feature

1. **Understand the request.** Restate it in one sentence. If something important is unclear (what it should do, where it appears, what happens on errors), ask with ask_followup_question and offer likely answers.
2. **Look first.** Find the code that does the most similar thing today and read it. New code should look like it was written by the same people: same structure, names, error handling and libraries. Don't add a new dependency without asking.
3. **Keep it small.** Change only what the feature needs. If it turns out to need more than about five files or a redesign, stop and tell the developer, with a short plan, before going on.
4. **Make the change**, then add or update tests that show the feature works, following the project's test style.
5. **Check.** Run the tests, and the linter or type checker if the project has one. Fix what fails.
6. **Finish** with attempt_completion: what the feature does, the files changed (with `file:line`), how you checked it, and anything the developer should still decide or do (for example documentation or a setting).
