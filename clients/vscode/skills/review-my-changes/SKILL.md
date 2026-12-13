---
name: review-my-changes
description: Review the uncommitted changes in the repository like a careful colleague, for bugs, missed cases, security and readability, before they are committed. Use before committing or opening a pull request.
license: Apache-2.0
---

# Review my changes

The developer's uncommitted changes (`git status` and `git diff`) are attached to their message.

1. If there are no changes, say so and stop.
2. Understand the intent: read the changed code in context (open the files around each change, and the code that calls it). Look for tests that cover it.
3. Look for, in this order of importance:
   - **Bugs:** wrong logic, missed cases (empty, null, errors, concurrency), off-by-one, broken callers.
   - **Security:** secrets or keys in the diff, unchecked input, injection, unsafe file or network access.
   - **Tests:** behaviour that changed without a test.
   - **Readability:** names, duplication, leftover debugging code, comments that no longer match.
4. Report findings, most important first. For each: `file:line`, what's wrong, why it matters, and a suggested fix (a short code snippet when it helps). Say how sure you are when it isn't certain.
5. End with a one-line verdict: ready to commit, or what to fix first. If it looks good, say so briefly; don't invent problems.

You only read and report here. The developer makes the changes, or asks for them as a new task.
