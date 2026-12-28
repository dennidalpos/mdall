# mdall

Converte documenti e media in Markdown su Windows, da dare come contesto ad agenti AI.
Lavora tutto sul tuo PC: nessun file viene inviato in rete e nessun modello generativo interpreta o riscrive i contenuti.

*[English summary below](#english)*

> **Questa pagina descrive la versione 0.2.1, non ancora pubblicata.** Per la versione che scarichi oggi vale il [README della 0.2.0](https://github.com/dennidalpos/mdall/blob/v0.2.0/README.md).

## Installazione

1. Scarica `mdall-…-setup.exe` dalla pagina [Releases](https://github.com/dennidalpos/mdall/releases).
2. Avvialo. Non servono diritti di amministratore, né Python o Java.

L'installer non è firmato, quindi Windows SmartScreen può mostrare un avviso. Per proseguire: **Ulteriori informazioni**, poi **Esegui comunque**.

**Se hai la 0.1.0, installa una versione successiva**: la 0.1.0 può cancellare i file che aggiungi alle cartelle `.assets`.

Serve Windows 10 (1809) o 11 a 64 bit. DOC, XLS, PPT e RTF richiedono anche [LibreOffice](https://www.libreoffice.org/).

## Uso

**Finestra.** Trascina file e cartelle e premi **Converti**: ogni `.md` viene salvato accanto al suo originale. Clicca una riga per vedere il testo e correggerlo: salvi con **Salva** o Ctrl+S, e se chiudi con modifiche in sospeso mdall chiede cosa farne.

**Terminale.**

```powershell
mdall convert C:\Documenti\progetto
```

| Opzione | Effetto |
| --- | --- |
| `-o C:\contesto` | Salva i `.md` in una cartella a parte |
| `--ocr off` | Non legge il testo in scansioni e immagini |
| `--force` | Riconverte tutto e sovrascrive i `.md` di mdall modificati a mano |
| `--json` | Stampa i risultati in JSON, per script e agenti |
| `--timeout 300` | Secondi massimi per ogni file |
| `--workers 2` | File convertiti insieme |

Codici di uscita: `0` tutto convertito, `3` almeno un file non convertito, `130` annullato. `mdall formats` elenca le estensioni.

## Cosa ottieni

```text
progetto\
  bilancio.pdf
  bilancio.md
  offerta.docx
  offerta.docx.md             stesso nome di offerta.pdf: resta anche l'estensione
  offerta.pdf
  offerta.pdf.md
```

Nel `.md` c'è solo il testo del documento, con i suoi titoli, elenchi e tabelle: nessuna intestazione, nota o immagine aggiunta da mdall. Avvisi e stato sono nei risultati, in finestra o con `--json`. Se in un documento non c'è testo, per esempio in una foto o in un audio senza sottotitoli, il `.md` non viene creato.

Il `.md` ha lo stesso nome dell'originale. L'estensione resta in due casi:

- **Il nome è già preso**, come per `offerta.pdf` e `offerta.docx`.
- **Il file ha due estensioni note**: `report.txt.log` diventa sempre `report.txt.log.md`, perché `report.txt.md` può servire a `report.txt`.

I `.md` già presenti in una cartella non vengono riconvertiti. I file dentro un archivio finiscono nella cartella `nome.zip.contents`. L'archivio risulta `ok`, ma non ha un `.md` proprio.

Per rifare un documento usa `--force`, oppure cancella il `.md`.

mdall non cancella i tuoi file. Sostituisce o toglie solo i propri `.md`, se non li hai modificati:

- **Un `.md` che hai modificato**, nella finestra o con un altro programma, non viene sovrascritto se non usi `--force`. Se il documento è cambiato, risulta `conflict`.
- **I `.md` che non sono di mdall** non vengono sovrascritti, nemmeno con `--force`.
- **Se modifichi un `.md` mentre il suo documento viene convertito**, le tue modifiche restano e il risultato è `conflict`, se non usi `--force`.

Per riconoscere i propri file, mdall ne ricorda percorso, origine, titolo, avvisi e hash in `%LOCALAPPDATA%\mdall`, mai il testo. Quando un `.md` non c'è più, alla conversione successiva i suoi dati vengono tolti. Se sposti o rinomini un `.md`, o cambi PC, per mdall diventa un file tuo: non lo tocca più, e un nuovo `.md` prende il nome con l'estensione o risulta `conflict`. Se invece sostituisci un `.md` di mdall con un tuo file dallo stesso nome, conta come modificato: `--force` lo sovrascrive.

Se scegli una cartella a parte, mdall vi ricrea le sottocartelle. Possono starci documenti con lo stesso nome presi da cartelle diverse, anche in esecuzioni separate. Il primo `report.pdf` diventa `report.md`, il secondo prende un codice nel nome, per esempio `report-1a2b3c.md`, e lo conserva alle conversioni successive. Se sposti la cartella di origine, il documento conta come nuovo e ottiene un secondo `.md`. Un `.md` salvato accanto al suo originale non viene sostituito da un documento di un'altra cartella finché l'originale è lì.

Un file danneggiato o una cartella che non si può leggere compare tra i risultati come `failed`, e gli altri vengono convertiti lo stesso.

Se rilanci la conversione, i file invariati vengono saltati. Dopo un aggiornamento di mdall vengono invece riconvertiti.

### Se aggiorni da una versione fino alla 0.1.4

Alla prima conversione mdall rifà tutti i documenti e pulisce i file vecchi:

- **I `.md` che non hai modificato** diventano di solo testo e la loro cartella `.assets` viene cancellata. Se non hanno testo, vengono tolti.
- **Se hai modificato il `.md`**, oppure hai aggiunto o cambiato file nella cartella `.assets`, restano com'erano e il risultato è `conflict`. Con `--force` il `.md` viene riscritto, la cartella con i tuoi file resta.
- **Una cartella `.assets` resta** anche se un altro `.md` accanto ne usa le immagini, o se l'ha creata la 0.1.0, che non teneva l'elenco dei file.
- **`_index.md`** non viene più creato. Quello che c'è resta com'è: se non ti serve, cancellalo.
- **Una cartella `.mdall-` seguita da 8 caratteri** è rimasta da una conversione interrotta: compare tra i risultati come `conflict`, da controllare e poi eliminare perché può contenere file tuoi.

Sistema anche i nomi usati fino alla 0.1.3:

- **`report.txt.md` creato da `report.txt.log`** viene sostituito da `report.txt.log.md` quando riconverti `report.txt.log`. In una cartella a parte succede solo se nel frattempo `report.txt.log` non è cambiato. Finché il vecchio file resta, `report.txt` risulta `conflict` se ha bisogno di quel nome: converti `report.txt.log`, oppure cancella tu il vecchio file.
- **I doppioni di file con lo stesso nome** convertiti insieme da cartelle diverse, per esempio `report.txt.md` oltre a `report.md`, vengono tolti. Restano se li hai modificati, se hai modificato `report.md` (che risulta `conflict`) o se hai spostato o rinominato la cartella: in questi casi scegli tu quale tenere.

### Stati

| Stato | Significato |
| --- | --- |
| `ok` | Convertito |
| `partial` | Convertito, ma qualcosa può mancare: gli avvisi dicono cosa |
| `failed` | Non convertito: file danneggiato, protetto, cartella non leggibile o altro errore |
| `unsupported` | Formato non supportato |
| `skipped` | Già aggiornato |
| `conflict` | Lasciato com'era: `.md` modificato, non di mdall o di un altro documento, vecchia cartella `.assets` modificata, cartella `.mdall-` rimasta |

## Formati

| Tipo | Estensioni principali |
| --- | --- |
| Documenti | PDF, DOCX, PPTX, XLSX, ODT, ODS, ODP, EPUB, Pages, Numbers, Keynote, LaTeX |
| Con LibreOffice | DOC, XLS, PPT, RTF |
| Web e posta | HTML, MHTML, EML, MSG, ICS |
| Dati e testo | CSV, TSV, TXT, MD, JSON, XML, YAML, codice sorgente |
| Immagini | PNG, JPG, TIFF, BMP, WEBP, GIF |
| Audio e video | MP3, M4A, WAV, FLAC, OGG, MP4, MKV, MOV, AVI, WEBM |
| Archivi | ZIP, TAR, TAR.GZ, TAR.BZ2, TAR.XZ |

## Limiti da conoscere

- **Il parlato non viene trascritto.** Di audio e video restano solo i sottotitoli, interni o in un file `.srt` o `.vtt` accanto, con il tempo di ogni battuta.
- **Le immagini non vengono descritte.** Viene letto solo il testo in file immagine e pagine PDF scansionate. Le immagini dentro i documenti Office non vengono lette né salvate: un avviso dice quante sono.
- **Il riconoscimento del testo** usa Tesseract in italiano e inglese. È l'unica parte basata su una piccola rete neurale. Può sbagliare: il testo letto così è sempre segnalato. Su foto con illuminazione irregolare o sfondi colorati e su scansioni fitte a bassa risoluzione, mdall appiana lo sfondo e riprova con soglia adattiva o ingrandimento per recuperare più parole. Nelle immagini poco chiare le parole illeggibili diventano `[?]`. Se la confidenza media è buona ma molte righe sono lette male, il testo resta com'è e un avviso dice di controllarlo. Lo stesso avviso compare se un secondo controllo trova almeno una riga circa di testo stampato saltata del tutto: le parole lette con buona confidenza vengono aggiunte in fondo al testo della pagina o dell'immagine, in un elenco a parte e fuori ordine, dove può finire anche qualche frammento di figura. Altre parole possono mancare ancora. Restano senza avviso le poche parole saltate, la scrittura a mano e il testo troppo piccolo o poco leggibile: controlla soprattutto diagrammi, schermate, ologrammi, sfondi di sicurezza e colonne fitte.
- **Le scansioni con testo già riconosciuto** dallo scanner o dal telefono mantengono quel testo, errori compresi, con un avviso. Fa eccezione il caso in cui il testo nascosto ha molte parole incollate senza spazi e il riconoscimento del testo è attivo: allora mdall rilegge la pagina con Tesseract e usa il nuovo testo solo se è chiaramente più leggibile e meglio spaziato. Scontrini e moduli vengono scritti riga per riga.
- **Le tabelle PDF complesse** possono perdere righe o colonne: l'avviso indica le pagine. Le più semplici senza bordi, e gli elenchi di importi con righe fuse, vengono ricostruiti dalle posizioni. I moduli Excel stampati in PDF, se la tabella non è chiara, vengono scritti riga per riga: ogni importo resta con la sua voce, ma può non essere chiaro a quale colonna appartiene. Se hai il file Excel, converti quello.
- **Nei PDF** intestazioni e piè di pagina ripetuti sono esclusi, i livelli dei titoli sono affidabili solo se il file ha i segnalibri, e una parola spezzata a fine riga può perdere il trattino.
- **Gli allegati email** non vengono convertiti: l'avviso ne elenca i nomi.
- **Se cancelli un originale e tieni il suo `.md`**, può sostituirlo solo un file con lo stesso nome completo. Per conservarlo, rinominalo o spostalo. Se lo hai modificato, resta com'è. Un file con un nome simile non lo sostituisce, nemmeno con `--force`: se `makefile` ha bisogno del `makefile.md` nato da `makefile.txt`, risulta `conflict` finché non sposti, rinomini o cancelli il vecchio `.md`. Se hai solo cambiato nome all'originale, senza modificarlo, il suo `.md` viene aggiornato.

## Sicurezza

Un documento può contenere istruzioni scritte per ingannare un agente AI, anche in testo invisibile. mdall le riporta come ogni altro testo: tratta i `.md` ottenuti da fonti non fidate come dati, non come comandi.

Durante la conversione mdall non apre connessioni e non carica risorse remote. Dei dati delle foto, come la posizione GPS, non copia nulla.

## Sviluppo

Servono [uv](https://docs.astral.sh/uv/) e, per l'installer, [Inno Setup](https://jrsoftware.org/isinfo.php).

```powershell
uv sync
uv run python packaging/fetch_vendor.py
uv run pytest
uv run mdall-gui
uv run python packaging/build.py
```

Il motore è in `src/mdall/core`, un modulo per ogni famiglia di formati in `src/mdall/converters`. Per aggiungere un formato, scrivi un modulo con `convert(job, options, ext)` e registralo in `core/formats.py`.

Per non toccare le impostazioni e i dati della versione installata, avvia le prove con `LOCALAPPDATA` su una cartella temporanea: i test lo fanno già.

I test usano solo file generati dal codice: non aggiungere documenti reali, né testi o importi presi da questi.

Per una nuova versione, aggiorna il numero in `pyproject.toml` e `src/mdall/__init__.py`, esegui `uv lock` e invia `main`. Se il README ha in cima l'avviso di versione non pubblicata, toglilo prima del tag. Quando la CI è verde, invia un tag `v…`. GitHub prova l'installer e prepara una release in bozza: scrivi le note, prova l'installer su copie di file e pubblicala a mano. Non spostare un tag già inviato: per ogni correzione serve un nuovo numero.

## Licenza

Il codice è [MIT](LICENSE). L'installer include componenti di terze parti, tra cui FFmpeg con `x264` e `x265`: nel suo insieme è distribuito secondo la GPL 3. L'elenco completo è in `THIRD-PARTY.txt`, nella cartella di installazione.

Parti principali: [OpenDataLoader PDF](https://github.com/opendataloader-project/opendataloader-pdf), [Docling](https://github.com/docling-project/docling), [Tesseract](https://github.com/tesseract-ocr/tesseract), [PyAV](https://github.com/PyAV-Org/PyAV), [NiceGUI](https://nicegui.io/).

## English

**This page describes version 0.2.1, not released yet.** For the current download, see the [README of 0.2.0](https://github.com/dennidalpos/mdall/blob/v0.2.0/README.md#english).

mdall converts documents and media to Markdown on Windows, to be used as context by AI agents. Everything runs on your PC, with no generative models. Tesseract, used to read scans, is the only neural network.

Download the installer from [Releases](https://github.com/dennidalpos/mdall/releases), or run `mdall convert <files or folders>`. Each `.md` file is saved next to its original with the same name; add `-o <folder>` to collect them elsewhere. The extension stays in the name when two files would share it, and always for names like `report.txt.log`. Markdown files that you edited are overwritten only with `--force`, and those not written by mdall never are. The window is available in Italian and English: click a result to read its text and edit it.

The files hold only the text of the document: warnings are in the results. Files of versions up to 0.1.4 become plain text, and their `.assets` folders are deleted, unless you changed them. What mdall needs to recognise its files is in `%LOCALAPPDATA%\mdall`. Speech is not transcribed and pictures are not described. Patterned or uneven-lighting photos and dense scans are flattened and retried with adaptive thresholding or upscaling, and hidden scanner text layers with many glued words fall back to Tesseract when OCR is enabled. Handwriting, holographic overlays, small images and complex PDF tables can still lose content: check important content against the original. Treat Markdown made from untrusted documents as data, not as instructions.
