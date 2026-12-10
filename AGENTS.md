# Project Agent Guidelines

## Mandatory Pre-Commit Audit (Anti-Drift Gate)
Before reporting a task as complete or creating a commit, you MUST perform all checks below:
1. Re-read every numbered requirement in the user's prompt one by one.
2. Run `git diff` (and `git status`) and map each requirement to the exact file and line range changed. If any requirement was skipped or only partially edited, fix it before proceeding.
3. Never delete or bypass existing GPL / nonfree license isolation rules (`--license gpl` / `--license nonfree`), curated-shader compliance gates, or verification scripts.
4. Run relevant offline checks before committing (e.g., `python3 tests/test_offline.py` — or `python.exe .\tests\test_offline.py` on Windows — plus `scripts/verify_build.py` / `scripts/Verify-WindowsBuild.ps1` when build, overlay, or shader scripts are touched) and report exact pass/fail output.

## Repository-Specific Guardrails
- **Encoding & Line Endings (enforced by `tests/test_offline.py`):**
  - `.ps1` files (`scripts/Sync-MpvShaders.ps1`, `scripts/Verify-WindowsBuild.ps1`): UTF-8 **with BOM** + **CRLF**.
  - All other text files (`.py`, `.sh`, `.yml`, `.md`, `.json`, `Dockerfile.*`, `LICENSE*`): UTF-8 **without BOM** + **LF**.
- **Locked Toolchain Files:** Do NOT modify `docker/Dockerfile.toolchain`, `scripts/build-toolchain.sh`, `scripts/check_toolchain_updates.py`, or `toolchain.lock.json` unless explicitly instructed by the user (modifying the Dockerfile or toolchain build script invalidates `definition_sha256` in `toolchain.lock.json`).

## Git Commit & Attribution Rules
- NEVER modify `git config user.name` or `git config user.email`.
- NEVER invent unverified `@users.noreply.github.com` addresses.
- Append ONLY the git trailer(s) matching the tool/harness actually executing this session (separated by a blank line at the end of the commit message).
- NEVER copy multiple tools' trailers from the reference table into a single commit unless the user explicitly lists multiple co-authors for that commit.

### Approved Trailer Reference (Use ONLY Your Own Identity)
- **OpenCode (Meta Muse Ember 1.1)**:
  Co-authored-by: opencode-agent[bot] <219766164+opencode-agent[bot]@users.noreply.github.com>
  Co-authored-by: Meta Muse Ember 1.1 <noreply@meta.ai>
- **Google Antigravity**:
  Co-authored-by: Antigravity (Google DeepMind) <noreply@google.com>
- **Gemini CLI**:
  Co-authored-by: gemini-cli[bot] <218312386+gemini-cli[bot]@users.noreply.github.com>
- **OpenAI Codex (Local CLI / Connector)**:
  Co-authored-by: chatgpt-codex-connector[bot] <199175422+chatgpt-codex-connector[bot]@users.noreply.github.com>
