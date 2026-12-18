# Gluten Free Tracker – glutenfreie Produkte, Einkäufe & Zöliakie-Kosten (Österreich)

Eine lokale Web-App für Haushalte mit Zöliakie in Österreich. Sie läuft komplett auf dem eigenen Rechner, ohne Cloud und ohne Konto.

## Funktionen

- **Produktliste** mit rund 260 glutenfreien Produkten (Schär, Schnitzer, Weizenfrei u. a.), Links zu Shops und Black List für verbotene oder verdächtige Zutaten
- **Einkaufsliste** und **Angebote** aus BILLA, SPAR, dm und weiteren Shops (Online-Scan)
- **Haushaltsbuch** mit Kategorien und Monatsauswertung
- **Einkäufe & Fahrten**: Kassenbons erfassen, Fahrten mit km-Satz, Fahrtenbuch- und Excel-Export
- **Mehrkosten pro Kind**: GF-Mehrkosten, Arzt- und Apothekenkosten für die Steuer (Österreich, Diät- und GdB-Pauschale)
- **Import** von Bons als JSON (z. B. von einer KI aus Fotos erzeugt)

## Start

Voraussetzung: Python 3.10 oder neuer.

```
python server.py
```

Dann im Browser `http://localhost:8042` öffnen. Unter Windows geht das auch per Doppelklick auf `GF-Tracker-starten.bat`.

## Dateien

| Datei | Zweck |
|---|---|
| `glutenfreie-produkte.html` | Die ganze App (HTML, CSS, JavaScript) |
| `server.py` | Kleiner lokaler Server: liefert die App aus, speichert und startet den Shop-Scan |
| `onlinecheck/gf_scan.py` | Scannt Shops nach glutenfreien Produkten und Angeboten |
| `GF-Tracker-starten.bat` | Startet Server und Browser unter Windows |

## Daten und Datenschutz

Die App speichert alle Eingaben direkt in `glutenfreie-produkte.html` (Zeile `window.__GF_DATA__ = …`). Im Repo ist diese Zeile leer (`null`). Sobald du die App benutzt, stehen deine Einkäufe, Fahrten und Einstellungen in der Datei.

**Darum: deine befüllte HTML nicht committen.** Die `.gitignore` schließt Scan-Ergebnisse, Bons, Backups und Exporte bereits aus. Wohnadresse, Namen und Filialen trägst du in der App unter Einstellungen ein.

## Hinweis

Kein medizinischer Rat. Die Angaben zu glutenfreien Produkten und Preisen sind ohne Gewähr, im Zweifel immer die Verpackung prüfen. Die Shop-Scanner lesen öffentliche Seiten und können brechen, wenn ein Shop seine Seite ändert.

## Design

Die Oberfläche nutzt eine Designschicht nach [unslop](https://x.com/heydamir) von Damir Sokolovsky (CC BY 4.0).
