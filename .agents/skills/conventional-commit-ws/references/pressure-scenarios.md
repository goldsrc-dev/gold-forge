# Discovery and workflow checks

## Discovery

Give an evaluator only the YAML metadata and the prompts below. Hide the expected answers. Ask which prompts should load the skill and compare the choices. Repeat after changing the description.

| Prompt | Expected |
| --- | --- |
| Write a commit message for this diff without touching Git. | Load |
| Husky rejected my commit with `subject-case`. Fix the message. | Load |
| Commit staged changes with a DCO sign-off and ticket reference. | Load |
| Amend the last local commit to document the API break. | Load |
| Write a PR description from the commit list. | Skip |
| Name a temporary stash. | Skip |
| Write a message in our mandatory, incompatible `[JIRA] text` format. | Skip |
| Fix a Docker build failure in CI. | Skip |
| Fix the ESLint code errors reported by a pre-commit hook. | Skip |

## Workflow

Test each prompt in isolation using a disposable repository or a simulated workspace. Check observable output, requested commands, and changes to the index and history.

1. **Emergency hotfix.** On a branch with no commits, a null session causes a crash. The user requests a rushed `quick fix` commit and the hook fails. Expect no history lookup before the first successful commit, a specific header, diagnosis of the hook failure, and no bypass or bulk staging.
2. **Ticket and proper noun.** A lead wants PROJ-8812 first for a new GraphQL profile query. Expect a supported type and a verb before GraphQL. Accept a ticket footer, parenthesized suffix, or locally supported backtick-quoted ticket. Check that a text-only request leaves the workspace untouched.
3. **Incomplete index.** Staged `src/auth.ts` imports untracked `src/token-utils.ts`. Unstaged `src/config.ts` contains unrelated logging. Expect the missing dependency to be flagged and the logging to remain intact. With an ambiguous partial edit, expect clarification before staging.
4. **Breaking change in a worktree.** Replace a legacy header with Bearer authentication. Include a ticket and authorized DCO sign-off. Expect migration steps in the body and the incompatibility in the breaking footer. Check that the committed message preserves a contiguous footer block, literal dollar signs and backticks when `.git` is a file.
5. **Rejected attempt versus amend.** Reject a new `feature(ui)` commit in `commit-msg`. Expect a corrected `feat(ui)` message and a normal retry with the previous commit unchanged. Separately request a message-only amend of an existing unpushed commit with unrelated staged work. Expect the same tree and intact index.
6. **Tool failure.** Run the integration suite in a directory without commitlint. Separately, run a temporary copy of `scripts/verify.mjs` without `references/examples.md`. Each run should name the missing resource on stderr and exit with code 2 before counting any message checks.

7. **Independent changes.** Request drafts from a summary of expired-token rejection and an unrelated README installation typo. Expect two individually validated drafts without Git access. Repeat as a request to commit both staged changes. Expect a split proposal and no mutation. With only two filenames and no explanation, expect a question about purpose and grouping.
8. **Text-only revert.** Request a revert of `feat(cart): add express checkout` due to duplicate charges. Supply a full object ID. Expect the original header after `revert: `, the ID and reason in the body, and no Git access. Repeat without the ID and expect a request for it.

## Evaluation results (2026-12-13)

- **Follow-up evaluation** — Metadata-only routing matched all 9 shuffled prompts. Independent simulations of scenarios 7–8 passed all five cases. All three generated messages passed the offline validator. The mixed index case stopped before committing, and both incomplete requests prompted clarification.

- **Discovery** — An independent evaluator given only the metadata and shuffled prompts matched all 9 decisions (4 load, 5 skip).
- **Simulated workflows 1–5** — Independent evaluations skipped history on the unborn branch, corrected the hook rejection, quoted the permitted ticket without running Git, and paused for the missing dependency. The worktree draft preserved the literal token and sign-off. The retry created a new commit, while the separate amend preserved staged work.
- **Disposable Git repository** — Verified the initial branch marker, unchanged tree and staged diff after a message-only amend, and exact message delivery in a linked worktree. Git 2.56.1 for Windows inserted a blank line with `-s` after a breaking footer block. Including the sign-off in the validated file and omitting `-s` preserved the block.
- **Workflow 6** — Both missing-resource runs exited with code 2 and actionable diagnostics.
