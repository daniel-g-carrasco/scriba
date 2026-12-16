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
