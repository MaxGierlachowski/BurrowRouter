# Entscheidungen

Kurz: Entscheidung, Grund, Alternativen.

**D1 Route in Legs teilen, obwohl TomTom Waypoints kann.**
Grund: fixierte Stopps können aus Google oder OCM kommen und haben keine TomTom `chargingParkId`; mit Legs funktioniert das für
jeden Routing-Provider gleich, und der Abfahrts-SoC am fixierten Stopp bleibt in unserer Hand.
Alternative: `chargingWaypoints` von TomTom (weniger Anfragen, aber nur mit TomTom IDs).

**D2 Maximales Ladeziel über die Ladekurve.**
TomTom hat keinen Parameter „höchstens bis 80 % laden“. Wir schicken eine Ladekurve, die oberhalb von `max_charge_to_percent`
nur 1 kW zulässt. Alternative: nachträglich prüfen und neu planen (mehr Anfragen).

**D3 Mindestleistung der Lader nachträglich durchsetzen.**
TomTom hat keinen Filter dafür. Stopps unter `min_charger_power_kw` werden wie ausgeschlossene Stationen behandelt und durch die
beste Alternative ersetzt.

**D4 Kein ladestellen.at Provider.** Siehe FINDINGS Abschnitt 4 (Strafklausel, Berichtspflicht, Domainbindung).

**D5 Google Places Inhalte nur im Speicher.**
Laut Bedingungen darf außer `place_id` nichts gespeichert werden. Ladesäulen von Google werden nur 2 Minuten im RAM gecacht, OCM
24 h in SQLite. Pläne in SQLite enthalten Stationsnamen auch aus Google; das ist eine Grauzone, die wir für zwei private Nutzer
akzeptieren und mit `PLAN_RETENTION_DAYS=30` begrenzen. Strenger wäre: im Plan nur `place_id` und Koordinaten speichern und
Namen bei Anzeige neu laden.

**D6 Korridorsuche über Rechtecke statt Search Along Route.**
Gleiche Logik für Google, OCM und Mock, deterministisch testbar. Nachteil: etwas mehr Anfragen bei langen Korridoren.

**D7 Alternativen mit geschätztem Zeitdelta.**
Für jede Alternative einen vollen Plan zu rechnen, wäre teuer (TomTom pro Leg). Das Delta in der Timeline ist eine Schätzung aus
Umweg und Ladekurve. Echte Ersetzungen (belegte oder ausgeschlossene Station) rechnen dagegen den ganzen Plan neu.

**D8 Chat-Verlauf nur als Text.**
In SQLite stehen pro Plan nur Nutzer- und Antworttexte, nicht die Tool-Aufrufe. Innerhalb einer Runde bleibt der volle Verlauf
erhalten. Das hält den Kontext klein (letzte 20 Nachrichten plus Planstand) und vermeidet Probleme mit Thinking-Blöcken früherer Runden.

**D9 Deterministischer Mock-LLM.**
Damit Demo und Tests ohne Anthropic Key laufen, erkennt `MockLlm` die wichtigsten Anfragen und ruft dieselben Tools auf.
Seine Texte enthalten nur Zahlen aus Tool-Ergebnissen; der Test „keine erfundenen Zahlen“ prüft beide Wege.

**D10 Server-side Refusal Fallback beim Anthropic Aufruf an.**
`fallbacks="default"` (Beta `server-side-fallback-2026-07-01`) schützt vor seltenen Ablehnungen; wenn die API den Parameter
ablehnt, schaltet sich der Client automatisch ohne ihn weiter. Abschalten mit `ANTHROPIC_REFUSAL_FALLBACK=false`.

**D11 SSE in React Native über XMLHttpRequest.** `fetch` kann in RN keine Bodies streamen, XHR `onprogress` schon.

**D12 Live-Verfügbarkeit im Live-Modus höchstens alle 10 Minuten neu.**
Die App fragt alle 30 s, Google kostet pro Anfrage. SoC-Abweichung wird bei jedem Snapshot geprüft, die Verfügbarkeit des
nächsten Stopps nur alle 10 Minuten.

**D13 Mock-Routing mit kleinem Straßengraphen.**
Wien, Graz, Maribor, Zagreb, Linz, Salzburg, München, Budapest als Knoten, unbekannte Ziele per Luftlinie mal 1,3. Die
Stoppwahl ist ein einfacher Greedy (weitester erreichbarer Lader, bevorzugt hohe Leistung) und damit schlechter als TomTom.
