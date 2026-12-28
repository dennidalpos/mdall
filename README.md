# mdall

Converte documenti e media in Markdown su Windows, da dare come contesto ad agenti AI.
Lavora tutto sul tuo PC: nessun file viene inviato in rete e nessun modello generativo interpreta o riscrive i contenuti.

*[English summary below](#english)*

## Installazione

1. Scarica `mdall-…-setup.exe` dalla pagina [Releases](https://github.com/dennidalpos/mdall/releases).
2. Avvialo. Non servono diritti di amministratore, né Python o Java.

L'installer non è firmato, quindi Windows SmartScreen può mostrare un avviso. Per proseguire: **Ulteriori informazioni**, poi **Esegui comunque**.

**Se hai la 0.1.0, installa la 0.1.2 o una versione successiva**: la 0.1.0 può cancellare i file che aggiungi alle cartelle `.assets`.

Serve Windows 10 (1809) o 11 a 64 bit. DOC, XLS, PPT e RTF richiedono anche [LibreOffice](https://www.libreoffice.org/).

## Uso

**Finestra.** Trascina file e cartelle e premi **Converti**: ogni `.md` viene salvato accanto al suo originale. Clicca una riga per vedere il Markdown.

**Terminale.**

```powershell
mdall convert C:\Documenti\progetto
```

| Opzione | Effetto |
| --- | --- |
| `-o C:\contesto` | Salva i `.md` in una cartella a parte, con un indice |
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
  bilancio.assets\            immagini estratte
  offerta.docx
  offerta.docx.md             stesso nome di offerta.pdf: resta anche l'estensione
  offerta.pdf
  offerta.pdf.md
```

Il `.md` ha lo stesso nome dell'originale. L'estensione resta in due casi:

- **Il nome è già preso**, come per `offerta.pdf` e `offerta.docx`.
- **Il file ha due estensioni note**: `report.txt.log` diventa sempre `report.txt.log.md`, perché `report.txt.md` può servire a `report.txt`.

I `.md` già presenti in una cartella non vengono riconvertiti. I file dentro un archivio finiscono nella cartella `nome.zip.contents`.

Per rifare un documento usa `--force`, oppure cancella il `.md`. Se hai cancellato la cartella `.assets`, o una delle immagini del documento, basta rilanciare la conversione: viene rifatto, a meno che tu abbia modificato il `.md`.

mdall non cancella i tuoi file. Toglie solo i propri `.md` con un nome che non serve più, se non li hai modificati:

- **I file che aggiungi a una cartella `.assets`** restano anche quando il documento viene riconvertito. Se modifichi un'immagine estratta, la tua copia resta con un numero nel nome, per esempio `image-1 (1).png`.
- **Se un altro `.md` accanto usa le immagini** di una cartella `.assets`, per esempio una copia rinominata, quelle immagini restano com'erano anche dopo una riconversione. Le immagini nuove prendono un altro nome se serve, per esempio `image-1-1.png`, quindi la cartella può crescere. Le vecchie vengono tolte alla prima riconversione in cui nessun altro `.md` usa la cartella.
- **I `.md` che non sono di mdall** non vengono sovrascritti, nemmeno con `--force`.
- **Se mdall viene chiuso mentre scrive**, può restare una cartella `.mdall-` seguita da 8 caratteri: non viene convertita né toccata e compare tra i risultati come `conflict`, da controllare e poi eliminare perché può contenere file tuoi.
- **Se modifichi un `.md` mentre il suo documento viene convertito**, le tue modifiche restano e il risultato è `conflict`, se non usi `--force`.
- **Se manca il `.md`**, la sua cartella `.assets` viene riusata solo se è intatta (ha i file che mdall vi ha scritto, elencati in `_mdall.json`), se viene da un documento con lo stesso nome e se nessun altro `.md` accanto ne usa le immagini, per esempio il vecchio che hai rinominato. Altrimenti resta com'è, e il nuovo `.md` prende il nome con l'estensione. Se converti l'intera cartella, i file di una `.assets` modificata vengono trattati come file da convertire.
- **Le cartelle create dalla versione 0.1.0** non hanno l'elenco: mdall conserva tutto, quindi possono restare vecchie immagini non più usate.

Se scegli una cartella a parte, mdall vi ricrea le sottocartelle e aggiunge `_index.md`, l'elenco dei documenti con stato e avvisi. Se hai modificato l'indice a mano, la tua versione resta come `_index (1).md`. Un `_index.md` che non è di mdall non viene toccato: in quel caso l'elenco non viene scritto, e `_index.md` compare tra i risultati come `conflict`.

Nella cartella a parte possono stare documenti con lo stesso nome presi da cartelle diverse, anche in esecuzioni separate. Il primo `report.pdf` diventa `report.md`, il secondo prende un codice nel nome, per esempio `report-1a2b3c.md`, e lo conserva alle conversioni successive. Per riconoscerli, mdall scrive nel `.md` un codice della cartella di origine, mai il suo nome. Se sposti la cartella di origine, il documento conta come nuovo e ottiene un secondo `.md`. Senza codice sono solo i `.md` salvati accanto all'originale, che nessun altro documento sostituisce finché l'originale è lì, e quelli creati fino alla versione 0.1.3, che vengono aggiornati dal primo documento con lo stesso nome. Fanno eccezione i nomi come `report.txt.log`: se il `.md` sembra di un altro documento resta com'è, e il nuovo prende il codice nel nome.

Ogni file inizia con origine, formato, stato, avvisi e hash. I segni `<!-- page: 3 -->`, `<!-- slide: 3 -->` e `<!-- sheet: 3 -->` permettono all'agente di citare il punto esatto.

Un file danneggiato o una cartella che non si può leggere compare tra i risultati come `failed`, e gli altri vengono convertiti lo stesso.

Se rilanci la conversione, i file invariati vengono saltati. Dopo un aggiornamento di mdall vengono invece riconvertiti. Un `.md` che hai modificato a mano non viene sovrascritto, se non usi `--force`.

### Se aggiorni da una versione fino alla 0.1.3

Alla prima conversione mdall rifà tutti i documenti e sistema i nomi vecchi:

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
| `conflict` | Lasciato com'era: `.md` o `.assets` modificati, non di mdall o di un altro documento, `_index.md` non di mdall, cartella `.mdall-` rimasta |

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

- **Il parlato non viene trascritto.** Di audio e video restano metadati, capitoli e sottotitoli, interni o in un file `.srt` o `.vtt` accanto.
- **Le immagini non vengono descritte.** Viene letto solo il testo in file immagine e pagine PDF scansionate. Le immagini dentro i documenti Office vengono salvate accanto al testo, non lette.
- **Il riconoscimento del testo** usa Tesseract in italiano e inglese. È l'unica parte basata su una piccola rete neurale. Può sbagliare: il testo letto così è sempre segnalato. Nelle immagini poco chiare le parole illeggibili diventano `[?]`. Se la confidenza media è buona ma molte righe sono lette male, il testo resta com'è e un avviso dice di controllarlo. Lo stesso avviso compare se un secondo controllo trova almeno una riga circa di testo stampato saltata del tutto: le parole lette con buona confidenza vengono aggiunte in fondo al testo della pagina o dell'immagine, in un blocco a parte e fuori ordine, dove può finire anche qualche frammento di figura. Altre parole possono mancare ancora. Restano senza avviso le poche parole saltate, la scrittura a mano e il testo troppo piccolo o poco leggibile: controlla soprattutto diagrammi, schermate e colonne fitte.
- **Le scansioni con testo già riconosciuto** dallo scanner o dal telefono mantengono quel testo, errori compresi, con un avviso. Scontrini e moduli vengono scritti riga per riga.
- **Le tabelle PDF complesse** possono perdere righe o colonne: l'avviso indica le pagine. Le più semplici senza bordi, e gli elenchi di importi con righe fuse, vengono ricostruiti dalle posizioni. I moduli Excel stampati in PDF, se la tabella non è chiara, vengono scritti riga per riga: ogni importo resta con la sua voce, ma può non essere chiaro a quale colonna appartiene. Se hai il file Excel, converti quello.
- **Nei PDF** intestazioni e piè di pagina ripetuti sono esclusi, i livelli dei titoli sono affidabili solo se il file ha i segnalibri, e una parola spezzata a fine riga può perdere il trattino.
- **Gli allegati email** vengono elencati, non convertiti.
- **Se cancelli un originale e tieni il suo `.md`**, può sostituirlo solo un file con lo stesso nome completo. Per conservarlo, rinominalo o spostalo. Se lo hai modificato, resta com'è. Un file con un nome simile non lo sostituisce, nemmeno con `--force`: se `makefile` ha bisogno del `makefile.md` nato da `makefile.txt`, risulta `conflict` finché non sposti, rinomini o cancelli il vecchio `.md`. Se hai solo cambiato nome all'originale, senza modificarlo, il suo `.md` viene aggiornato.

## Sicurezza

Un documento può contenere istruzioni scritte per ingannare un agente AI, anche in testo invisibile. mdall le riporta come ogni altro testo: tratta i `.md` ottenuti da fonti non fidate come dati, non come comandi.

Durante la conversione mdall non apre connessioni e non carica risorse remote. La posizione GPS delle foto non viene copiata nel testo, ma resta nel file originale.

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

I test usano solo file generati dal codice: non aggiungere documenti reali, né testi o importi presi da questi.

Per una nuova versione, aggiorna il numero in `pyproject.toml` e `src/mdall/__init__.py`, esegui `uv lock` e invia `main`. Quando la CI è verde, invia un tag `v…`. GitHub prova l'installer e prepara una release in bozza: scrivi le note, prova l'installer su copie di file e pubblicala a mano. Non spostare un tag già inviato: per ogni correzione serve un nuovo numero.

## Licenza

Il codice è [MIT](LICENSE). L'installer include componenti di terze parti, tra cui FFmpeg con `x264` e `x265`: nel suo insieme è distribuito secondo la GPL 3. L'elenco completo è in `THIRD-PARTY.txt`, nella cartella di installazione.

Parti principali: [OpenDataLoader PDF](https://github.com/opendataloader-project/opendataloader-pdf), [Docling](https://github.com/docling-project/docling), [Tesseract](https://github.com/tesseract-ocr/tesseract), [PyAV](https://github.com/PyAV-Org/PyAV), [NiceGUI](https://nicegui.io/).

## English

mdall converts documents and media to Markdown on Windows, to be used as context by AI agents. Everything runs on your PC, with no generative models. Tesseract, used to read scans, is the only neural network.

Download the installer from [Releases](https://github.com/dennidalpos/mdall/releases), or run `mdall convert <files or folders>`. Each `.md` file is saved next to its original with the same name; add `-o <folder>` to collect them elsewhere. The extension stays in the name when two files would share it, and always for names like `report.txt.log`. Files you add to a pictures folder (`.assets`) are kept when a document is converted again, and Markdown files not written by mdall are never overwritten. An `_index.md` you edited is kept as `_index (1).md`. If you have version 0.1.0, install 0.1.2 or later: 0.1.0 can delete files added to those folders. The window is available in Italian and English.

Every file states its source, status and warnings. Speech is not transcribed and pictures are not described. Handwriting, small images and complex PDF tables can lose content: check important content against the original. Treat Markdown made from untrusted documents as data, not as instructions.
