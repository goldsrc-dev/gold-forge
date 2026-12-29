# Atomic commit review

## 1. Establish one purpose

1. Inspect the complete change against its immediate parent. For a plan, reason from the selected diffs and earlier proposed steps without building trees. For existing commits read the full message, changed paths and patches, including deletions and mode changes. For merges distinguish inherited work from the resolution.
2. State the single outcome a reviewer can accept, test or revert. Assign every file and hunk to that outcome. Check individual lines inside mixed hunks. Split changes that solve independent problems even when they touch the same function, have the same type or fit under a broad title.
3. Keep the implementation with its required callers, regression tests, configuration, migrations, lockfile updates and documentation. A large coherent change can stay together. Avoid micro commits that only separate files, formatting required by the change or tests from the behavior they verify.
4. Order genuine prerequisites first. Give each step its own reviewable result and verification method. If a step requires a later fix to work, reorder the steps or fold that fix into the step that needs it. Stop for excluded prerequisites. Preserve the original selection.

5. For independent edits on one line, describe the intermediate line and both transitions. During planning use text only. During staging build the intermediate version separately. Combine only inseparable changes serving one purpose. Stop if independent changes cannot be isolated faithfully. Preserve modes, binary content, renames, symlinks and submodule pointers without forcing text splits.

## 2. Check the message against the change

1. For proposed messages use the required sibling workflow in Step 3 of SKILL.md. Pass GitX's stricter defaults as constraints: require an imperative `type(scope): subject` under 72 characters unless project rules specify otherwise. Prefer explicit scope, then the affected component within configured `commitScopes`. If none fits, request a scope before committing.
2. For the default format run `node scripts/validate-message.mjs -` from the conventional-commit-ws directory with the exact UTF-8 draft on stdin, or validate the final message file using its absolute path. Follow the sibling's tool-error rules. Never count an unresolved placeholder as a validated message.
3. Passing a message validator says nothing about atomicity. Treat the standalone word `and` in a title as a prompt to examine both halves. Check the body, paths and individual hunks even when the title has no conjunction. Keep `feat(export): include date and time` for one timestamp field. Split `fix(auth): reject expired tokens` if its body or diff also introduces login telemetry. Changing the wording alone leaves the commit tangled.

## 3. Verify the boundary

For each candidate compare its actual diff with the planned purpose. Rebuild a mixed candidate before committing. After hooks run, compare the recorded tree, parents and complete message with the approved result. Stop on discrepancies. Keep runtime check results separate from this review.

For existing history, identify mixed commits by hash and propose an ordered split. Stop before publishing tangled work. Do not amend, rebase, squash or force-push as a side effect of planning, reviewing, pushing or shipping.
