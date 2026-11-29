# Fortschritt

## M0 Phase 0, Gerüst, Mocks (erledigt)
FINDINGS geschrieben, Polestar Bibliothek im Quellcode geprüft, `scripts/smoke_polestar.py`, Mock-Provider mit Fixtures für
Wien, Graz, Maribor, Zagreb, Linz, Salzburg, München, `/health`.

## M1 Fahrzeugstatus (erledigt, echter Lauf offen)
`GET /vehicle/status` mit Snapshot-Cache (10 min, manuell 60 s), Backoff, Circuit Breaker, manuellem SoC, Battery-Stream.
Startbildschirm mit Akku-Widget. Offen: Test mit eurem Polestar 4.

## M2 Routing und Plan-Screen (erledigt)
TomTom LDEVR Provider (Vertragstest gegen dokumentationsbasierte Fixture), Legs, fixierte Stopps, Machbarkeit,
Plan-Screen mit Google Karte und Timeline.

## M3 Ladesäulen (erledigt)
Google Places (live) und Open Charge Map (statisch), Deduplizierung, Verfügbarkeit mit Alter, Ersetzen belegter Stationen,
Stationsdetail. ladestellen.at bewusst nicht (FINDINGS 4).

## M4 Assistent (erledigt)
Tools, Systemprompt, Limits, Zahlenprüfung, Diff, Übernehmen und Verwerfen. Live-Test mit Anthropic nur mit Key
(`RUN_LIVE_TESTS=1`), hier nicht gelaufen.

## M5 Übergabe und Live-Modus (erledigt)
Maps Links mit Aufteilung in Teile, „nur nächster Stopp“, Live-Vergleich SoC gegen Prognose, Banner, Replan ab Position.

## M6 Härtung (erledigt soweit ohne Keys möglich)
Edge Cases aus Abschnitt 9 im Code behandelt (siehe README „Bekannte Grenzen“), Tageslimits, Log-Redaktion,
61 Backend-Tests, 8 App-Tests, ruff, mypy, tsc, expo lint, expo-doctor grün. Docker Image gebaut und im Mock-Modus getestet.

## Offene Fragen
- Echte Polestar, TomTom, Google Antworten aufnehmen (`scripts/record_fixtures.py`).
- Development Build mit Google Maps Keys auf euren Handys (Expo Go zeigt auf iOS keine Google Karte).
- Ob Google built-in im Auto Waypoints aus dem Link übernimmt.
