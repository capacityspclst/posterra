---
name: write-tests
description: Write focused tests for existing code in the project's own test style, and run them. Use when code has no tests or too few, or before changing code that isn't tested.
license: Apache-2.0
---

# Write tests

1. **Learn the project's way.** Find the test framework, where tests live, how they're named and how they're run. Read two or three existing tests and copy their style, helpers and fixtures. If there are no tests at all, use the language's most common framework and say which one you chose.
2. **Pick what to test.** Use the code the developer named. If they left it empty, choose the most important code in the files they have open that has few or no tests, and say why you chose it.
3. **Plan the cases.** List the behaviours worth checking: the normal case, edge cases (empty, zero, very large, missing), and errors. Prefer a few clear tests to many shallow ones.
4. **Write the tests.** Test behaviour through the public interface, not private details. Give each test a name that says what it checks. Don't change the code under test.
5. **Run them.** Run the new tests. If one fails, decide whether the test or the code is wrong. Fix a wrong test; if the code looks wrong, leave the test failing, mark it clearly and tell the developer, rather than changing the code without asking.
6. **Finish** with attempt_completion: which tests you added, what they cover, and the results.
