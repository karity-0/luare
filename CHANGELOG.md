# Changelog

## Unreleased

### Static analysis
- Distinguish formatting, unsupported inputs and recovery candidates in the desktop and Discord interfaces.
- Recover supported single-entry ordered control-flow trees. Identify register VM dispatchers from syntax and retain the original source when opcode semantics are unresolved.
- Add five reproducible Prometheus fixtures generated from authored source.
- Lift supported standalone register programs and show partial functions for embedded dispatchers. The [local build symbol tool](tools/README.md#register-vm-recovery) can supply missing strings from an owner's matching build.

### Local server and Discord
- Check the local Host header on GET and POST.
- Require Linux or WSL2 isolation for Discord static deobfuscation. Rebuild isolated workers before upgrading. Windows bot hosts also need the [WSL environment](discord-bot/README.md#runtime-and-updates).
- Queue up to three waiting analyses, limit each user to one outstanding request and enforce a five-second cooldown. Warn at startup if the user list is empty.

### Maintenance
- Move flow templates to UI assets and separate environment profiles and offline HTTP snapshots from the logger entry point.
- Group logger tests by feature while retaining the unittest entry points.
- Pin direct dependencies and document [measurement and recovery workflows](tools/README.md#measurement-and-recovery).

## 2.2.0

The baseline for these changes is commit `b7f79d2`.
