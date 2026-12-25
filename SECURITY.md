# Security checks

Model tools block credential names, sensitive directories and private chat/history
files. Text and image reads share this policy; external reads require approval.
Filename matching is a heuristic and cannot detect secrets in arbitrary files.
Shell commands approved by the user can access files with that user's permissions.

Writes are confined to the real `out/` directory. Symlink components and hardlinked
output files are rejected. Input history is created with mode 0600, and existing
history permissions are tightened before use. Launches start a new chat; saved
conversations are loaded only when selected explicitly.

Remote OpenAI-compatible endpoints require HTTPS. HTTP is allowed only for
localhost and loopback IP addresses. Credentials embedded in URLs are rejected.

## Dependency exception D01 — reviewed 2026-12-25

Pillow 13.0.0 is affected by
[GHSA-rr9w-vmjp-9cg9](https://github.com/advisories/GHSA-rr9w-vmjp-9cg9)
(CVE-2026-137940). The advisory lists no patched version at review time.
The application does not invoke ImageMath, whose integer division/modulo causes
the reported crash. This does not make the dependency itself patched.

CI reports the complete dependency audit on pushes, pull requests and weekly.
The blocking audit temporarily excludes only this advisory; other findings fail
the job. Once an upstream fix is released, update Pillow and uv.lock and remove
the exception from `.github/workflows/checks.yml`.

CI also scans Git history with Gitleaks and redacts detected values in logs.
