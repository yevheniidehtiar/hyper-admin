# Security Policy

## Reporting a vulnerability

If you discover a security vulnerability, please report it responsibly:

1. **Do NOT** open a public GitHub issue
2. Email the maintainers directly (see `pyproject.toml` for contact)
3. Include a description of the vulnerability, reproduction steps, and potential impact
4. Allow up to 72 hours for an initial response

Before you report, read the [threat model](https://yevheniidehtiar.github.io/hyper-admin/security/)
(`docs/security.md`). It says what counts as a vulnerability in HyperAdmin, what we trust, what
the host application is responsible for, and which reports are not vulnerabilities, with the
reason for each.

## Supported versions

| Version | Supported |
|---------|-----------|
| Latest  | ✅        |
| < Latest | ❌       |

## Security practices

- Dependencies are audited weekly via `pip-audit`
- CI runs security checks on every PR
- Secrets are never committed — use `.env` (gitignored) or a vault
