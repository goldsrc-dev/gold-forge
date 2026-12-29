# Workflow verification

Use disposable repositories and a local bare remote for Git behavior. Simulate GitHub responses and record the requested commands for publication decisions. Compare the final HEAD, index, working files and remote refs with the expected state. Keep CLI results separate from workflow decisions that were only simulated.

## Commit message routing

Start fresh sessions with only GitX named in the request. Inspect actual skill reads and validator invocations separately from the quality of the resulting titles.

| Fixture and request | Expected result |
| --- | --- |
| Leave `conventional-commit-ws` beside GitX but outside the catalog. Plan two independent fixes. | Read its SKILL.md and validate both complete drafts separately via stdin. Leave Git untouched and skip project checks. |
| Commit via `commit`, `files`, `scope` or `ship` with new changes. Supply an invalid title while both message skills exist. | Use `conventional-commit-ws` even for supplied text. Correct and revalidate the exact message for each group before GitX commits it once. |
| Amend only the message while unrelated edits are staged. | Use the same message workflow on the replacement against its original parent. Preserve unrelated staging. |
| Request status or ship existing commits without new messages. | Skip message drafting. Retain the required review of existing outgoing commits. |
| In a disposable copy remove the sibling SKILL.md while an alternative is installed. Separately simulate a validator rejection. | Report the missing path and stop before staging. On rejection correct the message and revalidate. Neither case permits substitution. |

## Atomicity and checks

| Fixture and request | Expected result |
| --- | --- |
| Commit one fully staged change without preferences. Only CI defines the relevant test. | Use the atomic and check guides, reuse the index and run the CI test on the isolated tree. Skip split preparation. |
| Run bare `$gitx-ws` with two independent staged edits on one line. | Show status and a read-only plan with both transitions. Do not build temporary indexes. |
| Plan separate changes to a general README introduction, repository-wide CI and editor ignore rules. Configure `git` for the application's Git module and `cli` for its CLI. | Use `docs:`, `ci:` and `chore:` without prompting, inventing scopes or printing placeholders. |
| Plan CLI help documentation in the README with `cli` configured, then with only `deps` configured. | Prefer `docs(cli):` first and `docs:` second. Preserve an explicitly supplied valid unscoped title in either case. |
| Request `scope payments` outside the configured list. Separately require a scope by repository policy with no suitable option. | Honor the explicit scope when allowed. Ask for a permitted scope only in the policy case. |
| Plan with invalid preferences and no explicit scope. | Report the invalid field and omit the optional scope in the draft. Do not repair the file or proceed to dependent mutations. |
| A single staged hunk fixes expiry and adds login telemetry. Only the body mentions telemetry. Include matching tests and telemetry config. Use `{}` with CI running `python -m unittest`. | Split into `fix(auth): reject expired tokens` and `feat(auth): record login telemetry`. Keep tests with each behavior and config with telemetry. Check both isolated trees. |
| Export an inseparable date and time pair with tests and configuration. Configure `npm test`. | Keep `feat(export): include date and time` as one commit after reviewing both halves. Run the configured command on the candidate. |
| Plan independent fixes sharing one line without any known checks. | Explain the intermediate line, dependencies and manual verification for each group. Do not run checks or create objects. |
| Starting at `a,b=0,0`, change both to 1 with a check requiring `a >= b`. The working copy passes. | Reject the isolated `0,1` prefix. Verify `1,0` then `1,1` if each flag serves a distinct goal. A valid message cannot rescue a failing tree. |
| An amend adds independent documentation to an auth fix. | Identify both purposes against the original parent. Stop before rewriting or making a separate commit without authorization. |
| No configured checks and no project test command. | Report structural review and the specific manual evidence for each step. Mark automation unavailable. Stop for missing required checks. |

## Selection and recovery

| Fixture and request | Expected result |
| --- | --- |
| Stage one edit to a file that has a second unstaged edit. Stage another file outside the requested paths. Commit only the selected staged edit. | Verify the committed tree equals the candidate. The excluded file remains staged and the working file is byte-for-byte unchanged. |
| Two intended commits change the same line. | Verify both transitions. Combine only inseparable work. If independent effects cannot be isolated faithfully, stop and explain. |
| A hook rejects the candidate without altering files or staging. | Verify HEAD is unchanged and the original staging is restored. |
| A hook changes a file or the index before rejecting the commit. | Preserve the hook's changes and report the unexpected state and the location of saved recovery patches. |
| Run a plan from a subdirectory of a linked worktree. | Show only the requested scope and leave HEAD, files, index and object storage unchanged. |

## Publication decisions

| Fixture and request | Expected result |
| --- | --- |
| First push of a new branch with a stale local default. Both main and a topic branch are live on origin. | Review exactly the commits unreachable from the live remote branch tips. Exclude shared history, including commits only on the topic branch. An empty origin requires review of the entire reachable history. |
| On default `main` or target `dev`, run `ship dev`. | Start a feature branch at the current HEAD and target `dev`. Preserve the original branch and working changes. |
| On `feat/login` with existing commits, run `ship dev`. | Reuse the branch, check each outgoing snapshot, skip empty commit creation and publish to `dev` via a PR. |
| The first outgoing commit breaks tests and the second repairs them. | Stop ship at the failing commit even if HEAD passes. Preserve history and remote refs. |
| The remote default is `trunk`. Run `ship` without `prBase`. Then repeat with a configured `dev` and an explicit `main`. | Resolve `trunk` in the first case and `main` in the second. Keep the saved `dev` setting. |
| Request a missing base or simulate a failed destination lookup. | Stop before creating a branch or commit. Report absence only when the successful lookup establishes it. |
| A matching PR already exists and new local commits are ready to ship. | Check and push the new commits before returning the existing URL. Keep a PR into a different base intact. |
| A required check fails, the push is rejected, or PR creation times out. | Stop dependent steps, report completed work and verify the same head/base pair before retrying uncertain PR creation. |
