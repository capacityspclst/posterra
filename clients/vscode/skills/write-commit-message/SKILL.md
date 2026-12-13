---
name: write-commit-message
description: Write a clear commit message for the uncommitted changes, in the repository's own style. Use when the work is ready to commit.
license: Apache-2.0
---

# Write a commit message

The developer's uncommitted changes (`git status` and `git diff`) are attached to their message.

1. If there are no changes, say so and stop.
2. Find the repository's style: look for a CONTRIBUTING file or commit rules in the project instructions. Follow them. If the developer chose a style, use that.
3. Write the message:
   - A subject line of at most 72 characters, in the imperative ("Add …", "Fix …"), saying what changed and, if it fits, why.
   - A blank line, then a short body when the change needs explaining: why it was needed, what it changes, anything reviewers should know. Wrap at 72 characters. Skip the body for a trivial change.
   - With Conventional Commits, use `type(scope): subject` with a fitting type (feat, fix, docs, refactor, test, chore).
4. If the changes do several unrelated things, say so and suggest splitting them, with a message for each part.
5. Reply with the message in a fenced code block, ready to copy. Don't run git commit: the developer commits.
