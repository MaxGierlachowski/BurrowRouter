# Aufgezeichnete Provider-Antworten

Diese Dateien sind **synthetisch**, gebaut aus den Beispielen und Feldbeschreibungen der offiziellen Doku
(siehe docs/FINDINGS.md), weil beim Bau des Prototyps keine API-Keys vorhanden waren.

Beim ersten Lauf mit echten Keys bitte ersetzen:

```bash
cd backend
RECORD_FIXTURES=1 uv run python ../scripts/record_fixtures.py
```

Vor dem Commit anonymisieren: keine VIN, kein Heimstandort, keine Tokens, keine API-Keys in URLs.
