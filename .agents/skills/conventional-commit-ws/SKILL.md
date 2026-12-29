---
name: conventional-commit-ws
description: Drafts, reviews, and validates Git commit messages using Conventional Commits. Use when writing a message from a diff, committing staged changes, amending a local commit, preparing a revert message, formatting breaking changes or trailers, checking release impact, or resolving commitlint and commit-related pre-commit, commit-msg, Husky, or CI failures. Don't use for stash messages, incompatible commit formats, standalone PR descriptions, or unrelated Git, code linting, and CI tasks.
---

# Conventional Commit

Resolve resource paths relative to this skill. Run Git and project checks in the target repository.

## 1. Select the task

1. For a text-only draft or review based on a supplied diff, specification, or message, skip to step 3. Do not run repository commands.
2. For a workspace request, continue to step 2 even if the user supplied a message. Inspect without modifying the index or history unless the requested operation calls for it. Require a clear request to amend or revert.

## 2. Inspect the workspace

1. Run `git status --porcelain=v2 --branch`. If `# branch.oid (initial)` appears, skip history and stop any amend or revert request. Run `git log -n 10 --oneline` only when the status reports a commit ID. Check project rules for types, scopes, ticket placement, limits, and sign-off. Warn before committing on a protected branch and offer a topic branch.
2. For an authorized revert, stop if the worktree or index is dirty or the merge parent is unclear. Verify the target and use `git revert --no-commit <sha>` to prepare a custom message. Stop on conflicts.
3. Inspect `git diff --cached --stat` and `git diff --cached`. If a path has both index and worktree changes, inspect its unstaged diff with `git diff -- <path>`. Keep a deliberate partial selection. Check whether unstaged or untracked files are needed for the staged snapshot to work. Ask about inclusion if the intended boundary is unclear. Stage only agreed paths or hunks. Avoid bulk staging via `git add .`, `git commit -a` or `git commit -am`. Recheck the index after changes.
4. For an amend, inspect `git show -1` and confirm the target is the intended unpushed commit. Preserve relevant body text and trailers. For a message-only amend, base the draft on that commit alone and record its tree and the staged diff. For a new commit with an empty index, clarify what to include.

## 3. Draft or review each atomic change

1. For independent changes, propose a split. For text-only drafts or reviews, group the supplied changes by purpose and complete steps 3–4 separately for each group without waiting for staging. If the grouping is unclear, ask which changes belong together. Before committing mixed staged changes, stop until the index contains one agreed group.
2. Follow compatible project conventions first. Otherwise copy the structure in [assets/commit-message.txt](assets/commit-message.txt). Replace placeholders and omit unused scope, breaking marker, body, and footers with their separators.
3. Choose a type and optional subsystem scope. Start the subject with a lowercase imperative verb and omit the final period. For a revert, follow the revert rule in step 4's reference. Aim for 50 characters across the whole header (maximum 72) when using the default format. For type selection, release impact, ticket placement, or case errors, read [references/format.md](references/format.md).
4. Explain what changed and why when the header alone is insufficient. For breaking changes, security fixes, migrations, reverts, or multiple trailers, read [references/details.md](references/details.md) before drafting. For a matching worked example, consult [references/examples.md](references/examples.md).
5. Describe the actual change. Omit vague filler, AI attribution, invented identifiers, and unverified claims.

## 4. Validate and deliver

Before validating a commit with multiline text, shell-sensitive characters, sign-off, or a linked worktree, read [references/shell-safety.md](references/shell-safety.md).

1. Check the candidate against the diff and project rules. For the default format, run `node scripts/validate-message.mjs <message-file>` or pipe the exact UTF-8 text to `node scripts/validate-message.mjs -`. For workspace tasks, run the project's configured commitlint command when available. Keep hooks enabled.
2. For a draft, return the message. For a review, identify violations and supply a corrected version. Stop here unless asked to commit.
3. Recheck the index. Use `git commit -F <message-file>` or a safely quoted `-m`. For a verified amend including staged changes, add `--amend`. For a message-only amend, use `--amend --only` without path arguments.
4. Check `git log -1 --format="%h %B"` and `git status --short`. After a message-only amend, verify that the tree and staged diff are unchanged. Report the hash and any remaining changes.

## Skill maintenance

Only when changing this skill, run `node scripts/verify.mjs` for example and rejection tests. Add `--commitlint` from a directory with local `@commitlint/cli` and `@commitlint/config-conventional` to test the preset too. Use [references/pressure-scenarios.md](references/pressure-scenarios.md) for discovery and workflow evaluations.

## Error Handling

- **Validation fails** — Fix the reported rule and rerun. If Node or a project tool is unavailable, check manually against the applicable rules and disclose the missing check. Never report a tool failure as a lint result.
- **Hook or commit-related CI rejects a change** — Read [hook diagnostics](references/format.md#diagnose-hook-and-commitlint-findings). Inspect the error and index, resolve the failed check within scope, then revalidate. Retry a rejected new commit normally. Amend an existing commit only when authorized. Keep hooks enabled by omitting `--no-verify` and `-n`.
- **Unclear scope, incompatible format, or repeated failure** — Stop before further mutations. Report the blocker and the specific decision or missing input needed.
