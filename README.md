# NILM Geräteerkennung für Home Assistant

Erkennt einzelne Verbraucher im Gesamtstromverbrauch des Hauses anhand ihrer Leistungssprünge (Non-Intrusive Load Monitoring). Entdeckte Geräte benennst du in einem eigenen Seitenmenü; jedes benannte Gerät bekommt einen Leistungs- und einen Energiesensor, die auch im Energie-Dashboard funktionieren. Mit einer Steckdose mit Leistungsmessung kannst du Geräte gezielt anlernen und die Trefferquote messen.

## Installation

1. HACS öffnen, oben rechts „Benutzerdefinierte Repositories“, URL dieses Repos eintragen, Kategorie „Integration“.
2. „NILM Geräteerkennung“ installieren und Home Assistant neu starten.
3. Einstellungen, Geräte & Dienste, Integration hinzufügen, „NILM Geräteerkennung“.

Voraussetzung: Home Assistant 2024.11 oder neuer.

## Einrichtung

**Hausverbrauch:** ein Leistungssensor in W (oder kW) mit möglichst hoher Auflösung, z. B. Tibber Pulse, Shelly Pro 3EM, ein IR-Lesekopf am Zähler. Eine Sekunde Abtastung ist ideal; alle 10 Sekunden geht, kurze Geräte wie die Mikrowelle werden dann aber unzuverlässig.

**Addieren / Subtrahieren:** Wenn PV, ein Balkonkraftwerk oder ein Akku hinter dem Zähler einspeist, sieht der Zähler nur den Netzbezug, und jeder Lastsprung wird durch die Einspeisung verdeckt. Trag dann den Ausgang des Wechselrichters unter „Addieren“ ein, damit die Integration den echten Hausverbrauch rekonstruiert. Gibt es für Bezug und Einspeisung zwei getrennte Sensoren, kommt die Einspeisung unter „Subtrahieren“.

Wichtig bei einer Nulleinspeisungs-Regelung: Zähler und Wechselrichter-Sensor sollten möglichst zeitgleich aktualisieren. Liegt einer mehrere Sekunden hinterher, entstehen künstliche Sprünge, die als Phantomgeräte auftauchen. Diese kannst du im Panel ignorieren, besser ist aber ein schneller Wechselrichter-Sensor.

## Benutzung

Im Seitenmenü erscheint **Geräteerkennung**:

- **Lastgang** oben: Gesamtleistung der letzten Minuten mit jedem erkannten Ein- (▲) und Ausschaltvorgang (▼), farbig nach Gerät.
- **Neu entdeckt:** Signaturen, die mindestens 3× aufgetreten sind (einstellbar). Benennen, ignorieren oder mit „Gehört zu …“ einem Gerät als weitere Stufe zuordnen (z. B. den Motor der Waschmaschine zur Heizung).
- **Deine Geräte:** benannte Geräte mit aktueller Leistung und Energie. Pro Gerät entstehen `sensor.<name>_leistung` und `sensor.<name>_energie`.
- **Mit Steckdose anlernen:** siehe unten.
- **Ereignisse:** die letzten Schaltvorgänge.

Zusätzlich gibt es `Gesamtleistung` und `Nicht zugeordnet` (alles, was keinem laufenden Gerät zugeordnet ist, inkl. Grundlast).

## Anlernen mit Steckdose

1. Gerät an eine Steckdose mit Leistungsmessung hängen (Zigbee, Shelly, Tasmota, …).
2. Im Panel Steckdose wählen und entweder ein neues Gerät anlegen oder eine schon entdeckte Signatur auswählen.
3. Gerät normal benutzen.

Immer wenn Steckdose und Hauszähler innerhalb des Zeitfensters (Standard 10 s) einen ähnlich großen Einschaltsprung sehen, wird die Erkennung im Hauszähler diesem Gerät zugeordnet. Eine bereits entdeckte, unbenannte Signatur mit derselben Größe wird dabei übernommen. Das Panel zeigt drei Kennzahlen:

- **Erkannt:** Anteil der Einschaltvorgänge an der Steckdose, die auch im Hauszähler gefunden wurden.
- **Treffsicher:** Anteil der Erkennungen im Hauszähler, die wirklich dieses Gerät waren. Ist der Wert niedrig, gibt es ein anderes Gerät mit fast gleicher Leistung.
- **Abweichung:** mittlere Differenz zwischen geschätzter Leistung und Steckdose.

Wenn die Werte stabil gut sind, „Steckdose trennen“ und die Steckdose am nächsten Gerät verwenden. Die gelernte Signatur bleibt.

## Was funktioniert, was nicht

Gut erkannt werden Geräte mit klarem An/Aus-Verhalten und mindestens ~100 W: Wasserkocher, Backofen, Kochfeld-Stufen, Mikrowelle, Heizstäbe von Wasch- und Spülmaschine, Föhn, Kaffeemaschine, Heizlüfter.

Schwierig oder nicht möglich:

- Geräte unter ~50 W gehen im Rauschen unter.
- Geräte mit stufenlos geregelter Leistung (Inverter-Wärmepumpe, Inverter-Kühlschrank, PC, Ladegerät mit Ladekurve) erzeugen keine sauberen Sprünge.
- Zwei Geräte mit fast gleicher Leistung sind nicht unterscheidbar; die Integration behandelt sie als ein Gerät.
- Mehrstufige Geräte (Waschmaschine: Heizung, Motor, Pumpe) bestehen aus mehreren Stufen mit eigener Signatur. Beim Anlernen mit Steckdose sammelt das Gerät die Stufen selbst; ohne Steckdose benennst du die Heizphase und ordnest weitere Signaturen über „Gehört zu …“ zu. Falsch gelernte Stufen entfernst du im Panel mit ✕. Gut erkannt wird vor allem die Heizung, die meist den Großteil der Energie ausmacht; Motor und Pumpe mit schwankender Leistung bleiben ungenau.
- Schalten zwei Geräte innerhalb derselben Sekunde, sieht die Integration einen einzigen großen Sprung.

Messung pro Phase (z. B. Shelly Pro 3EM) würde die Trennung deutlich verbessern und ist eine sinnvolle Erweiterung.

## Parameter (Optionen der Integration)

| Parameter | Standard | Wirkung |
|---|---|---|
| Abtastintervall | 1 s | Wie oft die Sensoren gelesen werden |
| Minimale Leistungsänderung | 60 W | Kleinere Sprünge werden ignoriert |
| Messwerte bis stabil | 3 | Wie viele Werte nach einem Sprung ruhig sein müssen |
| Erkennungen bis Vorschlag | 3 | Ab wann eine Signatur unter „Neu entdeckt“ erscheint |
| Toleranz Signatur | 8 % | Wie weit Sprünge voneinander abweichen dürfen, um als dasselbe Gerät zu gelten |
| Zeitfenster Steckdosen-Abgleich | 10 s | Maximaler Zeitversatz zwischen Steckdose und Zähler |

## Funktionsweise

1. **Sprungerkennung:** Die Leistung muss nach einer Änderung einige Messwerte lang stabil sein. Die Differenz zum vorherigen stabilen Niveau ist der Sprung; kurze Spitzen (Anlaufströme, Regelschwingungen) werden verworfen.
2. **Clustering:** Positive Sprünge mit ähnlicher Höhe landen in derselben Signatur. Deren Mittelwert wird laufend nachgeführt; Signaturen, die zusammenwachsen, werden automatisch vereint. Ein Gerät kann mehrere Stufen haben (bis zu 8), jede mit eigenem Mittelwert, damit z. B. Heizung und Motor nicht zu einem Phantomwert gemittelt werden.
3. **Zuordnung:** Ein negativer Sprung beendet das laufende Gerät mit der passendsten Leistung. Passt keins, aber ist der Sprung deutlich kleiner als ein laufendes Gerät, schaltet dieses eine Stufe zurück (z. B. Ölbrenner: Zündung aus, später Gebläse aus); der letzte Sprung beendet es. Laufende Geräte bleiben über einen Neustart von Home Assistant erhalten, sofern er kürzer als 10 Minuten war. Daraus ergeben sich Laufzeiten, die wiederum Zeitüberschreitungen erkennen lassen, falls ein Ausschalten verpasst wurde. Laufende Geräte können zusammen nie mehr verbrauchen als das ganze Haus; Widersprüche werden aufgelöst.
4. **Energie:** Leistung × Zeit pro Gerät, gespeichert in `.storage/nilm.<entry_id>`.

Die Engine (`engine.py`) hat keine Abhängigkeit zu Home Assistant und lässt sich mit eigenen Daten testen.

## Entwicklung

```bash
pip install pytest-homeassistant-custom-component
pytest
```

`tests/test_engine.py` simuliert zwei Tage Haushalt mit fünf Geräten, `tests/test_integration.py` testet Einrichtung, Erkennung, Panel-API, Sensoren, Steckdosen-Anlernen und Persistenz in einer echten Home-Assistant-Instanz.
