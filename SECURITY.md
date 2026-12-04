# Security Policy

## Reporting a Vulnerability

If you discover a security vulnerability in Capstan (for example, privilege escalation in `capstan-sys`,
`capstan-audio-route`, or `capstan-radio-autooff`, unsafe parsing of untrusted media/metadata, or leaked
credentials), please report it privately via GitHub Security Advisories on
`https://github.com/z1d0v/capstan/security/advisories/new` instead of opening a public issue.

Please include:
- The affected package or script and version (`VERSION` or `PKGBUILD`).
- Steps to reproduce or a minimal proof of concept.
- Potential impact and any suggested mitigation.

## Scope & Hardware Safety

- Capstan runs on dedicated personal audio hardware with user-extracted vendor firmware. Please never attach
  proprietary Sony firmware binaries, personal credentials, Wi-Fi PSKs, or device serial numbers to bug reports.
- Reports affecting flashing safety or bootloader partition handling are treated with the same priority as
  security vulnerabilities.
