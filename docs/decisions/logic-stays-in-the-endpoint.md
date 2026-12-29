# Logic stays in the endpoint

Decided December 2026. The rule itself is in [where logic goes](../conventions.md#where-logic-goes).

## Decision

An endpoint holds its own logic. What several endpoints of one route share is a private function in that route's file. Code
moves to a project library only when something outside the route needs it.

## Why

- **A Moopa endpoint is already a function.** It has a name, takes what was sent and returns an answer. A library function
  that only one endpoint calls adds a second name for the same thing, and a second file to read.
- **Agents build "a library for the rules, a thin endpoint on top" by habit,** and copy the examples they find. Without a
  written reason, someone tidies the logic back into libraries.
- **A test of the library misses the endpoint's own mistakes,** such as passing the wrong field or not showing a refusal.
  `callEndpoint` tests what the page really uses, so a test is no longer a reason for a library.

## What it costs

- Some route files get longer.
- When a second route needs the code, someone has to move it. That is a small change, made when the need is real.
- Old code that is tangled with its library stays there, so a project can have both. The route's `hint` says why.
