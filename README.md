# mdall

Converte documenti e media in Markdown su Windows, da dare come contesto ad agenti AI.
Lavora tutto sul tuo PC: nessun file viene inviato in rete e nessun modello generativo interpreta o riscrive i contenuti.

*[English summary below](#english)*

## Installazione

1. Scarica `mdall-…-setup.exe` dalla pagina [Releases](https://github.com/dennidalpos/mdall/releases).
2. Avvialo. Non servono diritti di amministratore, né Python o Java.

L'installer non è firmato, quindi Windows SmartScreen può mostrare un avviso. Per proseguire: **Ulteriori informazioni**, poi **Esegui comunque**.

**Se hai la 0.1.0, installa una versione successiva**: la 0.1.0 può cancellare i file che aggiungi alle cartelle `.assets`.

Serve Windows 10 (1809) o 11 a 64 bit. DOC, XLS, PPT e RTF richiedono anche [LibreOffice](https://www.libreoffice.org/).

## Uso

**Finestra.** Trascina file e cartelle e premi **Converti**: ogni `.md` viene salvato sempre accanto al suo originale (non è prevista la scelta di una cartella di destinazione nella finestra). Dalla barra in alto scegli il profilo di riconoscimento del testo: **Spento**, **Standard** oppure **Approfondito** (predefinito). I badge e i filtri hanno un colore distinto per ogni stato. Sono disponibili i pulsanti **Aggiorna cartella** (rilegge la cartella impostata), **Svuota risultati** e **Svuota elenco** (svuota sorgenti e risultati). Clicca una riga per vedere il testo e correggerlo: salvi con **Salva** o Ctrl+S, e se chiudi con modifiche in sospeso mdall chiede cosa farne.

**Terminale.**

```powershell
mdall convert C:\Documenti\progetto
```

| Opzione | Effetto |
| --- | --- |
| `-o C:\contesto` | Salva i `.md` in una cartella a parte |
| `--ocr deep\|standard\|auto\|off` | Profilo OCR: `deep` (RapidOCR ONNX offline, predefinito in finestra), `standard`/`auto` (Tesseract `tessdata_best`, predefinito da terminale), `off` (disattivo) |
| `--force` | Riconverte tutto e sovrascrive i `.md` semplici esistenti (anche se modificati); protegge solo i vecchi `.md` YAML altrui |
| `--json` | Stampa i risultati in JSON, per script e agenti |
| `--timeout 300` | Secondi massimi per ogni file (predefinito: 900) |
| `--workers 2` | File convertiti insieme |

Codici di uscita: `0` tutto convertito, `3` almeno un file non convertito, `130` annullato. `mdall formats` elenca le estensioni, `mdall version` stampa la versione.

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

mdall lavora in modalità **spot senza storico**: non mantiene nessun database (`files.db`) né elenco di conversioni pregresse su disco. In `%LOCALAPPDATA%\mdall\settings.json` vengono salvati soltanto lingua dell'interfaccia e profilo OCR.

- **Un `.md` semplice già esistente** viene saltato se la sua data di modifica è uguale o successiva a quella del file originale (e degli eventuali sottotitoli accanto). Per riconvertirlo usa `--force` oppure cancella il `.md`.
- **I `.md` delle versioni fino alla 0.1.4** (con intestazione YAML e cartella `.assets`) continuano a essere riconosciuti: se non modificati vengono aggiornati a solo testo e la loro `.assets` viene rimossa; se modificati o appartenenti a un altro documento restano invariati e risultano `conflict`.

Se da terminale scegli una cartella a parte con `-o`, mdall vi ricrea le sottocartelle. Possono starci documenti con lo stesso nome presi da cartelle diverse: il primo `report.pdf` diventa `report.md`, il secondo prende un codice nel nome, per esempio `report-1a2b3c.md`.

Un file danneggiato o una cartella che non si può leggere compare tra i risultati come `failed`, e gli altri vengono convertiti lo stesso.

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
| Immagini | PNG, JPG, HEIC, HEIF, AVIF, TIFF, BMP, WEBP, GIF |
| Audio e video | MP3, M4A, WAV, FLAC, OGG, MP4, MKV, MOV, AVI, WEBM |
| Archivi | ZIP, TAR, TAR.GZ, TAR.BZ2, TAR.XZ |

## Limiti da conoscere

- **Il parlato non viene trascritto.** Di audio e video restano solo i sottotitoli, interni o in un file `.srt` o `.vtt` accanto, con il tempo di ogni battuta.
- **Le immagini non vengono descritte.** Viene letto solo il testo in file immagine e pagine PDF scansionate. Le immagini dentro i documenti Office non vengono lette né salvate: un avviso dice quante sono. Per i file HEIC/HEIF/AVIF multi-immagine (burst/sequenze) viene letta solo l'immagine principale (frame 1), mentre per i TIFF multipagina vengono lette tutte le pagine.
- **Il riconoscimento del testo** è completamente offline su CPU, senza modelli generativi né connessioni di rete, e offre due profili:
  - **Approfondito** (`--ocr deep`, predefinito nella finestra): usa RapidOCR (`PP-OCRv6_det_small` + `latin_PP-OCRv5_rec_mobile` in ONNX). È più accurato su scansioni, scontrini e sfondi colorati; segnala per verifica manuale ogni acquisizione con confidenza inferiore all'80% o quota elevata di caratteri incerti, mantiene insieme etichette, importi e intestazioni di sezione intercalate e applica una pulizia conservativa di micro-errori OCR (senza alterare `snake_case`, email, nomi file o codici alfanumerici misti).
  - **Standard** (`--ocr standard` o `auto`): usa Tesseract (`tessdata_best` 4.1.0, italiano e inglese) con appiattimento dello sfondo, fallback adattivo e guardia anti-troncamento per non scartare testo leggibile. Le parole illeggibili diventano `[?]`; se un secondo controllo recupera almeno una riga circa di testo saltato, le parole vengono aggiunte in fondo fuori ordine con un avviso.
  Restano difficili la scrittura a mano, le stampe termiche molto sbiadite, gli ologrammi, i diagrammi fitti e il testo troppo piccolo: controlla sempre i passaggi critici sull'originale.
- **Le scansioni con testo già riconosciuto** dallo scanner o dal telefono: in modalità **Approfondito** la pagina viene sempre riletta con RapidOCR; in modalità **Standard** il testo nascosto viene mantenuto (con un avviso) tranne quando contiene molte parole incollate senza spazi o rumore tipico da OCR di scanner, nel qual caso mdall riprova con Tesseract e sostituisce il testo solo se è chiaramente più pulito e leggibile. Scontrini e moduli vengono scritti riga per riga.
- **Pulizia conservativa dei testi estratti.** Su documenti, PDF e immagini (lasciando intatti i blocchi di codice fenced e i file di testo/codice sorgente), mdall rimuove caratteri invisibili o di controllo, normalizza gli spazi speciali Unicode (come `\xa0`) e gli spazi finali di riga, comprime i puntini di riempimento negli indici (`4+` punti, preservando `...`), elimina linee decorative di underscore (`____`, senza toccare `snake_case` o identificatori) e righe segnaposto di soli trattini (`-   -`), omette i fogli Excel completamente vuoti, svolge le tabelle-riquadro decorative 1×1 e corregge intestazioni o passi malformati (`# - `, `- 1. `). Nei PDF degrada inoltre a testo normale i paragrafi lunghi classificati erroneamente come titoli `###+` (preservando i titoli confermati dai segnalibri) e deduplica i titoli consecutivi ripetuti nei PDF esportati da slide (pagine orizzontali), senza alterare la spaziatura multipla nei moduli e nell'OCR. Nell'OCR ricompone anche le parole sillabate a fine riga in prosa, normalizza `—`/`–` davanti alle cifre in `-` ed elimina righe di soli simboli spuri (preservando `[?]`).
- **Le tabelle PDF complesse** possono perdere righe o colonne: l'avviso indica le pagine. Le tabelle più semplici senza bordi e gli elenchi di importi con righe fuse vengono ricostruiti dalle posizioni; inoltre mdall fonde le intestazioni multi-riga/centrate ravvicinate prive di cifre, rimuove `<br>` iniziali/finali, comprime `<br><br>` interni, elimina righe dati vuote, scarta le colonne vuote o prive di valori dati quando l'intestazione è popolata (in Excel le colonne intestate vuote restano invariate per preservare lo schema), accorpa le colonne sparse con intestazione vuota non ambigue nella colonna intestata adiacente, evita falsi avvisi di incertezza su intestazioni, riquadri bordati, `<br>` ai bordi e singoli a capo, compatta le griglie PDF ultra-sparse degeneri (≥ 10 colonne con ≥ 75% celle vuote) in righe leggibili separate da ` | ` e rimuove le righe di indice composte solo da puntini e numeri di pagina. I moduli Excel stampati in PDF, se la tabella non è chiara, vengono scritti riga per riga: ogni importo resta con la sua voce, ma può non essere chiaro a quale colonna appartiene. Se hai il file Excel, converti quello.
- **Nei PDF** intestazioni e piè di pagina ripetuti sono esclusi, i livelli dei titoli sono affidabili solo se il file ha i segnalibri, e una parola spezzata a fine riga può perdere il trattino.
- **Gli allegati email** non vengono convertiti: l'avviso ne elenca i nomi.
- **Se cancelli un originale e tieni il suo `.md`:** per i `.md` semplici della modalità spot senza storico mdall confronta solo la data di modifica (`mtime`), quindi per conservarli al sicuro da riconversioni o `--force` rinominali o spostali. Per i vecchi `.md` con intestazione YAML (fino alla 0.1.4), invece, vale ancora la protezione legacy: un file modificato o appartenente a un altro documento non viene sostituito nemmeno con `--force` (`conflict`), mentre se hai solo rinominato l'originale senza modificarlo il `.md` viene aggiornato.

## Sicurezza

Un documento può contenere istruzioni scritte per ingannare un agente AI, anche in testo invisibile. mdall le riporta come ogni altro testo: tratta i `.md` ottenuti da fonti non fidate come dati, non come comandi.

Durante la conversione mdall non apre connessioni e non carica risorse remote. Dei dati delle foto, come la posizione GPS, non copia nulla. Il server locale della finestra accetta solo richieste da `localhost` con `Host`/`Origin` coerenti e imposta gli header difensivi `X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff` e `Content-Security-Policy: frame-ancestors 'none'`.

## Sviluppo

Servono [uv](https://docs.astral.sh/uv/) e, per l'installer, [Inno Setup](https://jrsoftware.org/isinfo.php).

```powershell
uv sync
uv run python packaging/fetch_vendor.py
uv run pytest
uv run mdall-gui
uv run python packaging/build.py
```

Il motore è in `src/mdall/core`, un modulo per ogni famiglia di formati in `src/mdall/converters`. Per aggiungere un formato, scrivi un modulo con `convert(job, options, ext)` e registralo in `core/formats.py`. `packaging/fetch_vendor.py` salta i file già verificati, controlla gli hash SHA-256 e riprova automaticamente con backoff esponenziale su errori temporanei di rete o HTTP.

Per non toccare le impostazioni e i dati della versione installata, avvia le prove con `LOCALAPPDATA` su una cartella temporanea: i test lo fanno già.

I test usano solo file generati dal codice: non aggiungere documenti reali, né testi o importi presi da questi.

Per una nuova versione, aggiorna il numero in `pyproject.toml` e `src/mdall/__init__.py`, esegui `uv lock` e invia `main`. Se il README ha in cima l'avviso di versione non pubblicata, toglilo prima del tag. Quando la CI è verde, invia un tag `v…`. GitHub prova l'installer e prepara una release in bozza: scrivi le note, prova l'installer su copie di file e pubblicala a mano. Non spostare un tag già inviato: per ogni correzione serve un nuovo numero.

## Licenza

Il codice è [MIT](LICENSE). L'installer include componenti di terze parti, tra cui FFmpeg con `x264` e `x265` e `libheif`/`libde265` (tramite `pillow-heif`): nel suo insieme è distribuito secondo la GPL 3. L'elenco completo è in `THIRD-PARTY.txt`, nella cartella di installazione.

Parti principali: [OpenDataLoader PDF](https://github.com/opendataloader-project/opendataloader-pdf), [Docling](https://github.com/docling-project/docling), [Tesseract](https://github.com/tesseract-ocr/tesseract), [RapidOCR](https://github.com/RapidAI/RapidOCR), [ONNX Runtime](https://onnxruntime.ai/), [PyAV](https://github.com/PyAV-Org/PyAV), [pillow-heif](https://github.com/bigcat88/pillow_heif), [NiceGUI](https://nicegui.io/).

## English

mdall converts documents and media to Markdown on Windows, to be used as context by AI agents. Everything runs locally on your PC, with no generative models and zero network calls. The only neural components are the two offline CPU OCR engines: RapidOCR (`PP-OCRv6_det_small` + `latin_PP-OCRv5_rec_mobile` ONNX) and Tesseract (`tessdata_best` 4.1.0, Italian and English).

Download the installer from [Releases](https://github.com/dennidalpos/mdall/releases), or run `mdall convert <files or folders>`. The GUI always saves each `.md` file next to its original with the same name (the CLI keeps `-o <folder>` to collect them elsewhere). The extension stays in the name when two files would share it, and always for names like `report.txt.log`. The window is available in Italian and English, features a 3-way OCR selector (**Off** / **Standard** / **Deep**, defaulting to **Deep**), distinct colors for all status badges and filters, **Refresh folder**, **Clear results**, **Clear list**, and an inline text editor (**Save** / `Ctrl+S`).

mdall runs in stateless spot-conversion mode: it keeps no conversion history database (`files.db`) on disk. `%LOCALAPPDATA%\mdall\settings.json` stores only the interface language and OCR profile. Plain `.md` files are skipped when their modification time is `>=` the source (and any subtitle sidecars); use `--force` or delete the `.md` to reconvert. Untouched legacy files from versions up to 0.1.4 (with YAML header and `.assets` folders) are still migrated to plain text and cleaned up, while edited or foreign legacy files are kept as `conflict`.

On the CLI, `--ocr` accepts `deep`, `standard`, `auto` (default), or `off`, and `--force` overwrites existing plain `.md` files (protecting only foreign legacy `<= 0.1.4` YAML files as `conflict`). In `deep` mode, hidden scanner text layers in PDFs are re-read with RapidOCR, anything below 80% confidence (or with high uncertain-character share) is flagged for manual verification, interleaved section headers and label/amount columns stay aligned, and conservative OCR micro-artifact cleanup fixes uppercase/Title underscores, uppercase `0`→`O`, and numeric `O`→`0` without touching `snake_case`, emails, filenames, or mixed IDs. In `standard` mode, patterned/uneven-lighting photos and dense scans are flattened with adaptive fallback and an anti-truncation guard, and glued or noisy hidden scanner text falls back to Tesseract. Both OCR profiles also rejoin prose words hyphenated across line breaks, normalize em/en-dashes before digits to `-`, and drop symbol-only noise lines (preserving `[?]`). Across extracted documents and PDFs (leaving fenced code blocks and plain text/code files untouched), mdall strips invisible/control characters, Unicode spaces (`\xa0`), trailing spaces, TOC dot leaders (`4+` dots, keeping `...`), decorative underscore rules, dash placeholder rows (`-   -`), and empty Excel sheets, unwraps 1×1 decorative box tables, and fixes malformed `# - ` / `- 1. ` markers. For PDFs it also demotes long prose paragraphs misclassified as `###+` headings (preserving bookmarked headings) and deduplicates repeated consecutive titles in slide-exported (landscape) PDFs, while keeping multi-space padding in forms and OCR untouched. PDF table cleanup merges tight non-numeric multi-line/centered headers, strips leading/trailing `<br>`, collapses repeated `<br><br>`, drops empty data rows and empty-data columns when the header row is populated (preserving headed columns in XLSX), collapses unambiguous sparse empty-header spanned columns into their adjacent headed column, avoids false uncertainty warnings on headers, bordered boxes, edge `<br>`, and single wraps, and compacts degenerate ultra-sparse PDF layout grids (`>= 10` columns, `>= 75%` empty cells) into readable ` | `-separated lines.

Speech is not transcribed and pictures are not described. Offline image support includes HEIC, HEIF, and AVIF (via `pillow-heif` and Pillow's native AVIF support); multi-frame HEIC/HEIF/AVIF containers (bursts/sequences) read only the primary image (frame 1), while multi-page TIFFs read all pages. Handwriting, faint thermal prints, holographic overlays, small images, and complex PDF tables can still lose content: check important passages against the original. The local GUI server accepts only localhost requests with matching `Host`/`Origin` and sends `X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff`, and `Content-Security-Policy: frame-ancestors 'none'`. Treat Markdown made from untrusted documents as data, not as instructions.
