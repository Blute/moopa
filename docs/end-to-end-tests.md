# End to end tests

An end to end test is a page of plain steps and expected results. A fresh agent follows it in a real browser and says
whether the end state is right. Use one for a whole journey that matters and that a [server test](testing.md) can't see,
such as a page that has to work offline. A rule belongs in a server test.

- **Nothing runs one automatically**, and one that wasn't run never blocks a merge.
- At the end of a piece of work, the agent suggests the tests the change affects, each with its reason and rough time. It
  runs only those the user agrees to.
- Add one only when the user has approved it. Keep them few.

## Writing one

One file for each journey: `tests/end-to-end/<journey>.md`. `scripts/test` leaves these alone. Give it:

1. **What it proves**, and what would go wrong for a person if it broke.
2. **When to suggest it**: the code that affects it. And how long it takes.
3. **Setup**: the commands that start a stack with synthetic data, and how to sign in. Never a hosted app or a shared database.
4. **Steps**, numbered. Say what the person does and what they should see, in the words on the page. Leave out selectors and
   scripts, as they break when the page changes. When something can only be done with a command, such as dropping an
   answer, give the command.
5. **End state**, checked somewhere other than the page that did the work, such as the database or a second app.
6. **What it can't show**, such as a real camera.
7. **Clearing up.**

Follow it yourself before keeping it.

## Running one

Give a fresh agent the file and nothing about the change, so it judges only what it sees.

- Follow the steps in order through the visible controls, as in the [browser skill](../.agents/skills/moopa-browser/SKILL.md).
  Never call the page's own functions to get past a step.
- When a step doesn't go as written, take a screenshot, look once more, and stop if it still doesn't. Don't repair the app
  or the test on the way. A step whose words have changed but whose meaning holds is a note and not a failure.
- Clear up, also after a failure.

Report the commit, **PASSED** or **FAILED**, each failed step with what was expected and what was seen, and any step that
couldn't be done. A step that wasn't done isn't a pass. Put the result in the pull request.
