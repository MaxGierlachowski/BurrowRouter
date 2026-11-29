# Architektur

```
Expo App ──HTTPS + Bearer Token──> FastAPI Backend (backend/app)
                                     ├── routes/          HTTP Endpunkte (OpenAPI unter /docs)
                                     ├── vehicle_service  Snapshot-Cache, Backoff, Circuit Breaker, manueller SoC
                                     ├── charger_service  alle Lader-Provider, Cache, Deduplizierung, Verfügbarkeit
                                     ├── planner/         core (Legs, fixierte Stopps, Ersetzen), amenity, derive, diff, live, maps_link
                                     ├── assistant/       Systemprompt, Tools, Tool-Schleife mit Limits, Zahlenprüfung
                                     ├── providers/       vehicle, routing, chargers, places, geocoding, llm (jeweils base + mock + echt)
                                     └── db               SQLite: Snapshots, Plan-Versionen, Chat, Live-Checks, Cache, Budget
```

## Provider

Jeder externe Dienst steckt hinter einem `Protocol` in `providers/<slot>/base.py`. `registry.py` wählt pro Slot echt oder Mock
(`PROVIDERS=mock|real`, einzeln überschreibbar).

| Slot | echt | Mock |
|---|---|---|
| vehicle | `polestar` (unofficial-polestar-api 0.3.3, Battery-Stream + Polling) | `mock_vehicle` (änderbar über `POST /dev/mock-vehicle`) |
| routing | `tomtom` (LDEVR für Legs, Calculate Route für Energieschätzung) | `mock_routing` (Straßengraph + Greedy Stoppwahl) |
| chargers | `google_places` (live), `open_charge_map` (statisch) | `mock` (30 Stationen AT/SI/HR/DE/HU) |
| places | `google_places` | `mock_places` |
| geocoding | `tomtom_geocode` | `mock_geocoder` |
| llm | `anthropic` (Messages API, Streaming, manuelle Tool-Schleife) | `mock_llm` (deterministisch) |

`providers/health.py` zählt Anfragen pro Tag (harte Limits aus der Config) und merkt sich letzte Erfolge und Fehler für
`GET /providers/status`.

## Planung (planner/core.py)

1. Start (Auto, sonst Handy, sonst Adresse), Ziel und Zwischenziele geocoden. Mehrdeutig → Kandidatenliste.
2. Start-SoC (vorgegeben oder live mit Alter), Temperatur, Kälteaufschlag. Annahmen und Warnungen sammeln.
3. Anker sortieren: Zwischenziele und fixierte Ladestopps nach Position auf der Basisroute.
4. Pro Abschnitt `plan_leg` (TomTom fügt nötige Ladestopps ein). Vor einem fixierten Stopp eingefügte Stopps werden markiert.
5. Abfahrts-SoC am fixierten Stopp: Vorgabe oder so wenig wie nötig für den nächsten Abschnitt plus Reserve, maximal `max_charge_to_percent`.
6. Stopps mit Live-Daten anreichern (Match unter 100 m), Alternativen mit geschätztem Delta berechnen.
7. Ausgeschlossene, zu schwache oder belegte Stationen ersetzen (belegte nur bei weniger als 10 min Mehrzeit), sonst Warnung.
8. Legs mit eigener Polyline, Prognose-SoC alle 10 km, Ankunftszeiten in UTC.

Jede Änderung (Pin, Ausschluss, Präferenzen, Replan, Chat-Vorschlag) erzeugt eine neue Version mit `parent_id`.
Chat-Vorschläge haben Status `proposed` und werden erst mit `POST /plans/{id}/accept` zur aktuellen Version.

## Assistent

`assistant/loop.py`: Systemprompt (Deutsch) plus aktueller Planstand als Daten, Verlauf der letzten 20 Nachrichten,
max. 8 Tool-Aufrufe, 60 s Timeout, Token-Logging. Tool-Ergebnisse sind kompaktes JSON nur mit benötigten Feldern;
Texte aus Drittquellen werden bereinigt und gekürzt. Gleicher fehlgeschlagener Aufruf wird blockiert. Nach jeder Antwort prüft
`numbers.py`, ob alle Zahlen mit Einheit aus Tool-Ergebnissen stammen (Warnung im Log, Feld `unsupported_numbers` im `done` Event).

SSE Events: `text` (Delta), `tool` (start/done/error), `proposal` (Plan-ID plus Diff), `done`, `error`.

## App (mobile/)

- `app/index.tsx`: Akku-Widget, „Wohin?“, letzte Ziele, manueller SoC, Offline-Fallback aus AsyncStorage.
- `app/plan/[id].tsx`: Google Karte (Pflicht für Places Inhalte), Timeline, Diff, Live-Banner (Abfrage alle 30 s im Live-Modus),
  Google Maps Übergabe, Chat als Bottom Sheet.
- `app/charger/[id].tsx`, `app/settings.tsx`.
- `lib/api-types.ts` wird aus dem OpenAPI Schema generiert (`npm run gen:api`).

## Datenschutz

Zugangsdaten nur in `.env`. Log-Filter maskiert Token, Passwörter, Keys. Bearer Token wird in konstanter Zeit verglichen.
Snapshots und Live-Checks nach 90 Tagen, Pläne und Chats nach 30 Tagen gelöscht. Keine VIN, kein Passwort im LLM-Kontext (Test).
