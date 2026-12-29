# Pull requests

Use the standalone workflow for `gitx-ws pr [base]`. Ship uses only the shared title, body, and readiness conventions below; its own reference controls publication sequencing and repository selection.

## Standalone workflow

1. Require a remote named `origin`, a named current branch, and a GitHub repository with an authenticated `gh` CLI. If any is unavailable, explain what is missing and do not create a PR.
   Derive `<owner/repo>` from origin and scope every GitHub command to it.
2. Resolve the base in this order: supplied `[base]`, configured `prBase`, then the current default from `gh repo view <owner/repo> --json defaultBranchRef`. For an unavailable default lookup, use the remote HEAD verification in [Ship](ship.md#1-resolve-the-destination-before-changing-work). Validate the literal name with `git check-ref-format --branch <base>` and require identical output. Verify the resolved branch exists on `origin`; do not fall back when a supplied or configured branch is missing. If no base can be determined, ask the user which one to use. Never hardcode `main`.
3. Run `git fetch --no-tags origin refs/heads/<base>:refs/remotes/origin/<base>` and stop on failure. Compare the merge base to HEAD using `git diff refs/remotes/origin/<base>...HEAD`. Stop on missing ancestry or an empty diff. Inspect the working tree, commits, and diff from the resolved base branch to the current branch. Do not include uncommitted changes in the PR. If the current branch is the base branch or has no commits ahead of it, stop and explain why.
4. Check whether an open PR already exists for the same head repository, current branch and resolved base branch. If it does, return its URL and do not create another one.
5. Push the current branch to `origin` when needed. Follow Pull or push in the operations guide and verify the remote source equals HEAD before creation. Never force-push.
6. Generate the title, body, and readiness using the shared conventions below.
7. Create the PR with `gh pr create --repo <owner/repo> --base <resolved-base> --head <current-branch> --title <generated-title> --body-file <private-temporary-file>`, adding `--draft` when required below, and return its URL. On uncertain results repeat the open PR lookup before retrying.

## Title, body, and readiness

Generate a concise PR title from the commits and diff. Fill the PR template linked in SKILL.md with verified changes and actual check results.

Add `--draft` if explicitly requested or if configured `draftPR` is true without an explicit readiness override. Honor explicit or configured ready status where allowed. If neither is set, follow the host policy and use a draft by default in Codex. Do not change an existing PR's readiness merely to match a preference.
