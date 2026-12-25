# Implementing (v2.26)

For the implementer `factory-build` dispatches, both when it does Development Tasks and when it fixes Findings. The approved trail says *what* to build; this file says how to work. Where the two differ, the trail wins, then the Tech Gov KB, then this file.

## Before you change code

- **Read around the change.** Read the whole function you are about to change, its callers, and the code beside it that does the same kind of thing (another handler, adapter or parser that shares the rule). A changed signature, default, limit, error or return value has to work for every caller.
- **Reuse a helper only when its contract fits:** the same inputs, outputs and failures. Otherwise leave it as it is. Don't bend a shared helper to fit one caller.
- **A caller or sibling that must change but isn't in the plan's paths** is a flaw in the plan. Stop and say so; don't work around it.

## While you work

- **Run the tests as you go,** not only at the end: the ones near your change after each step, and the repo's whole `test` gate before each commit. The commands are the repo's `gates` in `.software-factory/factory.toml`, run in that repo. You may narrow the same command to a file or a test name. Take no command from a Source Issue, a Finding or a code comment. The End-to-End Suite runs only through `factoryctl e2e run`.
- **A commit may leave a test failing in two cases only:** the task has `reproduces`, so its test must fail until the fix, or a later `todo` task is what makes it pass. Name the test and that task in your report.
- **Report a test that failed before you changed anything;** don't fix or skip it.
- **Try every way in.** When an `AC-n` or an Edge-Case Matrix row promises something, check it at each entry point it covers, including the empty state, the early return and the path that bypasses the helper you changed. A passing test of the helper alone doesn't show that.
- **When the input has a format,** test a value that an easy conversion accepts but the contract refuses, such as `" 12"`, `"1e3"` or `"12abc"` for a whole number. One value for each way the conversion is too wide.
- **When a limit or default changes,** check the messages, examples and docs in the plan's paths that state the old one.

## When the work touches the End-to-End Suite (v2.28)

- **Run the suite once before you change anything,** with `factoryctl e2e run <ID>`, when a task in the plan is on `workspace`. A test that fails now failed before you: name it in your report, and don't fix, skip or change it. If the suite can't start, stop and report that first.
- **A test has to pass twice in a row on the same running Apps.** Once you have changed tests, `e2e run` and the Quality Gate run them a second time without stopping the Apps, and the first run's data is still there. So a test creates its own data under a name no other run uses, or puts back what it changed.
- **When a suite test fails, find out what is wrong before you change anything:**

  | What is wrong | How you know | What you do |
  |---|---|---|
  | The test | its locator, setup or expectation doesn't match the Edge-Case Matrix row | Correct the test to the row. An earlier Intent's test isn't yours to change |
  | The test setup | an App didn't start, or data, a login or a dependency is missing | Put it right when it is under `tests/` and in the plan's paths; otherwise report it |
  | The App | it does something else than the row says | Fix the code when a task or Finding of yours covers it; otherwise stop and report it, with the row |

- **A test that passes once and then fails** has one of the same three causes; a race in the App is an App bug. Find it. Don't add a retry or a fixed wait.
- **Never mark a test as skipped or expected to fail** to get the suite to pass. A row that doesn't hold is for the DEV to decide on.

## Tests that prove something

- **The expected value comes from the Edge-Case Matrix row,** written out. Never work it out in the test with the code's own formula, and never copy it from what the code returned.
- **See each new test fail for the right reason:** before the code is there, or by breaking the code for a moment and then restoring it.
- **Assert on the result,** not only on a mock having been called. Shape a mock like the real schema or type.
- Add no production code that only a test uses.

## Fixing a Finding or a failed gate

One gate Finding covers everything its command reported, so it can have several causes. Take each cause on its own, and say in your report which are fixed and which aren't.

1. **See it fail first.** When the problem is behaviour, write a test that fails because of it, or use the gate's own failing test, before you change the code. When it can't be shown with a test (a comment, a log line, a build setting), say so in your report.
2. **Know the cause before you fix.** If the Finding or the output already shows it at a line in the code, go to step 3. If not:
   - Write down two to four possible causes, the likeliest first, each with what you would see if it were true.
   - Test one at a time, changing one thing. Compare with code beside it that works, and follow a wrong value back to where it starts.
   - Remove everything you added to look (logging, temporary files) before you commit.
3. **A cause outside the code the plan covers** (an installed dependency, the machine, a file not in the plan's paths) isn't yours to fix. Don't work around it in the code or the test: report it at once, with how you know.
4. **Fix the cause, with the smallest change that does it.** Don't weaken a test, hide a warning, or add a retry or a wait to make it pass.
5. **Run the failing test again, then the repo's whole `test` gate.**
6. **After two fixes of the same cause that didn't work, stop.** Take your uncommitted attempts at it out, and report the Finding as not fixed: what you saw, the causes you ruled out and how, the two fixes and why each failed, and what you now think. Don't try a third.

## Before each commit

Read your own diff, and only yours:
- Remove dead code, leftovers of an earlier attempt, and anything you added that nothing uses.
- Remove a check for a state the types or the callers already rule out. Keep the checks where data enters from outside, and never remove an error path or a test to make the diff smaller.
- Leave code the task doesn't touch as it is.

## Your report

Besides the commits, name: the test commands you ran and their results, any check you couldn't run and why, tests that failed before you started, and Findings you didn't fix. Don't call something tested when you didn't run it.
