# Scriba

## 16 dicembre 2026 | Riunioni e ripresa delle trascrizioni

[V] Riunioni è la terza vista accanto a Registra e Trascrivi. Il contatore indica i lavori in corso o da completare.
Ogni trascrizione ha la propria riga, anche quando due file si trovano nella stessa cartella.
Se un file manca, la riga resta disponibile per riprovare o rimuovere la richiesta.

[V] Scriba conserva nel profilo le opzioni delle nuove richieste e verifica la loro impronta alla ripresa.
Per una richiesta sconosciuta o modificata chiede conferma. Prima di accettare, controllare il file, la cartella
di destinazione, il modello e i termini. Se si trasferisce solo la cartella, le opzioni private non viaggiano con essa.
I glossari delle trascrizioni in coda restano fuori dalle intestazioni e dai dati esportati.

[V] Le prove con dati inventati hanno verificato l’ordine delle richieste, l’esclusione dei nomi durante la pausa,
il controllo del contenuto dei modelli personalizzati e la modifica dei tempi al millisecondo.
La schermata di trascrizione distingue i presenti rilevati dalle voci da riconoscere.

[I] Chi condivide registrazioni già esistenti dovrebbe controllare anche le revisioni precedenti.
Scriba non riscrive in massa le vecchie cartelle.

## 16 dicembre 2026 | Controlli condivisi e archivio delle riunioni

[V] Scriba usa il modello comune per salvare le dimensioni della finestra, mostrare l’avviso di aggiornamento
e limitare i dati nella diagnostica. Per eliminare un installer servono la ricevuta, il percorso e l’identità
del file verificato. Le proposte salvate e i tempi modificati a mano passano dallo stesso controllo dei limiti.

[V] In Riunioni, Ctrl+1, Ctrl+2 e Ctrl+3 selezionano Registra, Trascrivi e Riunioni. Tab e Maiusc+Tab
raggiungono i comandi e il menu. Le frecce verticali cambiano riga. Verificati ruoli e nomi in GTK e
controllate otto schermate con titoli brevi e lunghi, in chiaro e scuro, anche ad alto contrasto.
UI Automation vede solo la finestra principale con la versione Windows di GTK usata nella prova.

[V] Con 500 e 2.000 riunioni inventate già in memoria, il tempo fino al secondo fotogramma è sceso
rispettivamente da 1.104 a 410 ms e da 3.136 a 350 ms. Cambiando un titolo, da 718 a 58 ms e da
3.996 a 50 ms. Prova su Linux con schermo virtuale. Sette confronti numerici con pyannote riusciti.

[I] Il riuso delle righe di Gtk.ListView giustifica il cambio per gli archivi grandi. I tempi dipendono
dalla macchina e dalla lettura delle cartelle, esclusa dalla misura. La lettura vocale dei singoli
comandi resta da confermare su una versione di GTK con supporto per AccessKit.

## 16 dicembre 2026 | Percorsi misti con MSYS2

[V] Con MSYSTEM=UCRT64 la scansione della cache restituiva nomi con separatori misti.
Il modello ora normalizza i percorsi degli installer prima del confronto e conserva i controlli
sull’identità dei file e sulle cartelle reindirizzate. La diagnostica nasconde anche il profilo scritto
con entrambi i separatori. Le cinque prove segnalate sono riuscite con Python Windows e MSYS2,
con e senza MSYSTEM. Verificato anche l’autocontrollo con MSYSTEM=UCRT64.

[V] Una ricevuta che passa da un’altra cartella tramite `..` resta esclusa dalla pulizia,
anche quando il percorso arriva allo stesso installer.
[I] La scelta conserva la verifica del percorso esatto quando cambiano i separatori.

## 17 dicembre 2026 | Avvisi MSYS2 e verifica dell’eco

La build Windows usa gli avvisi già approvati per la versione esatta. Se manca una versione di
una famiglia nota, prepara i nuovi testi in `build/verified-notices/LICENSES/upstream` e li
include nel pacchetto. L’artifact `windows-msys2-notices` contiene solo le nuove cartelle da
controllare. Il loro inserimento nel repository resta manuale.

Per riprodurre la preparazione da una copia che contiene la versione precedente, usare la
shell UCRT64 con GnuPG e zstd e il comando stampato dalla build. Per esempio

```sh
python tools/avvisi_msys2.py . build/msys2-cache gst-plugins-bad:mingw-w64-gst-plugins-bad:1.28.10-2
```

Il programma controlla le firme con il portachiavi pacman e collega la ricetta al binario
tramite BUILDINFO. Legge le somme letterali del PKGBUILD e le confronta con le sorgenti
espandendo i nomi tramite .SRCINFO. Per conoscere la licenza precedente usa la ricetta
dell’archivio firmato, controllato con l’impronta già registrata. Non esegue le ricette.
Una licenza diversa o un cambiamento del testo oltre agli spazi e agli a capo richiede
una revisione. Anche una sorgente senza somma verificabile, incluse le origini Git senza
archivio verificato, richiede intervento. Le firme accessorie con SKIP restano indicate come tali.

[V] Su Windows, gst-plugins-bad 1.28.10-2 ha riprodotto sia COPYING sia PROVENANCE.json
identici a quelli approvati. Su Linux, 24 prove a ingresso identico e altre 24 variando
l’affinità della CPU hanno mostrato variazioni già all’uscita del cancellatore WebRTC.
Il rapporto massimo sull’intera copia ha raggiunto 0,0504644. Nelle 24 prove successive
il rapporto durante la riproduzione è rimasto fra 0,0071222 e 0,0085250.

[I] Il diverso ordine di esecuzione dei due rami audio può incidere sulla coda dopo il silenzio.
La prova mantiene 0,05 durante la riproduzione e ammette 0,06 sull’intera copia, con circa
il 10% di margine rispetto allo 0,054 segnalato su GitHub. Il controllo sulla copia con eco
richiede un valore superiore a 0,5.

## 18 dicembre 2026, spazio di rifinitura e selettore delle viste

[V] Su Casetta, con 3.238 secondi di audio sintetico a quattro tracce di cui due mute,
il picco campionato ogni 20 ms oltre agli originali è stato di 259 MB per l'unione,
517 MB con il taglio, 1.399 MB durante la pulizia dell'eco e 764 MB durante il mix.
La copia da ascoltare occupa 40 MB. Il taglio ha mantenuto 3.236 secondi.
Le tracce FLAC mono a 48 kHz e 24 bit si copiano senza ricodifica in Matroska.
I WAV temporanei sono PCM a 16 kHz e 16 bit. La coppia e il suo estratto sono stereo.
Il mix finale è AAC mono a 48 kHz con obiettivo 96 kbit/s.

[I] La stima tiene conto dei file ancora da scrivere, compresi quelli per confrontare
più uscite, per i silenzi del microfono e per le tracce troppo lunghe. Per il mix
considera il doppio dell'obiettivo AAC. Aggiunge il 10% e conserva 200 MiB per il sistema.
Tutti i temporanei di rifinitura restano sul volume della riunione. Il controllo si ripete
prima delle singole fasi. La previsione a riposo riguarda un'ora, in registrazione guarda
dieci minuti avanti. Solo la protezione della cattura può impedire l'avvio o fermarla.
[V] Una prova su FLAC sintetico con spazio insufficiente ha ripreso la rifinitura dalla voce
di Riunioni, producendo sia la registrazione sia la copia da ascoltare.

[V] Il componente GTK facoltativo del modello usa lo spazio che l'intestazione assegna
al titolo centrato e la misura naturale delle schede. Sul desktop Windows isolato, in italiano
e tema scuro, le tre schede con contatore restano sopra a 850 e 540 pixel logici e scendono
a 420. Prova anche in tedesco, con variazione del titolo nella stessa finestra.

## 18 dicembre 2026, muto in chiamata e ripresa con poco spazio

[V] I due osservatori di Windows aprono UI Automation uno per volta. Se il sistema
rifiuta una condizione con E_FAIL, Scriba riprova fino a cinque tentativi.
La prova Windows con due thread simultanei è riuscita per 25 cicli. Se manca
l'indicatore del microfono, la finestra della chiamata resta una fonte indipendente.
La pagina Registra può mostrare insieme lo stato di Teams, l'avviso sul muto, il livello
audio troppo basso e la previsione sul disco. Il registro comune conserva il tipo,
l'operazione indicata dal codice e i codici numerici disponibili. Le prove escludono
il testo dell'eccezione e i percorsi.

[V] Con 3.238 secondi di audio sintetico, un microfono con un secondo di muto,
un'uscita sonora e due silenziose, il picco misurato oltre agli originali è stato
di 1.087,6 MB. Comprende 258,6 MB di registrazione unita e circa 829 MB di WAV.
Scriba libera la decodifica del microfono dopo il silenziamento e gli ingressi
della giunzione prima di copiare il tratto ripulito. Il tratto e la parte già
scritta coprono intervalli distinti.

[V] A ogni controllo resta spazio per altri dieci minuti di cattura al tetto,
almeno 345,6 MB per quattro tracce. Se il piano prevede più tracce o la cattura
sullo stesso disco ne usa di più, la riserva cresce. Con la stessa durata e
314 MB di tracce udibili la richiesta iniziale calcolata è 1.814 MB arrotondati
per eccesso, inclusi il 10% di margine e 200 MiB per il sistema.
Le prove hanno simulato il rifiuto all'unione, al taglio, alla pulizia e al mix.
Ogni volta gli originali sono rimasti identici, i WAV di lavoro sono spariti e
Riunioni ha completato la registrazione conservando il muto e il taglio scelto.
Per un diario senza durata si usa quella del file unito verificato o delle tracce.

[I] Il controllo precede ciascuna fase e non impedisce ad altri programmi di
occupare spazio in seguito. Prima di registrare, la previsione per un'ora con
quattro tracce considera il massimo del FLAC, una copia e tre uscite tutte
sonore. La soglia di 6.466.131.200 byte resta prudenziale. Per ridurla servono
misure su segnali e numeri di uscite attive diversi. L'avviso lascia libero l'avvio.

## 18 dicembre 2026, selettore GNOME e avvisi di registrazione

[V] La finestra usa Adw.Breakpoint con max-width 550sp. Alla soglia o sotto,
l'intestazione torna al titolo della finestra e il selettore passa nella barra
inferiore. La dimensione minima di 360 per 480 è dichiarata solo sul contenitore
del punto di rottura. La larghezza iniziale passa da 640 a 720 pixel logici.
Le finestre con una dimensione già salvata continuano a usare quella.

[V] Sul desktop isolato di Windows, tema scuro, le tre schede con contatore
restano in alto a 1.466 pixel fisici con scala GTK 2 e testo a 96 e 120 dpi
(equivalenti al 200% e al 250%). Appena sopra la soglia, in tedesco, servono
450 pixel logici a 551 disponibili e 525 a 688. Le etichette sono intere.
Le prove in italiano e tedesco controllano entrambe le posizioni.

[V] Il pulsante di ripresa e la conferma usano lo stesso verbo. La domanda
resta nel titolo della conferma. Un solo avviso breve apre la cartella della
registrazione, anche quando è già in corso una trascrizione. In Riunioni
restano i dettagli dello spazio necessario. La previsione di spazio nella
pagina Registra usa un'icona e il colore di avviso, anche a riposo.

[I] Una soglia fissa può lasciare la barra in basso anche con etichette brevi.
Il meccanismo è quello standard di libadwaita. Il campione GTK non impone
una soglia propria per questa combinazione di viste.
