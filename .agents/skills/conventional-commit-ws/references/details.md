# Body and footers

Explain the trigger, the changed behavior, and its consequences. Avoid a file-by-file diff summary. Wrap prose at 72–80 characters and keep body and footer lines within 100 characters by default.

## Changes that need a body

- **Breaking change** — Explain how to migrate in the body. By default, add `!` after the type or scope and summarize what no longer works in a `BREAKING CHANGE: <incompatibility>` or `BREAKING-CHANGE: <incompatibility>` footer. Conventional Commits allows either marker alone. Follow explicit repository rules when they differ.
- **Security fix** — Describe the affected boundary, the conditions that trigger the failure, and how the change mitigates it. Omit secrets.
- **Data migration** — Explain backward compatibility, any backfill, and rollback constraints.
- **Revert** — Use `revert: <original header>`. Include `This reverts commit <full object ID>.` and the operational reason. Obtain the full ID from `git rev-parse --verify <revision>^{commit}` or the supplied context. Request missing facts instead of inventing them.

For a new revert, the default Git-generated `Revert "..."` header may be ignored by commitlint's default ignore rules. Check `defaultIgnores` and the release parser before relying on it. Use the explicit type for this skill's format. If the original header conflicts with length or case rules, summarize it in the header and preserve the exact original wording in the body.

## Footer block

Separate the footer block from the preceding body or header by one blank line. Keep all footers together on consecutive lines. A trivial change can include footers without a body.

- Use `Fixes #42` for a closing reference and `Refs: PROJ-123` for a related ticket, following the issue tracker's syntax.
- Use `Refs` when the change only relates to the issue. Use a closing keyword only when the change resolves it and the tracker recognizes the syntax.
- Use `Signed-off-by` only for an authorized DCO attestation. Reserve `Co-authored-by` for genuine human contributors. Omit AI attribution trailers, badge text and session links.
- If trailer tooling requires a hyphenated token, use `BREAKING-CHANGE:` after verifying that the project's linter and release parser recognize it.

## Wording

Replace generic claims with the behavior users can observe. For example, replace `improve performance` with `cache parsed schemas` and `quick fix` with `reject empty tokens`. Preserve the spelling of code identifiers and quote them with backticks where needed.

Start the body with the trigger and reason for the change. Remove narration such as `This commit updates`, first-person status notes, and filler such as `seamlessly` or `robust implementation`. Name the guard, limit or behavior that makes the claim concrete.
