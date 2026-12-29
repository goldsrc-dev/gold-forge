# Ship workflow

`gitx-ws ship [base]` takes finished work through checks, commits, push, and PR creation. The argument is always the destination branch: `gitx-ws ship dev` means `<source> → dev`. It does not mean creating or switching to a source branch named `dev`.

## 1. Resolve the destination before changing work

- Require a normal working-tree repository, a named current branch, a remote named `origin`, and an authenticated `gh` CLI for the GitHub repository identified by `origin`. Scope GitHub queries and PR creation to that repository rather than relying on an unrelated CLI default. Explain missing prerequisites before creating branches or commits.
- Stop for detached HEAD, an unborn branch, unresolved entries, or an unfinished merge/rebase/cherry-pick/revert/apply operation. Do not run conflict resolution automatically as part of shipping.
- Load and validate project preferences as directed by `SKILL.md`. Resolve the PR base in this order: explicit argument, configured `prBase`, then the remote default branch. Discover the remote default using `gh repo view <owner/repo> --json defaultBranchRef`. Ask if no base can be determined. Validate the chosen base as a literal branch name and verify the exact branch exists on `origin`. Do not create a missing base or fall back to another branch. Reject ambiguous extra arguments rather than interpreting them as a second command.
- Resolve the default branch even with an explicit base so it can be distinguished from a feature branch. If the GitHub default-branch query is unavailable, use `git ls-remote --symref origin HEAD` to verify the remote HEAD target for the same repository. A local `origin/HEAD` can help diagnose a stale default and needs live corroboration for publication. If the default still cannot be established, ask before deciding whether to reuse the current branch. Refresh the relevant remote refs for comparison; fetching is part of ship's publication preparation. Do not pull, merge, rebase, or overwrite local branches during this step. A failed remote query leaves the state unknown.
- On retry reuse the original selection and exclude unrelated leftovers. If that selection is unknown, clarify before committing more changes. Inspect selected changes, source commits, and the diff relative to the resolved remote base. Freeze the Step 3 selection before creating a branch. Exclude all unselected edits. A ship request publishes all commits on the source branch that are absent from the target, not just commits created during this invocation. Explain the outgoing scope, especially when the chosen base differs from the default branch.

## 2. Select the source branch

- If there are neither selected changes nor a meaningful outgoing diff, return the matching open PR if one exists, otherwise report that there is nothing to ship. Do not create an empty branch, commit, or PR.
- When the current branch is the default branch or equals the resolved base, create a feature branch at the current HEAD using the Branch section of the operations guide. Preserve existing local commits and working files; do not switch to the target base or reset the original branch. Derive the name from the selected changes or outgoing commits. Otherwise reuse the current feature branch.
- Show the resulting `<source> → <base>` relationship. Never push the default/base branch as the source of this workflow. If branch creation fails, stop before committing or publishing.
- Compare the source with its existing branch on `origin`, if present. If a normal push would require integrating remote source commits, stop and explain that blocker. Divergence from the PR base alone is normal for a feature branch; stop when actual merge conflicts or a known repository requirement make integration necessary. Do not infer conflicts solely from ahead/behind counts.

## 3. Check and commit

- Enumerate existing outgoing commits with `git rev-list --reverse --topo-order refs/remotes/origin/<base>..HEAD` after refreshing the base. Before publishing, apply the atomic review and isolated checks linked in SKILL.md to each commit in dependency order. Compare against its own parent and inspect merge resolutions against the relevant parents. A passing tip cannot validate earlier steps. Stop on a mixed commit and propose a repair without rewriting history.
- For selected uncommitted work, use Step 3 for each proposed commit, including a single candidate with excluded edits. Check each tree once and confirm that the resulting commit matches it.
- Stop publication on a failed check or an unavailable required check; do not offer to publish anyway automatically. If no relevant checks are defined, proceed and state that clearly. Never report checks as passed when they did not run.
- Create each selected commit only after its applicable checks pass or the absence of relevant checks is documented. Skip commit creation when there are no selected changes. Preserve excluded files and staging; report any work left uncommitted. Do not repeatedly commit leftovers that were outside the initial selection.
- Verify that hooks or other processes have not changed the validated snapshots. On unexpected changes stop for review before revalidation. Verify the resulting outgoing diff is nonempty and appropriate for the resolved base.

## 4. Push and open the PR

- Query for an **open** PR in the `origin` repository matching the head repository, source and base. A closed/merged PR or one targeting a different base is not a match. Do not retarget or reopen it automatically.
- Follow Pull or push in the operations guide. Push the source branch to the same-named branch on `origin`, creating its upstream if absent. This step is required even when an open PR already exists and there are new local commits; do not take the standalone Pull requests early-return path. If already up to date, skip the redundant push. Never force-push. If publication fails, stop before creating a PR and report the error.
- After a successful push, return the matching open PR's URL if one exists. Otherwise create a PR with the resolved base explicitly passed as `--base`, the source as `--head`, and the `origin` repository explicitly selected. Follow the shared PR conventions linked in SKILL.md; describe actual outgoing changes and actual checks.
- If PR creation reports a duplicate or its result is uncertain, query for the same open source/base PR before retrying. Do not create duplicates, merge the PR, enable auto-merge, or delete branches.

## Completion and partial failure

Report the source and destination, created commits (or that commits already existed), check results, push result, PR URL, and any uncommitted work that remains. Keep the report proportional to the work.

If the workflow stops, report which stages completed and the next step. Preserve created branches, successful local commits, and pushed commits; do not roll back by deleting work or rewriting history. A retry should inspect the current state, reuse the feature branch and existing commits, and push pending commits or return/create the matching open PR as needed. Never claim the work is shipped until the push and PR are confirmed.
