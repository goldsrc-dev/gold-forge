# Deliver the validated message

Prefer a single UTF-8 file without a byte order mark for multiline text. Validate that exact file and pass it to Git with `-F`. In worktrees and submodules, `.git` can be a file. Use an OS temporary file. If a Git-managed path is needed, resolve it with `git rev-parse --git-path <name>` and keep the resulting path quoted. Avoid overwriting Git's existing message files.

## Authorized DCO sign-off

Verify the author and committer identities. Include the committer's sign-off exactly once.

- If other footers are present, place `Signed-off-by: Name <email>` directly below them before validation. Using `-s` with `BREAKING CHANGE:` can introduce an extra blank line.
- If the file already includes the sign-off, omit `-s`. If the file has no footers, use `git commit -s -F <message-file>`.
- Check that the final commit has one contiguous footer block.

## File-based examples

Run these examples only for an authorized new commit. Set `validator` to the path of the skill's `scripts/validate-message.mjs`. Adapt the example message to the staged change and apply the project's configured checks before committing.

### PowerShell

Use a single-quoted here-string to preserve literal dollar signs and backticks. Keep the closing delimiter at column zero. Use the PowerShell syntax below when the active shell is PowerShell. POSIX heredocs require a compatible shell.

```powershell
$messageFile = [System.IO.Path]::GetTempFileName()
try {
    $message = @'
fix(config): preserve literal environment placeholders

Keep `$PORT` intact until the deployment step expands it.

Fixes #42
Refs: OPS-11
'@
    [System.IO.File]::WriteAllText($messageFile, $message, [System.Text.UTF8Encoding]::new($false))
    node $validator $messageFile
    if ($LASTEXITCODE -ne 0) { throw 'Message validation failed' }
    git commit -F $messageFile
    if ($LASTEXITCODE -ne 0) { throw 'Commit failed. Inspect the hook output and index.' }
} finally {
    Remove-Item -LiteralPath $messageFile
}
```

### Bash or Zsh

Quote the heredoc delimiter to disable expansion. Use a subshell to scope cleanup.

```bash
(
  message_file=$(mktemp) || exit 1
  trap 'rm -f "$message_file"' EXIT
  cat > "$message_file" <<'EOF' || exit 1
fix(config): preserve literal environment placeholders

Keep `$PORT` intact until the deployment step expands it.

Fixes #42
Refs: OPS-11
EOF
  node "$validator" "$message_file" && git commit -F "$message_file"
)
```

## Other delivery methods

- In Windows CMD, pass a prepared file with `git commit -F "path/to/message.txt"`.
- For a subject-only message without shell-sensitive text, use one safely quoted `-m` argument.
- Git inserts a blank line between separate `-m` arguments. If using `-m`, pass the entire footer block as one argument with actual newlines.

For an already validated message in Bash or Zsh, the subject, one body paragraph and both trailers can be sent as follows.

```bash
git commit -m 'fix(auth): reject expired tokens' \
  -m 'Reject expired sessions during the initial token check.' \
  -m $'Fixes #42\nRefs: AUTH-7'
```
