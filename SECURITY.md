# Security Policy

## Supported Versions

| Version | Supported |
| :--- | :--- |
| `1.x` | Yes |
| `< 1.0` | No |

## Reporting a Vulnerability

Please **do not** open public GitHub issues for security vulnerabilities.

Instead, report vulnerabilities privately through GitHub's Private Vulnerability Reporting:

- https://github.com/stevene1919/adb_mdns/security/advisories/new

Please include:
- A clear description of the issue and potential impact
- Steps to reproduce or a proof-of-concept
- The integration version and Home Assistant version affected

You can expect an acknowledgment within a few days, followed by a fix and coordinated disclosure once verified.

## Security Model

`adb_mdns` operates strictly locally over Android 11+ Wireless Debugging:
- Mandatory `STLS` negotiation and TLS 1.3 transport (minimum TLS 1.3 enforced; plaintext port `5555` is never used)
- SPAKE2 + Exported Keying Material (EKM) + AES-128-GCM pairing authentication
- Zero cloud or external API dependencies
- Private keys, pairing PINs, MAC addresses, and serial numbers are redacted from Home Assistant diagnostics exports
