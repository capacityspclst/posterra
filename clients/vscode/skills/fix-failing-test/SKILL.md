---
name: fix-failing-test
description: Find why a test fails and fix the code under test (not the test), then run the tests again to confirm. Use when a test fails, or the developer pastes a test failure.
license: Apache-2.0
---

# Fix a failing test

1. **Reproduce.** Find how the project runs its tests (AGENTS.md, README, package.json scripts, pyproject.toml, Makefile, CI files). Run only the failing test if the developer named it; otherwise run the test suite to find what fails. Read the whole failure: the assertion, the values and the stack trace.
2. **Understand.** Read the test to learn what behaviour it expects, then read the code under test. Work out the actual cause before changing anything. Say in one or two sentences what is wrong.
3. **Fix the code, not the test.** Make the smallest change to the code under test that makes it behave as the test expects. Change the test only if it is clearly wrong (for example it contradicts the documentation or other tests), and then say so and why. Never delete, skip or weaken a test to make it pass.
4. **Confirm.** Run the failing test again, then the rest of the suite (or the tests near the change, if the suite is slow) to check nothing else broke.
5. **Finish** with attempt_completion: what was wrong, what you changed (with `file:line`), and the test results before and after.

If the tests can't run (missing dependencies, services or settings), stop and tell the developer what is needed instead of guessing at a fix.
