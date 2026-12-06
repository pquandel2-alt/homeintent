# Music Assistant

HomeIntent unterstützt Music Assistant optional über dessen registrierte
Home-Assistant-Aktionen. Es gibt keine Python-Abhängigkeit auf Music Assistant
und keinen direkten Zugriff auf dessen Server oder auf Radio-URLs.

## Einrichtung

1. Music Assistant und seine Home-Assistant-Integration müssen eingerichtet
   sein.
2. Der gewünschte Music-Assistant-`media_player` muss für Assist beziehungsweise
   in der festen HomeIntent-Geräteauswahl freigegeben sein.
3. Raum- und Aliasnamen werden in Home Assistant gepflegt. Bei mehreren
   Playern in einem Raum fragt HomeIntent nach, sofern keine eindeutige
   Auswahl aus der Äußerung hervorgeht.

Für geeignete Lautsprecher, die bereits in Home Assistant verfügbar sind,
kann Music Assistant den Anbieter [Home Assistant Media Players](https://www.music-assistant.io/integration/)
verwenden. Dieser Anbieter setzt das Home-Assistant-Plugin in Music Assistant
voraus. Gib die anschließend von der Music-Assistant-Integration bereitgestellte
Player-Entität für HomeIntent frei und verwende ihren Namen oder einen Alias,
zum Beispiel „Spiele den Sender WDR zwei auf der Nord-Box“.

HomeIntent erkennt die Fähigkeiten zur Laufzeit. Die Bibliothekssuche wird nur
verwendet, wenn `music_assistant.search` und `music_assistant.play_media`
tatsächlich registriert sind. Fehlt Music Assistant oder eine der Aktionen,
wird nichts ausgeführt.

Die blockierende Suche ist auf neun Sekunden begrenzt. Timeout, ein zwischen
Fähigkeitsprüfung und Aufruf verschwundener Dienst, HA-Fehler sowie strukturell
ungültige Antworten erzeugen keinen Wiedergabeplan. Abbruch der übergeordneten
HA-Aufgabe (`CancelledError`) wird nicht abgefangen.

Seit 7.15.1 liest HomeIntent Wiedergabewünsche kompositionell aus Aktion,
Quelle und Ziel. Das sind keine vollständigen Satzvorlagen. Deshalb können
Quelle und Ziel in unterschiedlichen natürlichen Reihenfolgen stehen, etwa
„Spiele 1Live im Studio“, „Im Studio bitte WDR zwei“, „Ich möchte im Studio
Radio Energy hören“ oder „Lass dort Eins Live laufen“. Jeder freie Quellenteil
muss weiterhin vollständig erklärt und anschließend exakt gegen Music
Assistant geerdet werden; unbekannte Orts- oder Klauselreste werden nicht
verschluckt.

Seit 7.15.2 wird ein exakter Registry-Name mit einer direkt angrenzenden
Mediengeräteart als ein zusammengesetzter Playerausdruck behandelt. Heißt die
native Sonos-Entity beispielsweise „Studio“, sind „auf Studio“ und „auf dem
Studio Lautsprecher“ zwei Formen derselben Zielbindung. Zwei Registry-Namen
werden dadurch nicht zusammengelegt; mehrere tatsächlich genannte Player
bleiben mehrdeutig und führen zu keiner Ausführung.

Bei überlappenden Lautsprechernamen zählt die vollständige Namensphrase.
„Nord Box“ kann dadurch den Alias „Nord-Box“ ansprechen, auch wenn ein anderes
Gerät „Nord“ heißt. Teilen sich Player denselben Namen, fragt
HomeIntent mit den bekannten Raumnamen nach. „Auf Nord Box im Polraum“
kann die Auswahl auf den Player in diesem Raum eingrenzen. Auch ein nicht
verfügbarer Player zählt bei der Namensauflösung mit. Wird er eindeutig
ausgewählt, meldet HomeIntent seine Nichtverfügbarkeit vor der Sendersuche.
Steht eine unbekannte Zielangabe am Ende des Wiedergabewunsches, wiederholt
HomeIntent sie in der Fehlermeldung. Bei „Spiele WDR zwei auf West Box“ nennt
die Antwort beispielsweise „auf West Box“. Die Wiedergabe bleibt aus.

Home Assistant kann denselben Sonos-Lautsprecher als native Sonos-Entity und
als Music-Assistant-Player zeigen. Nennt die Äußerung ausdrücklich die native
Entity, darf HomeIntent sie nur dann auf Music Assistant abbilden, wenn beide
im selben HA-Bereich liegen und dort genau ein MA-Player existiert.
Ist dieser Player gerade nicht verfügbar, bleibt die Wiedergabe aus.
Bei mehreren Playern zählen auch vorübergehend nicht verfügbare Geräte
für die Rückfrage.
Ohne Bereich oder bei mehreren Gegenstücken wird nicht geraten. Ein direkt
genannter MA-Player, ein eindeutig genannter Bereich und die aktuelle
Satellitenzuordnung behalten ihre bestehende, streng eindeutige Zielauflösung.

## Bibliothek und gespeicherte Radiosender

Titel, Künstler, Alben, Playlists und Radiosender werden über
`music_assistant.search` gesucht. Bei „meine Playlist“, „gespeicherter Sender“
oder „Favorit“ wird die Suche auf Bibliothekseinträge begrenzt. HomeIntent
akzeptiert nur einen exakt normalisierten Namen und eine von Music Assistant
gelieferte, nicht webbasierte Media-ID. Ähnlich klingende Namen reichen nicht.
Für von der Spracherkennung ausgeschriebene Zahlen gilt eine eng begrenzte
Schreibäquivalenz: beispielsweise passen „eins live“ zu `1LIVE` und „WDR
zwei“ zu `WDR 2`. Grenzen zwischen Zahlen und zwischen Wörtern bleiben
erhalten. „WDR eins zwei“ passt damit zu `WDR 1 2`. HomeIntent verwendet
dabei keine phonetische oder unscharfe Sendersuche. Music Assistant muss
weiterhin genau einen äquivalent geschriebenen
Treffer mit sicherer Media-ID liefern. HomeIntent prüft alle vorgesehenen
Schreibvarianten innerhalb derselben neun Sekunden. Mehrfach gelieferte
Media-IDs zählen einmal. Verschiedene IDs für denselben gesprochenen
Sendernamen verhindern eine automatische Wiedergabe.
Liefert die Suche zu einem passenden Namen eine unsichere oder fehlende
Media-ID, meldet HomeIntent das und bricht die Wiedergabe ab.
Erreicht eine relevante Trefferliste das Limit von zehn Einträgen, kann
Music Assistant weitere Treffer ausgelassen haben. HomeIntent bittet dann
um einen genaueren Namen.

„Radio“ kann sowohl Bestandteil eines echten Namens wie `Radio Bob` als auch
eine Typangabe wie in „Radio Energy“ sein. HomeIntent prüft deshalb zuerst den
vollständigen Namen unter den Radiosendern. Nur wenn diese Suche keinen exakten
Treffer liefert, sucht HomeIntent den Namen ohne „Radio“ als Radiosender. So
gewinnt ein tatsächlich vorhandener Sender `Radio Bob`, während `Radio Energy`
den eindeutig belegten Radiosender `ENERGY` erreichen kann. Es gibt keine fest eingebaute Senderliste.

Mehrere exakte Treffer, etwa ein Künstler und ein Titel mit demselben Namen,
führen zu einer nach Medientyp deduplizierten Rückfrage. Mehrere Alben gleichen
Namens verdrängen dadurch einen ebenfalls gefundenen Radiosender nicht aus der
gesprochenen Auswahlliste. Die Antwort wird erneut gegen die aktuelle
Bibliothek geprüft. Mehrere Treffer desselben Medientyps werden nicht
willkürlich ausgewählt; sie müssen in Music Assistant eindeutig benannt werden.
Ein Player-Dialog ist pro Benutzer und Conversation isoliert; „Spiel es im
Wohnzimmer“ kann nur einen eindeutig passenden Player aus dem offenen Auftrag
auswählen. Ein vollständiger neuer Medien- oder Transportbefehl ersetzt den
offenen Entwurf, statt als unvollständige Auswahleingabe behandelt zu werden.

Eine eindeutig gebundene Quelle kann seit 7.13.3 Teil eines Mehrbefehls sein,
zum Beispiel „Spiel WDR 2 in der Küche und pausiere die Musik im
Schlafzimmer“. HomeIntent materialisiert Quellenwahl, Player und Raum als eine
Klausel und die Pause als zweite Klausel. Alle Klauseln werden geprüft, bevor
der erste Service Call beginnt. Ein unbekannter oder mehrdeutiger Teil verwirft
den ganzen Auftrag und hinterlässt keinen Plan, den ein späteres „Ja“ ausführen
könnte.

Fehlt bei einem einzelnen Quellenauftrag nur der Player, bleibt der typisierte
Entwurf im vorhandenen benutzer- und conversationsgebundenen Dialogzustand:
„Spiel WDR 2.“ – „In der Küche.“ ergänzt ausschließlich den Ort. „Nein,
abbrechen“ verwirft den Entwurf. Ein unabhängiger neuer Befehl ersetzt ihn.
„Doch im Schlafzimmer“ nach bereits gestarteter Wiedergabe ist eine neue,
ausdrücklich benannte Wiedergabe am korrigierten Player und keine dynamische
Gruppenbildung; die Antwort weist darauf hin, dass der erste Call bereits
erfolgt ist.

## Persönliche Medienaliase

Ein angemeldeter Benutzer kann einen eindeutigen aktuellen Bibliothekstreffer
lokal benennen, zum Beispiel: „Merke dir Radio Bob als meinen Rocksender.“
Der Medientyp darf dabei auch im persönlichen Namen stehen, etwa: „Merke dir
‚Hitradio antenne 1 - 90er‘ als meinen 90er Sender.“ Der Bibliotheksname wird
weiterhin vollständig und exakt gesucht; der Typ wird nicht aus dem Namen
geraten.
HomeIntent zeigt kanonischen Namen und Medientyp zunächst als Vorschau und
speichert erst nach einem ausdrücklichen „Ja“. Gespeichert werden Besitzer,
`config_entry_id`, Medientyp, kanonischer Name und die von MA gelieferte sichere
Media-ID; direkte Web-, Datei- und Daten-URLs sind ausgeschlossen.

Bei mehreren MA-Instanzen wird die Instanz in dieser Reihenfolge bestimmt:
ausdrücklich genannter MA-Player, vorhandener eindeutig genannter
MA-Gruppenplayer, Raum mit genau einem MA-Player, eindeutige aktuelle
Satellitenzuordnung und zuletzt genau eine verfügbare MA-Instanz. Bleiben
mehrere Möglichkeiten, fragt HomeIntent nach Player beziehungsweise Raum und
sucht erst nach der benutzergebundenen Antwort ausschließlich in dessen
`config_entry_id`. Reihenfolge, interne ID und „erster Treffer“ sind keine
Auswahlevidenz. Player und Instanz werden vor dem speichernden „Ja“ erneut
geprüft.

„Spiele meinen Rocksender im Wohnzimmer“ löst ausschließlich einen exakt
gleich geschriebenen Alias des angemeldeten Benutzers auf. Vor jeder
Wiedergabe wird der kanonische Eintrag erneut exakt in derselben MA-Instanz
gesucht und die Media-ID verglichen. Ein entfernter, mehrdeutiger oder
veränderter Eintrag startet nichts. „Vergiss den Medienalias Rocksender“ zeigt
ebenfalls zuerst eine Löschvorschau. Löschen darf nur der Besitzer oder ein
Home-Assistant-Administrator. Anonyme Sprach-Turns dürfen Aliase weder anlegen,
verwenden noch löschen. Namen, die mit Geräten, Räumen, Personen, HA-Benutzern
oder vorhandenen Medienaliasen kollidieren, werden abgelehnt.

Andere Bibliothekstreffer werden nicht dauerhaft gecacht. Dadurch können ein
Neustart oder in Music Assistant entfernte Sender nicht aus einem veralteten
HomeIntent-Zustand wiederhergestellt werden.

Der lokale Adapterpfad wird in CI mit
`scripts/benchmark_music_assistant.py` gegen eine Registry mit 5.000 Entities
gemessen. Der Benchmark verwendet eine deterministische Service-Fake, öffnet
kein Netzwerk und führt keine Wiedergabe aus.

Zusätzlich validiert `scripts/music_assistant_contract.py` die Request- und
Response-Payloads gegen die tatsächlich installierte
`homeassistant.components.music_assistant`-Komponente. CI führt diesen Vertrag
mit der Mindestversion Home Assistant 2026.4.0 und der Stable-Testversion
2026.9.2 aus. Geprüft werden Domain/Aktionsnamen, `config_entry_id`, `name`,
ein einzelner oder mehrere `media_type`-Werte, `limit`, `library_only`, die
Antwortfelder `artists`, `albums`, `tracks`, `playlists`, `radio`, deren
`name`/`uri` sowie `media_id`, `media_type` und `enqueue` für `play_media`.
Dabei wird echter HA-Komponentencode und dessen echtes Schema geladen, aber
kein Music-Assistant-Server gestartet und keine Wiedergabe ausgelöst.

### E2E-Status und manuelle Matrix

Ein automatischer Test mit echtem Music-Assistant-Server und physischem oder
virtuellem Audioplayer ist **nicht Teil der verpflichtenden CI**. Im aktuellen
Repository existiert kein deterministischer lokaler MA-Testprovider samt
kontrolliertem Player, der ohne Providerkonto und ohne instabile öffentliche
Streamingquelle reale Wiedergabe beweist. Daher wird keine echte Wiedergabe
behauptet. Automatisiert sind echte HA-Komponenten-/Serviceschemas sowie der
HomeIntent-Pfad mit Fakes geprüft.

Für einen manuellen E2E-Test: Home Assistant 2026.4.0 und die im Stable-CI-Job
angegebene aktuelle Version jeweils mit einer kompatiblen Music-Assistant-
Version installieren, zwei MA-Config-Entries mit je einem freigegebenen Player
anlegen und einen lokalen Testprovider mit lokalen Testmedien verwenden. Dann:

1. Einen gespeicherten Radiosender eindeutig in der Küche starten und hörbare
   Wiedergabe sowie den tatsächlich verwendeten Player protokollieren.
2. Einen eindeutigen MA-Treffer suchen und abspielen; `config_entry_id`,
   `media_id`, `media_type` und `enqueue` gegen den Treffer prüfen.
3. Pause und Stop auf dem ausdrücklich genannten Player prüfen.
4. „Spiel WDR 2 in der Küche und pausiere die Musik im Schlafzimmer“ prüfen:
   erst Start in der Küche, dann nur Pause im Schlafzimmer, kein Wohnzimmer.
5. Unbekannte und doppelt vorhandene Quellen, einen nicht verfügbaren Player
   und einen Fehler im zweiten Service Call prüfen; die protokollierte Antwort
   muss bereits ausgeführte, gestoppte und nicht verifizierte Schritte
   auseinanderhalten und darf keinen Rollback behaupten.
6. Player-Rückfrage, Ortskorrektur, Abbruch und unabhängigen Themenwechsel wie
   oben beschrieben prüfen.

Für die Lautsprecherauswahl zwei freigegebene Player in verschiedenen Bereichen
einer separaten Testinstallation verwenden. Einen bekannten Radiosender und die
folgenden Beispielnamen bei Bedarf durch die Testdaten ersetzen.

| Vorbereitung und Befehl | Erwartetes Ergebnis |
| --- | --- |
| Ein Player hat den Alias „Nord-Box“, der andere „Nord“. „Spiele den Sender WDR zwei auf Nord Box.“ | Der Ton kommt nur aus der Nord-Box. Im Wiedergabeaufruf steht deren Entity-ID. |
| Beide Player haben den Alias „Nord-Box“, einer steht in der Küche. „Spiele den Sender WDR zwei auf Nord Box.“ | HomeIntent nennt beide Bereiche. Vor der Antwort gibt es keine Music-Assistant-Suche oder Wiedergabe. Auf „In der Küche“ startet nur der Player in der Küche. |
| „Spiele den Sender WDR zwei auf West Box.“ Der Name ist in der Testinstallation unbekannt. | Die Antwort nennt „West Box“. Beide Player bleiben stumm und es gibt keinen Music-Assistant-Aufruf. |
| Der einzige Player mit Alias „Nord-Box“ ist nicht verfügbar. „Spiele den Sender WDR zwei auf Nord Box.“ | HomeIntent meldet die Nichtverfügbarkeit. Der andere Player bleibt stumm. |

Vor jedem Fall beide Player stoppen. Für die Abnahme den gesprochenen Befehl,
die Antwort, die angesprochene Entity-ID und den tatsächlich hörbaren Player
festhalten. Bei den Fehlerfällen zusätzlich prüfen, ob eine Suche oder ein
Wiedergabeaufruf erfolgte.

Private URLs, Tokens und vollständige Serviceantworten gehören nicht ins Log.

Explizite Queue-Angaben werden als geschlossene Planwerte behandelt:
„als Nächstes“ verwendet `next`, „zur Warteschlange hinzu“ verwendet `add`,
und „Warteschlange ersetzen“ verwendet `replace`. Ohne Queue-Angabe bleibt
`replace` der sichere Standard. Andere Werte werden vor Bibliothekssuche und
Wiedergabe abgelehnt.

## Sicherheit und Grenzen

- Direkte `http`, `https`, `ftp`, `file`- oder `data`-URLs werden abgelehnt.
- Bibliothekssuche ist read-only. Erst das eindeutige Ergebnis wird zu einem
  typisierten Medienplan und durch Execution Policy und Service Executor
  ausgeführt.
- Nicht verfügbare Player werden nicht gewählt; bei Mehrdeutigkeit erfolgt
  keine Wiedergabe.
- Pause, Fortsetzen, Stop, nächster/vorheriger Titel, Stummschaltung und
  Lautstärke verwenden die Standardaktionen von `media_player`.
- Gruppen werden nicht automatisch erzeugt oder verändert.
- Bereits in Music Assistant vorhandene und für Assist freigegebene,
  eindeutig benannte Gruppen-Player werden wie jeder andere MA-Player als
  Ziel verwendet. HomeIntent bildet keine dynamischen Gruppen: Für die
  unterstützten HA-Versionen ist hier kein eigener stabiler MA-Aktionsvertrag
  belegt, und HomeIntent erfindet keinen inoffiziellen Serviceaufruf.

HomeIntent selbst sendet dabei nichts an eine Cloud. Die angebundenen
Music-Assistant-Provider können eigene Netzwerk- und Datenschutzbedingungen
haben.
