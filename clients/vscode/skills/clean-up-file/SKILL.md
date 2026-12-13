---
name: clean-up-file
description: Tidy one file without changing what it does, with clearer names, simpler logic and dead code removed, then run the tests. Use when a file is hard to read or before building on it.
license: Apache-2.0
---

# Clean up this file

1. **Read the file** and the tests that cover it. Find who uses its public functions, classes and exports (search for them); those names and signatures stay as they are unless the developer agrees.
2. **Check the safety net.** Run the tests that cover the file. If there are none, tell the developer and keep to changes that clearly can't change behaviour (names inside functions, comments, formatting, removing code that is never used).
3. **Tidy, without changing behaviour:**
   - clearer names for local variables and private helpers;
   - simpler control flow (early returns, fewer nested branches);
   - remove dead code, unused imports and commented-out code;
   - split a long function only where the parts have clear names;
   - follow the project's formatter and linter.
   Don't change public interfaces, error messages users see, or behaviour, and don't reformat the whole file just for style.
4. **Run the tests** again, and the linter if there is one. They must pass as before.
5. **Finish** with attempt_completion: the main changes in a short list, and the test results.
