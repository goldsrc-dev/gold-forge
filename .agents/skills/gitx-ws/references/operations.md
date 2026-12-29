# Branch operations

## Branch

1. Require an existing commit. Keep explicit names. Otherwise infer a prefix from preferences or the commit type and append a concise kebab-case topic. Reject leading dashes and checkout shorthand. Require `git check-ref-format --branch <name>` to return the literal name.
2. Check `git show-ref --verify --quiet refs/heads/<name>` and, when origin exists, `git ls-remote --exit-code --heads origin refs/heads/<name>`. Only exit 1 locally or 2 remotely means absent. Stop on query errors or collisions.
3. Run `git switch -c <name>` at the current HEAD and verify branch identity and preservation of pending edits. For branch check, continue to the checks guide in Step 2 of SKILL.md.

## Pull or push

1. Require a named branch with HEAD and verify the intended origin. Inspect tracking and push configuration. Resolve conflicting destinations before proceeding.
2. For pull require clean status and a verified origin upstream or explicitly selected origin branch. Run `git pull --ff-only origin refs/heads/<remote-branch>`. On divergence stop unless rebase was requested. For an authorized rebase use `git pull --rebase origin refs/heads/<remote-branch>`. Report conflicts and resolve only within scope.
3. For push, inspect `git remote get-url --push --all origin` privately. Require a single intended push URL, matching fetch repository and no mirror mode. Query `git ls-remote --exit-code --heads origin refs/heads/<branch>`. Treat only exit 2 as absent. Stop on query failure.
4. Review outgoing commits with the atomic review from SKILL.md before pushing. Preserve history and stop on tangled work.
   - Existing destination — require its verified tip to be an ancestor of HEAD. Review `git rev-list --reverse --topo-order <tip>..HEAD`. Recheck the tip after fetching missing history.
   - New destination — obtain live branch tips with `git ls-remote --heads origin`. Feed `HEAD` followed by one `^<object-id>` per distinct verified tip, one revision per line, to `git rev-list --reverse --topo-order --stdin`. Review the returned commits. A successful empty list of remote branches includes all history reachable from HEAD. Never substitute a stale local default. If objects are missing, fetch the relevant branches when authorized and verify the tips again. Stop if ancestry remains uncertain.
   - For ship, also cover the entire PR range specified in the ship guide. Reuse verified results for unchanged commits.
5. Push a fast-forward or new branch with `git push --no-follow-tags --recurse-submodules=no origin HEAD:refs/heads/<branch>`. Insert `-u` before origin only when tracking is absent. Verify the remote ref matches HEAD. On rejection preserve both histories and report the blocker.

## Resolve

1. Identify an active merge or rebase via operation markers. Exclude mail apply, cherry-pick and revert. Inspect `git ls-files --unmerged` and compare base and both sides, accounting for reversed roles during rebase and absent stages for deletions.
   - Trace the intent of conflicting edits through the operation's source commits. During a rebase inspect `git rebase --show-current-patch` when the commit being replayed is unclear. For a merge, inspect HEAD and the commits recorded in `MERGE_HEAD`. Use the resolved metadata path in linked worktrees.
2. Preserve compatible intent, clarify incompatible changes, then stage each resolved path explicitly. For partial resolution verify only the requested paths, report remaining conflicts and stop. Otherwise verify no unmerged entries remain and inspect the entire staged diff for conflict markers and unrelated edits.
3. Follow the checks guide in Step 2 of SKILL.md. Continue the identified operation with `git merge --continue` or `git rebase --continue` only if authorized and checks permit. Reinspect status after each continuation. Stop on unexpected changes or an empty patch requiring a skip decision.
