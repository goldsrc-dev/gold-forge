# Conventional Commit Examples

Real-world examples mapping code contexts and diffs to linter-compliant Conventional Commit messages.

---

### Example 1: Security Bugfix with Timing Attack Mitigation

**Input Context & Diff:**

- **File**: `auth/token.py`
- **Diff snippet**:

  ```diff
  - return token == secret_key
  + return hmac.compare_digest(token, secret_key)
  ```

- **Context**: Ticket SEC-402. Direct string equality leaked timing differences, allowing potential side-channel secret recovery.

**Output:**

```text
fix(auth): use constant-time comparison for token verification

Direct string comparison leaked execution timing during token checks,
allowing potential side-channel extraction of secret keys. Replace
with constant-time equality check.

Fixes: SEC-402
```

---

### Example 2: Breaking Change Feature with API Deprecation

**Input Context & Diff:**

- **File**: `src/middleware/auth.ts`, `openapi.yaml`
- **Diff snippet**:

  ```diff
  - const token = req.headers['x-auth-token'];
  + const authHeader = req.headers['authorization'];
  + const token = authHeader?.startsWith('Bearer ') ? authHeader.slice(7) : null;
  ```

- **Context**: RFC-89. Dropping the legacy custom auth header across all v2 endpoints.

**Output:**

```text
feat(api)!: switch authorization header to Bearer scheme

Remove support for legacy 'X-Auth-Token' header across all v2 endpoints.
Clients must migrate to 'Authorization: Bearer <token>' to align with RFC 6750.

BREAKING CHANGE: The 'X-Auth-Token' header is no longer accepted.
Refs: RFC-89
```

---

### Example 3: Revert Commit via `--no-commit`

**Input Context & Diff:**

- **Action**: Production incident rollback of commit `7a8b9c0d1e2f3a4b5c6d7e8f9a0b1c2d3e4f5a6b` (`feat(payments): add crypto provider`).
- **Trigger**: Payment gateway timeouts under peak load.
- **Git workflow**: `git revert --no-commit 7a8b9c0d`

**Output:**

```text
revert: feat(payments): add crypto provider

This reverts commit 7a8b9c0d1e2f3a4b5c6d7e8f9a0b1c2d3e4f5a6b.

The provider timed out during peak transaction volume.
Revert until upstream latency stabilizes.

Refs: INC-8821
```

---

### Example 4: Subsystem Improvement with Ticket Reference & DCO Sign-off

**Input Context & Diff:**

- **File**: `pkg/storage/s3.go`
- **Diff snippet**: Added exponential backoff and jitter to client retry logic.
- **Context**: Open source project requiring DCO (`-s`). Linear issue ENG-1044. Multiple trailers must form a single contiguous block.

**Output:**

```text
perf(storage): add exponential backoff and jitter to S3 retries

Fixed retry intervals caused thundering herd contention against S3
endpoints during transient network partitions. Implement full jitter
backoff algorithm to distribute retry traffic.

Fixes: ENG-1044
Signed-off-by: Alex Rivera <alex.rivera@example.com>
```

---

### Example 5: Trivial Subject-Only Maintenance

**Input Context & Diff:**

- **File**: `README.md`
- **Diff snippet**: Fixed local port number typo in docker-compose instructions.
- **Context**: Documentation correction, non-functional, obvious change without footers.

**Output:**

```text
docs: fix docker-compose port number typo in README
```

---

### Example 6: Trivial Change with Issue Trailer (No Body)

**Input Context & Diff:**

- **File**: `docs/install.md`
- **Diff snippet**: Fixed broken hyperlink to Node.js LTS download.
- **Context**: Closes GitHub issue #42. A body is unnecessary because the change is obvious, but the issue footer is required.

**Output:**

```text
docs: fix broken download link in installation guide

Fixes #42
```

---

### Example 7: Ticket Identifier in Subject Line (Compliant Formats)

**Input Context & Diff:**

- **Context**: Team convention requires ticket ID `PROJ-123` directly in the subject line.
- **Pitfall**: A bare ticket before the verb can trigger `subject-case`.

**Output (Option A - Parentheses after verb/noun):**

```text
feat(auth): add passkey authentication (PROJ-123)
```

**Output (Option B - Wrapped in backticks):**

```text
feat(auth): `PROJ-123` add passkey authentication
```
