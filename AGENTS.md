# Project Guidelines

These guidelines apply to all agents designing, changing, or reviewing code in this project.
The design principles are adapted from John Ousterhout’s *A Philosophy of Software Design*.

## Software Design Principles

- **Complexity.** Use reduced complexity as the primary measure of design success. Reduce cognitive
  load by limiting how many facts a reader must hold in mind. Minimize change amplification,
  hidden dependencies, and temporal coupling.
  If a feature feels awkward, edits spread across files, or dependencies need reconstructing,
  look for leaked decisions, shallow modules, ordering constraints, or work pushed onto callers.
- **Continuous design.** A working patch is incomplete if it makes future changes harder.
  Improve the design within the requested scope. Report broader design problems separately.
  For nontrivial interface, decomposition, or abstraction decisions, compare at least two plausible
  designs before implementation. Weigh interface simplicity, information hiding, the number of
  special cases, and future cognitive load.
- **Deep modules.** Offer small, meaningful interfaces that hide substantial work. Show that each new
  module, layer, service, helper, wrapper, facade, pattern, option, callback, or argument hides more
  complexity than it adds. Reject pass-through services, thin library wrappers, and helper modules
  that add names without reducing the reader's work.
- **Interfaces and information hiding.** Design operations around caller needs. Whenever you touch
  an API, trace an ordinary call. Check for excessive setup, fragile sequencing, and required
  knowledge of internal workflows, representations, storage layouts, transport, caching, protocols,
  or file formats. Keep volatile decisions in the owning module, make dependencies explicit,
  and protect mutable internals. Make common cases automatic. Keep rare controls separate and
  avoid mode flags, configuration knobs, and arguments that expose implementation choices.
- **Pull complexity down.** Prefer a slightly more complex implementation when it reduces total
  system complexity by simplifying the public contract and sparing callers repeated reasoning.
  Keep sequencing, bookkeeping, normalization, and awkward edge cases with their owner.
- **Generality.** Choose the level of generality that fits actual needs. Avoid coupling an operation
  to one caller's workflow. Apply special-general decomposition by isolating special behavior
  in code that uses the general operation.
- **Boundaries.** Split or combine by total complexity. Keep related state, behavior, invariants,
  and decisions together unless the new boundary is deeper and independently understandable.
  Never use size, execution order, habit, or aesthetics alone to choose boundaries. Keep staged
  objects or phases like `prepare/process/finalize` only when order is intrinsic to the concept.
  Otherwise group by stable responsibility. For each split, extraction, or new variable, check
  whether the boundary or name conveys meaning or merely adds jumps, passes state through,
  or exposes intermediate steps.
- **Exceptions.** Before adding a special case, flag, exception path, conditional, or exposed container,
  try strengthening the owning operation or its invariants to eliminate invalid states or awkward
  cases. Keep remaining exceptions out of the common path so callers need no repeated guards.
- **Names.** Name the abstraction precisely and use consistent conventions for related operations.
  Require new evidence to depart from them. Vague, mechanical, inconsistent, or surprising names
  warrant rethinking the boundary. Even short code should be obvious.
- **Comments.** Document caller constraints and guarantees at the interface. Explain hidden decisions,
  invariants, rationale, and tricky facts beside the implementation. Keep comments current and
  nonduplicative. Never use them to narrate code or compensate for poor names, decomposition,
  or control flow. If a comment grows long, repeats code, defends a confusing API, or exposes
  internals to explain usage, redesign the abstraction or move the missing contract to the interface.
- **Definition order.** Define before use, with zero forward references. Start with the docstring,
  imports, alphabetized public index `__all__`, constants, then classes and functions. Among independent
  definitions put shared ones first, placing single-consumer helpers directly above their consumer.
  Break ties by classes before free functions for the same consumer, then workflow or UI order,
  then alphabetical order. Within classes, work from contract to internals. Put class attributes
  first, then `__init__` and lifecycle hooks, the public interface and actions, event handlers,
  and finally private helpers. Keep stateless helpers used by only one class inside that class
  as private methods decorated with `@staticmethod`.
- **Tests and reviews.** Verify public behavior and contracts through stable APIs, including hidden
  complexity and isolated special cases. Never add a shallow or leaky interface for test convenience.
- **Test value.** Before adding a test or parameter case, identify a plausible defect existing tests
  would miss and the observable outcome that would expose it. Prefer extending an existing test
  when it covers the same behavior. If the added value is unclear, reproduce the defect in isolation
  and compare results with and without the new check. Matching coverage alone never proves redundancy.
  Preserve security, validation, data integrity, and error handling checks. In TUI tests, verify actions,
  accessibility, and visibility. Assert exact geometry, breakpoints, wording, or timing only when the
  contract explicitly requires them. Wait for observable state changes with bounded timeouts.
- **Test scope.** Use the lowest test level that can expose the defect.
  Reserve real subprocesses, Git repositories, Docker builds, and full
  TUI workflows for contracts that depend on them. Avoid repeating an
  entire workflow to verify independent parameter variations.
- **Test isolation.** Share expensive immutable setup across tests when
  beneficial. Give each test its own mutable state, workspace, and resources.
  Tests must remain independent of execution order and worker assignment.
- **Tradeoffs.** Adopt optimizations, trends, paradigms, patterns, or frameworks only when they reduce
  complexity here or evidence justifies the cost. Hide optimizations behind stable interfaces and
  require evidence for any loss of module depth or information hiding.

## Final Design Check

Before finishing a change or review, apply the [Software Design Principles](#software-design-principles)
to the resulting code and its callers. Compare the effort to understand, modify, verify, and extend the system
before and after the change. Check that each abstraction, interface element, and name hides enough
complexity to justify its cost. Trace the common path and affected special cases to verify the boundaries.

## Self-Improvement

Edit this file only when requested or when the task already includes maintaining it.
After a real mistake or user correction, determine whether guidance was missing or ignored.
If maintaining this file is outside the task scope, propose the relevant change without editing it.

During maintenance, apply the following rules.

- If this file does not cover the gap, add one line to [Project Learnings](#project-learnings)
  pairing an observable trigger with a concrete action.
- If a rule was ignored because it was buried, too long, or ambiguous, move, tighten, or delete it.
- Correct stale facts in place and remove rules whose conditions no longer exist.
  Keep a lesson only if removing it could lead to a repeat mistake.

## Project Context

The application builds GoldSrc projects in Docker via a Textual TUI.
Python >=3.14 (`.python-version` pins 3.14) uses `uv`, `uv.lock`, and `uv_build`.
Runtime dependencies are `filelock`, `langcodes`, `msgspec`, and `textual`.
Dev tools include Babel, Ruff, mypy, ty, pip-audit, and pytest with asyncio, coverage, and xdist.
The optional `build` group includes Nuitka.

### Commands

Run commands from the repository root.

```sh
uv sync --locked
uv run gold-forge
uv run ruff check .
uv run ruff format --check .
uv run mypy
uv run ty check
uv run pip-audit
```

### Default Verification Conditions

- Assign pytest markers according to the resources each test uses. Use `small` for local
  manifest checks without external processes, `tui` for Textual and CLI workflows,
  `docker` for container operations, and `patch` for live upstream checks.
  Combine markers when multiple requirements apply. Leave other local checks unmarked.
- For manifest discovery, run `uv run pytest -m small`. For local checks, run
  `uv run pytest -n 4 -m "not (patch or docker or tui)"`.
- For interface messages, use `gettext` or `ngettext` from `gold_forge.i18n` and format
  named placeholders after translation. Use `uv run pybabel` to extract messages into
  `i18n/goldforge.pot` and update the `goldforge` catalogs under `src/gold_forge/locale`.
  Review fuzzy entries before compiling the catalogs. Include the template, edited `.po`
  and compiled `.mo` files. Verify the English and Russian interfaces.
  Blueprint translations use separate TOML files in each blueprint's `locales/` directory.
- For shared code, fixtures, or dependencies, run `uv run pytest -n 4 -m "not patch"`
  plus `ruff check .`, `ruff format --check .`, `mypy`, and `ty check`.
  TUI checks need no extra service except the wizard build
  test, which is also marked `docker`. Docker checks require
  `hun1er/oracle-7-cxx-build-env-gnu`.
- After checkout or changes to `pyproject.toml`/`uv.lock`, run `uv sync --locked`;
  after dependency changes, run `uv run pip-audit`.
- For manifests, patches, ref selection, or Git handling, run live checks after local
  checks. Set `GOLD_FORGE_PATCH_ROOT` to the catalog directory (usually `blueprints`)
  and run `uv run pytest -n 2 -m patch`. These checks require Git and network access only.
- For a full run, use `uv run pytest -n 4`. For branch coverage, append
  `--cov=gold_forge --cov-branch` and apply the threshold in `pyproject.toml`.
  Both runs require the Docker image and skip live checks unless `GOLD_FORGE_PATCH_ROOT`
  is set. Inspect the skip summary for missing prerequisites.

## Project Learnings

- Keep only styles shared across screens in `app.tcss`. Put each screen's own styles in its own `.tcss` file.
- When benchmarking pytest configurations, verify the actual worker count
  and selected tests before comparing timings.
- Before waiting for Textual workers, ensure the initiating screen is mounted.
  Verify the resulting UI state after the workers finish.
- When widening an async fixture's scope, set a compatible `loop_scope` explicitly
  and verify isolation under xdist.
