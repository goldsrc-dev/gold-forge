# Type, scope, and header

Use this selection guide when the project follows the conventional preset.

| Type | Pick for | Example |
| --- | --- | --- |
| `feat` | New user-facing capability | `feat(auth): add passkey support` |
| `fix` | Incorrect behavior | `fix(cart): reject negative quantities` |
| `perf` | Faster execution or lower resource use | `perf(search): cache compiled patterns` |
| `refactor` | Restructuring with unchanged behavior | `refactor(core): extract token validator` |
| `revert` | Undoing an earlier change | `revert: feat(auth): add passkey support` |
| `build` | Dependencies, bundlers or packaging | `build(vite): enable source maps` |
| `chore` | Maintenance and repository housekeeping | `chore(deps): bump vite to 6.1.0` |
| `ci` | Automation and pipelines | `ci(github): add node 22 to test matrix` |
| `docs` | Documentation alone | `docs(api): document pagination` |
| `style` | Formatting with no logic change | `style: format imports` |
| `test` | Tests alone | `test(auth): cover expired tokens` |

Match local dependency conventions such as `build(deps)` or `chore(deps)`. Name the subsystem, such as `auth` or `api`, in the optional scope. Use file paths as scopes only if project rules call for them. Omit the scope for broad changes and avoid repeating it in the subject.

For release impact, check the project's release configuration. Typical mappings include `feat` to MINOR and `fix` or `perf` to PATCH. Flag a breaking change for a potential MAJOR release regardless of type. Verify how the release tool handles reverts and pre-1.0 versions before promising a bump.

## Diagnose hook and commitlint findings

Identify the failed command in the hook or CI output. Husky can run both staged-code checks and message checks. For a code check in `pre-commit`, inspect the reported test, linter or formatter failure and recheck the index after any hook changes. For `commit-msg` or CI commitlint, read the rule name and apply the project's configuration to the rejected message. Check for a custom parser preset before changing ticket placement or assuming the default type list applies.

| Finding | Correction |
| --- | --- |
| `type-empty` or `type-enum` | Start with a supported type. Move any ticket prefix out of the type. |
| `subject-empty` | Supply a concrete action after the colon and one space. |
| `subject-case` | Put the lowercase imperative verb first and preserve the spelling of proper nouns and acronyms after it, as in `add GraphQL endpoint`. Prefer a footer for tickets. If required in the subject, append `(PROJ-123)` or use a backtick-quoted ticket before the verb if accepted locally. A bare capitalized name or key before the verb can trigger the rule. |
| `header-max-length` | Count the entire first line including type, scope and punctuation. Move detail into the body. The preset's 100-character limit is distinct from the skill's shorter drafting limit. |
| `subject-full-stop` | Remove the final period from the header. |
| `body-leading-blank` or `footer-leading-blank` | Insert a single blank line before the affected section. |

Use the offline validator for the skill's default header syntax, supported types, initial case, punctuation, line lengths, section spacing and breaking markers. Check meaning, imperative mood, accuracy, and project-specific rules separately. A passing offline check cannot predict every hook result.
