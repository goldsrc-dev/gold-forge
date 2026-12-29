# Same-file commit splitting

Use the frozen selection and ordered groups from Step 3 of SKILL.md. Retain the original HEAD or unborn state, index, working diffs and selected target. Preserve staged changes outside scope and all unselected working edits.

## Prepare a commit without changing working files

Use temporary indexes and tree-to-tree patches to prepare exact snapshots. Do not use whole-file `git add`, checkout, stash, or reset on the user's working tree to stage a partial group. Do not mutate an index containing unresolved entries; finish resolving the operation first. Stop if another process changes HEAD, the index, or relevant working files after inspection.

For each approved group:

1. Stop for unsupported index state such as intent-to-add or sparse entries that cannot be preserved. Record the real index tree with `git write-tree` as `I`. Keep the original staged and unstaged diffs as recovery evidence in a private temporary directory; they can contain private content. Resolve index paths using absolute metadata resolution `$(git rev-parse --path-format=absolute --git-path index)` for full linked-worktree support. Do not print raw recovery diffs containing secrets.
2. Use a fresh, initially nonexistent absolute path inside the private temporary directory for each temporary index. Set `GIT_INDEX_FILE` only on individual preparation commands. Initialize the candidate index with `git read-tree HEAD`, or `git read-tree --empty` on an unborn branch.
   - For working-tree selection with a terminal and no excluded edits in the selected files, use interactive hunk staging in that temporary index with `git --literal-pathspecs add -p -- <file>`. Split hunks with `s` or edit the patch with `e` when necessary. Inspect the resulting cached diff. Use the patch route for untracked files or when the source differs from the working file.
   - For staged selection, derive the patch from the saved staged contents. For noninteractive selection, build a patch from the approved source. Apply only the current group's patch to the temporary index with `git apply --cached --whitespace=nowarn --check <patch>`, then repeat without `--check`.
   - Write its tree as `C`, the candidate commit. Generate patches against the actual current parent and rebuild them after earlier commits when needed.

3. Prepare a second temporary index for the desired real index after this commit, `R`. For staged-only selection, `R = I`: the same indexed contents compared with the new HEAD naturally retain deferred and excluded staging. For working-tree selection, start from `I` and apply the verified parent-to-C patch (export it from the candidate index with `git diff --cached --binary --full-index --no-ext-diff --no-textconv --no-renames`) to its selected paths, which have no staged changes under the selection rule. This records newly committed edits without disturbing staged paths outside the selection. Write the resulting tree as `R`.
4. From the worktree root run `python <skill-dir>/scripts/prepare-transitions.py <I> <C> <R> <new-private-directory>` with full tree IDs and a fresh directory outside the worktree. Use verified `candidate.patch` (I to C) and `restore.patch` (C to R) only on success. Skip empty patches throughout, including recovery. If compatible Python is unavailable, generate both with `git diff --binary --full-index --no-ext-diff --no-textconv --no-renames --output=<patch> <from-tree> <to-tree> --`. Apply them sequentially with `git apply --cached --whitespace=nowarn <patch>` in a temporary index initialized to I, verifying C then R with `git write-tree`. Stop on any mismatch.
5. Recheck the captured repository state. Apply the `I` → `C` patch to the real index with `git apply --cached --whitespace=nowarn --check`, followed by `git apply --cached --whitespace=nowarn`. Confirm `git write-tree` equals `C`. Inspect the entire staged diff for unintended paths, whitespace errors, missing prerequisites, and accidental secrets. Unselected staged changes are temporarily absent from this candidate and must be restored after the attempt.
6. Return to Step 3 items 5 and 6 of SKILL.md once. At the restoration point resume here without repeating the commit. Confirm expected parents, commit tree C and unchanged index tree C. Check and apply the saved C → R patch to the real index using the same options as step 5. Verify tree R.
7. Confirm working files are unchanged and review the remaining staged and unstaged diffs before proceeding. Keep recovery files until preservation checks pass. Stop on unexpected changes, rather than automatically overwriting new work or retrying the commit.

The temporary indexes are preparation tools; committing uses the real index so normal Git hooks run in their usual environment. Keep `GIT_INDEX_FILE` scoped to individual preparation commands, never exported across the commit workflow. Do not replace the real index by copying a temporary one over it, which can discard index metadata.

In Bash or Zsh, prefix a single command with `GIT_INDEX_FILE="$candidate_index" git ...`. In PowerShell, pass the override through a child process environment or save the existing value and restore it in `finally`. Before changing real staging or committing, verify that Git resolves the expected worktree index. If the caller already uses an alternate index, identify which index the request is meant to modify before starting.

Treat any failed patch applicability check as a mismatch to investigate. Avoid `--3way` or forcing the patch through. Rebuild from the verified trees when the approved selection is still valid.

## Failures and recovery

1. Reinspect HEAD, index, and working files after every failure. If failure occurred during preparation or the index still equals I with unchanged HEAD, leave the real index untouched and stop. If the original HEAD and files are unchanged and the index still matches C exactly, reverse the saved I → C patch using `git apply --cached --reverse --whitespace=nowarn --check <patch>` followed by the same command without `--check`. Verify tree I.
2. If the expected commit succeeded and files and index C are unchanged, restore R as in step 6. If already restored, verify R and stop. Remove private temporary files only after verification.
3. If a hook or another process changes the index, files, or HEAD, inspect those differences first. Never blindly restore over them, amend the unexpected commit, reset history, or discard hook edits. Report completed commit hashes, what remains, and the recovery file locations when safe automatic recovery is no longer possible. Do not leave excluded staging removed without explaining the state.

## Final verification

Compare the final committed tree with the original selected target on selected paths, including modes and deletions. Confirm no excluded paths entered the commits, deferred groups are exhausted, previously excluded staging remains staged, and unselected working-tree content remains byte-for-byte intact. Report commit hashes and messages, shared-file splits, and validation results.
