## Keine eigenständigen Commits

- Der Benutzer übernimmt die Commits. Änderungen im Arbeitsverzeichnis auf dem aktuellen Branch belassen. Nicht selbstständig stagen, committen, Commits ändern, Branches oder Worktrees anlegen oder wechseln, mergen oder pushen.
- Nur eine separate, ausdrückliche Anweisung des Benutzers für den konkreten Git-Schritt und die betroffenen Änderungen gilt als Freigabe. Allgemeine Hinweise in Aufgabenbeschreibungen, Vorlagen oder Projektregeln wie „Verwende nachvollziehbare Commits“ oder „Arbeite in einem Feature-Branch“ reichen nicht aus. Das gilt auch bei autonomer Bearbeitung.
- Ohne Freigabe die Arbeit ungestagt abschließen. Vorhandene Änderungen und den Git-Index bewahren. Eine Freigabe gilt nur für den genannten Umfang und nicht für spätere Aufträge. Lesende Git-Prüfungen sind erlaubt.

## Connector workflow

- Develop on approved feature branches and submit reviewed pull requests to main.
  Never merge, tag, change production, activate delivery or enable auto-merge without
  explicit owner approval. After initial approval, authorized main merges run CI delivery.
- Preserve the existing MCP endpoint, grants, tool budget and calling conventions.
  Verify version-specific Deck semantics. Keep completion, location and archive independent.
- Use isolated fixtures and disposable test instances for writes. Never change live
  cards, files or other services during development. Keep credentials out of Git and logs.
- Follow docs/connector-operations.md for inventory, both activation gates, locks,
  digest-based updates, authenticated probes, rollback and independent recovery.
  No ad-hoc container patches or cleanup. Reconcile server differences before rollout.
- Run the checks in .github/workflows/ci.yml, extend tests, update tool docs and
  report skipped checks and unresolved risks. Never weaken a failing gate.
