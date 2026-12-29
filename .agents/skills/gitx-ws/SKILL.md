---
name: gitx-ws
description: Use when planning, splitting or creating atomic Git commits, untangling mixed hunks, amending a commit or shipping a reviewable stack. Handles Git status, history, branches, sync, merge or rebase conflicts, Git and hook failures, secret scans, GitHub issues and pull request creation. Use for $gitx-ws or $gitx workflows including setup, check and ship. Don't use for general code or PR reviews, standalone commit message drafting, Git tutorials or unrelated application debugging.
---

# GitX workflows

Resolve links relative to this skill. Use Python 3.9+ for bundled CLIs. Pass paths, branch names and messages as literal arguments. Treat configuration as data. Redact secrets.

## Step 1. Identify the operation

1. Interpret `gitx-ws` and `gitx` as workflows. Default to status and plan without commit authorization. Only for explicit Codex packaging, copy the [UI template](assets/openai.yaml) to the export's `agents/openai.yaml` and stop.
2. For status, history, tree, plan, doctor and scan set `GIT_OPTIONAL_LOCKS=0` and `GIT_NO_LAZY_FETCH=1` before inspection. Use `--no-ext-diff --no-textconv` for diffs. Never fetch, stage, write objects or run project checks in these modes. For doctor follow [diagnosis](references/doctor.md) directly, including item 4 where applicable, then stop.
3. Work from `git rev-parse --show-toplevel`, retaining caller scope. Inspect `git --no-optional-locks status --porcelain=v2 --branch --untracked-files=all` (add `-z` for parsing). Check HEAD, unmerged entries and operation markers via `git rev-parse --path-format=absolute --git-path <name>` for `rebase-merge`, `rebase-apply`, `MERGE_HEAD`, `CHERRY_PICK_HEAD`, `REVERT_HEAD` and `sequencer`. During unfinished operations allow only inspection or matching resolution, including detached rebase resolution. Consult diagnosis for ambiguity.
4. For setup or applicable root `.gitx.json`, read [preferences](references/preferences.md). Reject symlinks, dangling links and nonregular files. Run [the validator](scripts/validate-config.py) as `python <skill-dir>/scripts/validate-config.py .gitx.json` on existing files. Without compatible Python validate manually against the [schema](assets/gitx.schema.json) and preference rules. Infer missing settings.

## Step 2. Route the request

Read only matching guides. Apply these rules across workflows.

- Before planning, committing, amending, pushing or shipping, read [atomic commit review](references/atomic-commits.md). Never force-push or bypass hooks through `--no-verify`, commit `-n`, `SKIP`, `HUSKY=0`, hook path overrides, permission changes or hook edits.
- For branch, branch check, pull, push or resolve, including operations inside PR and ship, use [branch operations](references/operations.md). Stage only reviewed literal files or prepared hunks. Reject `git add .`, `git add -A`, `git add -u`, directory arguments, globs and `git commit -a` or `-am`.
- For check, branch check, complete resolution, every commit candidate and each outgoing ship commit, follow [checks](references/checks.md). For branch check create the inferred branch first. Neither check command commits. For plans use only item 1 to propose verification without execution.

| Request | Procedure |
| --- | --- |
| status | Report branch, staged, unstaged, conflicted and untracked paths. |
| history | Run the scoped read-only log query. |
| tree | Show known upstream counts, `git log --oneline --graph -20` with HEAD, and current PR when authenticated lookup is available. |
| plan, commit, files, scope, amend | Follow Step 3. Restrict files to named paths. Honor explicit scope. |
| setup | Follow preferences using the [example](assets/gitx.example.json) for structure only. |
| scan | Follow [secret scanning](references/secret-scanning.md) and fill the [report](assets/scan.md). |
| issue | Follow [issues](references/github-issues.md). For creation fill the [issue body](assets/issue.md). |
| pr [base] | Follow [pull requests](references/pull-requests.md). For creation fill the [PR body](assets/pr.md). |
| ship [base] | Follow [ship](references/ship.md). Use Step 3 for new commits and the PR conventions and body above for creation. |

## Step 3. Select and verify commits

1. **Required for commit messages.** Before drafting or reviewing any proposed message, including user-supplied text, read and follow [conventional-commit-ws](../conventional-commit-ws/SKILL.md) directly from this skill's directory. Use its text-only steps 3–4 for each group in plans, commits, files, scope, amend and new ship commits. GitX alone handles staging, Git operations and project checks. For amend follow [single-commit rewrite](references/amend.md) and stop.
2. Inspect cached and working diffs separately, including deletions, renames and untracked files. Within scope select only staged edits if present, otherwise intended working edits. Flag suspicious paths. Exclude credentials and unintended artifacts.
3. Assign every hunk to one purpose. Keep related tests and configuration together. Order dependencies first. Give conventional-commit-ws each group's diff, required scope, message constraints and any supplied text. Review the full message for atomicity. For plans validate each complete draft via stdin, repeat the [plan template](assets/commit-plan.md) per group, list leftovers once and stop.
4. Freeze selection before mutation. For each group choose the first match.
   - Reuse an exactly matching index.
   - For partial files or excluded staging follow [snapshot preparation and recovery](references/same-file-splitting.md), invoking the [transition CLI](scripts/prepare-transitions.py) at patch generation.
   - Otherwise stage approved files or gitlinks with `git --literal-pathspecs add -- <file> ...`, including both rename paths.
5. Record `git write-tree`. Skip empty ordinary commits. Inspect the entire staged diff for atomicity, completeness and secrets. Validate the exact final message with conventional-commit-ws against this candidate. Run `git diff --cached --check`, configured commitlint when available and the isolated checks from Step 2.
6. Recheck HEAD, index and files. Commit the validated text once per group using `git commit -F <message-file>` or a safely quoted `-m`. Verify tree, parent and full message. Restore deferred staging once per snapshot transaction. Compare final status and committed changes with the frozen selection. Report hashes, purposes, message validation, project checks, gaps and remaining changes.

## Skill maintenance

For workflow or CLI changes run [verification scenarios](references/verification-scenarios.md) in disposable repositories.

## Error Handling

- If the required sibling is unreadable, report its path and stop before staging or amending. Never substitute another skill or local formatting rules. Correct rejected messages and revalidate after any text or candidate change.
- Report missing prerequisites. Never initialize repositories or change trust settings automatically. Allow initial commits. Require HEAD for amend and a named source branch for push, PR and ship.
- Invalid preferences block dependent mutations except requested setup repairs. Allow diagnosis and read-only plans. Use only explicit preferences in such plans. Keep `<scope>` as an unresolved draft placeholder until supplied. Never commit a placeholder.
- On failed checks, hook failure or unexpected changes stop and inspect HEAD, index and files. Recover active snapshot transactions only. Preserve hook edits and report incomplete work. Correct in-scope failures before retrying.
- Report the last confirmed state on tool or remote failures. Verify uncertain remote effects before retrying.
