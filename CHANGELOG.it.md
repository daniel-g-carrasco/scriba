# Novità di Scriba

## [0.1.27] - 2026-12-29

### Correzioni
- Su Wayland, un clic sull’icona nell’area di notifica riporta Scriba in primo piano quando l’ambiente desktop fornisce il codice di attivazione.
- I valori del numero di partecipanti e del tempo di arresto dopo una chiamata sono allineati agli altri campi.

### Aggiunte
- La firma dell’inventario Flatpak ora indica il tag della versione.

## [0.1.26] - 2026-12-19

### Correzioni
- La rifinitura non chiede più molto più spazio su disco di quello che usa: la stima viene da ciò che scrive davvero. Se lo spazio non basta, il messaggio dice quanto serve e quanto ce n’è, che la registrazione è salva e che si completa da Riunioni; i file temporanei vengono tolti.
- Registra, Trascrivi e Riunioni stanno di nuovo in alto nell’intestazione e scendono in basso solo quando la finestra è stretta. Al primo avvio la finestra si apre abbastanza larga.
- All’avvio della registrazione l’indicatore del microfono di Windows e la finestra della call vengono aperti uno alla volta, con un nuovo tentativo: prima, ogni tanto, uno dei due non si apriva e per quella registrazione mancavano i nomi o il muto.
- Una registrazione avviata mentre un’altra riunione è in rifinitura ha la sua riserva di spazio.
- Il pulsante per riprendere una trascrizione dice «Riprendi trascrizione»; alla fine della registrazione c’è un solo avviso, con il pulsante «Apri cartella».

### Aggiunte
- Un avviso prima e durante la registrazione quando lo spazio su disco potrebbe non bastare per rifinire. La registrazione non viene mai impedita né fermata.
- Scriba dice quando non riesce a leggere l’indicatore del microfono o la finestra della call, e quando non riconosce più una call di Teams, per esempio dopo un suo aggiornamento.
- Il registro degli errori riporta l’operazione e il codice numerico dell’errore, senza percorsi né nomi.

## [0.1.25] - 2026-12-16

### Modifiche
- Riunioni è la terza vista accanto a Registra e Trascrivi, con un contatore delle riunioni che chiedono qualcosa. Le azioni si fanno dalla riga, anche da tastiera, e un elenco di migliaia di riunioni si apre subito.
- Il taglio controlla subito i valori scritti a mano e mostra i millesimi di secondo.

### Correzioni
- In pausa Scriba non legge più i nomi dei partecipanti né i dati della call, e l’audio della pausa resta fuori dalle tracce salvate.
- I modelli Whisper personalizzati vengono controllati sul contenuto prima di usarli.
- Una trascrizione interrotta riprende solo con un permesso salvato nel proprio profilo.
- Le trascrizioni in coda mantengono il loro ordine, partono una volta sola e restano disponibili anche se un’altra sorgente sparisce; i glossari in attesa non finiscono nelle esportazioni.
- Gli aggiornamenti cancellano solo gli installer scaricati e verificati da Scriba, riconosciuti dal percorso esatto e dall’identità del file.
- Le segnalazioni di errore nascondono la cartella dell’utente.
- Le impostazioni si salvano senza bloccare la finestra e sono tutte scritte prima della chiusura.
- I presenti alla call non si confondono più con il numero di voci scelto per la trascrizione.

## [0.1.24] - 2026-12-16

### Correzioni
- Su Windows si registra di nuovo. Nella 0.1.23 la pagina Registra poteva chiedere a GStreamer i suoi elementi mentre l’anteprima d’ascolto stava ancora cercando i plugin, e diceva che il registratore mancava anche se era installato.

### Aggiunte
- `Scriba.exe --self-check` controlla il programma installato: registrazione, ascolto, rimozione dell’eco, motori di trascrizione, traduzioni e connessioni sicure. Ogni pacchetto per Windows e Linux viene ora controllato così prima di essere pubblicato.

## [0.1.23] - 2026-12-15

### Aggiunte
- Il pulsante Riunioni elenca ogni riunione con il suo stato (in registrazione, in rifinitura, da completare, taglio da scegliere, da trascrivere, in trascrizione, trascritta) e l’azione per ciascuna. Le registrazioni non finite aspettano lì invece di essere proposte una alla volta all’apertura.
- Si può registrare di nuovo appena la registrazione precedente è salvata, mentre viene ancora rifinita; rifiniture e trascrizioni procedono una alla volta, con precedenza alla registrazione.
- Le trascrizioni si possono mettere in coda e riprendono dopo un riavvio.
- Il controllo del taglio mostra la forma d’onda della registrazione, la fa ascoltare dal cursore e mette l’inizio o la fine nel punto in ascolto (Ctrl+1 e Ctrl+2).

### Modifiche
- Il taglio proposto non ferma più la rifinitura: dopo 120 secondi viene tenuta solo la call, e il taglio si può allargare dopo dall’originale.
- Chiudendo Scriba durante una registrazione, le tracce vengono salvate e rifinite alla riapertura.

## [0.1.22] - 2026-12-15

### Correzioni
- Quando Scriba non ha niente da proporre di tagliare (nessuna call vista, niente da togliere alla fine), tiene tutta la registrazione senza chiedere «Taglia o Tieni tutto?», così la rifinitura non si ferma più su quella domanda. Il taglio si può sempre scegliere in Trascrivi.

## [0.1.21] - 2026-12-14

### Aggiunte
- Trascrivi dice cosa è stato letto nella call (Teams o Google Meet): quante persone, te compreso, e i loro nomi, già messi nel conteggio. Dopo la trascrizione i nomi vengono proposti alle voci.
- Nella pagina Modelli si possono togliere Preciso e i file di modelli che questa versione non usa più, dopo una conferma.

### Correzioni
- Una registrazione interrotta durante una call lunga si può di nuovo completare. «Completa» non fallisce più con «Non è stato possibile avviare ffmpeg» quando da Teams sono stati letti molti nomi, e la registrazione non viene più riproposta a ogni apertura.
- Quando una registrazione si è interrotta mentre registrava, la sua durata si ricava dalle tracce: la traccia di un dispositivo sparito viene accorciata invece di rendere la registrazione lunga molte ore.
- La pagina Modelli non mostra più una barra vuota quando i modelli sono pronti.
- La barra della rifinitura della registrazione ha la stessa larghezza in tutti i passi.

## [0.1.19] - 2026-12-06

### Modifiche
- Le call di Teams si riconoscono dagli identificatori fissi dei controlli di Teams, così la call, il pulsante del microfono e i partecipanti sono seguiti in qualunque lingua di Teams; le parole italiane e inglesi restano come riserva.
- Con il pannello Partecipanti di Teams aperto, i nomi dei partecipanti e il numero di persone si leggono da lì.

### Correzioni
- Il nome predefinito di una riunione immediata di Teams («Riunione con …») non viene più proposto come titolo della riunione.

## [0.1.18] - 2026-12-06

### Modifiche
- Il microfono spento nella call si legge dall’indicatore del microfono di Windows nella lingua in cui Windows è installato, non solo in italiano e inglese.
- Le call di Google Meet e il microfono spento si riconoscono anche dall’aspetto della barra della call (il pulsante rosso per uscire, il pulsante rosso del microfono), così Meet è seguito in qualunque lingua. Quando le parole di Meet sono riconosciute, decidono ancora loro.

## [0.1.17] - 2026-12-06

### Aggiunte
- Google Meet nel browser è seguito come Teams: inizio e fine della call (con lo stop automatico e «Solo la call»), il microfono che la call usa, il microfono spento in Meet, i nomi dei partecipanti, chi parla e il titolo della scheda.
- Trascrizione in 43 lingue scelte in base all’accuratezza pubblicata di Whisper, più il riconoscimento automatico.
- L’interfaccia è disponibile anche in spagnolo, portoghese, francese e tedesco.
- Modelli Whisper personalizzati: un file ggml sul computer o un file su Hugging Face, controllati prima dell’uso. Se un modello non si può usare, trascrive Fast e il risultato dice perché.

### Modifiche
- Il titolo proposto per la riunione viene solo dalla call: il titolo di Teams o di Meet, altrimenti «Call con …» con i nomi dei partecipanti. Se non c’è nessuno dei due resta la data: una frase della conversazione non diventa mai il titolo.

### Correzioni
- Con la scelta automatica Scriba non apre più il microfono di cuffie Bluetooth inutilizzate, che le portava in qualità telefonica e le faceva frusciare anche fuori dalle call. Se è l’unico microfono, la riga del dispositivo lo dice.
- Scriba trova di nuovo l’indicatore del microfono di Windows su Windows 11 24H2, dove è cambiato, per seguire il microfono spento nella call.
- Un elemento di Teams che sparisce mentre viene letto non riempie più il registro degli errori.

## [0.1.16] - 2026-11-27

### Correzioni
- Lo stop della registrazione non resta più fermo su «sto chiudendo i file della registrazione» quando un dispositivo audio smette di rispondere: dopo qualche secondo Scriba salva l’audio registrato fino a lì e prosegue, e nei risultati lo dice. «Salta la rifinitura» funziona anche in quel passo; alla riapertura Scriba propone di completare la registrazione.

## [0.1.15] - 2026-11-25

### Aggiunte
- Nelle call a due su Teams, Scriba può proporre il nome dell’altra persona per l’unica voce remota anche senza il bordo di chi parla. Se il titolo di Teams coincide con il nome dell’interlocutore, Scriba propone «Call con …».

### Correzioni
- Su Windows, spostare una finestra secondaria su uno schermo con un'altra scala non cambia più la dimensione del testo nelle altre finestre di Scriba. Scriba segue la scala dello schermo principale, come le altre app: su uno schermo a un'altra scala è Windows a ridimensionare la finestra.
- Nomi da Teams riconosce anche i bordi di chi parla più spessi e rientrati rispetto al margine della tessera. Il diario della registrazione riporta anche lo scostamento e lo spessore della fascia rilevata per lato.

## [0.1.14] - 2026-11-24

### Aggiunte
- Da riga di comando puoi elencare e aprire le riunioni, cercare nei testi e dare un nome alle voci. L’uscita JSON è disponibile per gli altri programmi.
- Scriba salva il massimo di persone viste in Teams, te compreso, e lo propone in Trascrivi.
- La registrazione conserva i conteggi delle letture Teams per minuto. La riga Nomi da Teams avvisa dopo cinque minuti senza bordi di chi parla riconosciuti.
- Un nome letto in un tratto della call può essere proposto per tutta la voce e per voci simili sentite altrove. Nei risultati si vede da dove viene ogni proposta.

### Modifiche
- Scegli il taglio su una sola barra allo stop. Trascrivi mostra la parte tenuta e permette di modificarla partendo dall’originale completo.
- Il salvataggio dei nomi aggiorna i file della trascrizione. Il bilanciamento aggiorna la stessa copia da ascoltare.
- L’anteprima del bilanciamento dura fino a 25 secondi e preferisce un tratto in cui si sentono bene sia la tua voce sia le altre.
- Registrazione e trascrizioni stanno nella stessa cartella. Scriba aggiunge il titolo se lo conosce allo stop e aggiorna la cartella quando lo cambi.
- Gli avvisi audio durante la registrazione sono brevi e in alto. I dettagli sulla rimozione dell’eco compaiono nei risultati.
- Alla fine della call, la finestra mostra il tempo che manca allo stop. La notifica di Windows offre Ferma e Continua anche dall’area di notifica.

### Correzioni
- Su Windows Scriba non si chiude in errore se un campo di testo è attivo quando si chiude la finestra o si aggiorna la pagina dei risultati.
- I campioni delle voci partono rapidamente dalla copia da ascoltare e si fermano quando lasci i risultati o chiudi la finestra.
- Il parlato veloce viene segnalato meno spesso come dubbio per la sola quantità di testo.
- Le battute del microfono mantengono il loro posto anche prima e dopo una lunga pausa nella registrazione.
- Se usi ancora «Io», il nome che dai alla voce del microfono viene salvato nelle Preferenze. Puoi annullare dal messaggio di conferma.
- I tratti in cui eri muto nella call diventano silenzio nella copia da ascoltare e nella trascrizione. La rimozione dell’eco e la sua percentuale considerano solo il tempo in cui il microfono era aperto. La traccia originale conserva il suono.
- Scriba legge i nomi di chi parla in Teams sugli schermi ad alta risoluzione, dove il bordo può essere largo un solo pixel.

## [0.1.13] - 2026-11-23

### Aggiunte
- Quando una call finisce (una riunione di Teams, o un programma di chiamata che rilascia il microfono), Scriba propone di fermare la registrazione e, senza risposta, si ferma da solo dopo cinque minuti. L'attesa si cambia nelle Preferenze; con 0 lo stop automatico è spento. Una riunione in presenza non si ferma mai da sola.
- Dopo lo stop scegli **Solo la call** o **Tutta la registrazione** prima della rimozione dell'eco e del mix. Senza risposta, dopo due minuti Scriba tiene la call; la registrazione completa resta nelle revisioni precedenti.
- Puoi tagliare l'inizio e la fine di una registrazione senza ricodificarla; l'originale resta nelle revisioni precedenti.
- Le registrazioni interrotte da un crash, da un'interruzione di corrente o da un'uscita forzata vengono proposte da completare alla riapertura di Scriba, dal passo in cui si erano fermate.
- **Salta la rifinitura** fa uscire prima senza perdere nulla; la copia da ascoltare si crea dopo dalla scheda Trascrivi.

### Modifiche
- Dopo lo stop una sola barra mostra il tempo che manca e l'ora di fine, anche nell'area di notifica e nel dialogo di uscita.
- Il salvataggio della registrazione è più veloce: l'eco si cerca e si toglie solo dove il microfono e le uscite sono attivi.

### Correzioni
- Dopo una call, un microfono aperto dal programma di chiamata (per esempio quello della webcam) non prende più il posto di quello che stava registrando.

## [0.1.12] - 2026-11-22

La 0.1.11 non è mai uscita: le sue costruzioni si sono fermate per una traduzione mancante. La 0.1.12 contiene le stesse modifiche.

### Correzioni
- Quando un'uscita audio passa in un'altra (su Linux un programma di effetti come EasyEffects che manda il suono alle casse; altrove un loopback o un cavo virtuale), Scriba registrava le stesse voci su due tracce: ogni frase veniva trascritta due volte e le voci divise in troppi parlanti. Ora Scriba riconosce le tracce con lo stesso suono, ne trascrive una, lascia la copia fuori dall'audio da ascoltare e lo dice. Il numero di parlanti che scegli torna a valere. Le registrazioni già fatte si correggono trascrivendole di nuovo.
- Su Linux la registrazione non costringe più il resto dell'audio del sistema a blocchi brevissimi: gli effetti che non tenevano il passo gracchiavano mentre si spostavano le finestre.

## [0.1.10] - 2026-11-20

### Modifiche
- Quando trova un aggiornamento, Scriba mostra un avviso in basso con «Aggiorna…» e una notifica di Windows. Puoi aprire la finestra di aggiornamento da uno dei due avvisi o cercare gli aggiornamenti dal menu.

### Correzioni
- Le finestre di dialogo su Windows mostrano una sola linea sopra i pulsanti.

## [0.1.8] - 2026-11-19

### Aggiunte
- Durante la creazione della copia da ascoltare, Scriba mostra la traccia in lavorazione e quanto audio ha elaborato.
- Con il rilevamento di Teams attivo, Scriba può avvisarti quando una riunione rilevata sembra terminata e assegnare i nomi alle voci quando la corrispondenza è univoca.
- Scriba propone un titolo modificabile da Teams o dalla trascrizione. Le nuove esportazioni usano data e titolo.

### Modifiche
- Il cursore cambia il bilanciamento mentre ascolti l'anteprima. Il pulsante mantiene la stessa larghezza tra ascolto e arresto.

### Correzioni
- Le tracce che durano molto più della registrazione vengono limitate nella copia finale. Gli originali sono conservati.
- Scriba raggruppa gli avvisi sulle tracce silenziate. Apostrofi, e commerciali e parentesi angolari vengono mostrati correttamente.
- Se manca il tuo nome, puoi inserirlo dalla pagina Risultato quando scegli «La mia voce».
- L'installer Windows mostra l'icona di Scriba.

## [0.1.7] - 2026-11-18

### Modifiche
- Scriba propone la finestra dell'aggiornamento una volta per versione, quando il lavoro in corso è finito. Con «Più tardi» l'aggiornamento resta disponibile nella barra.

### Correzioni
- Quando GitHub limita le richieste, Scriba controlla la pagina del rilascio. Prima di avviare l'installer ne verifica l'impronta e la firma.
- Su Windows, all'apertura o al ripristino della finestra, Scriba controlla gli aggiornamenti se sono passati almeno 30 minuti dall'ultimo controllo riuscito. Se è al lavoro, aspetta che il lavoro finisca.
- Il controllo manuale funziona durante la prova della scheda video e l'ascolto. Se deve aspettare, Scriba spiega il motivo e poi mostra l'esito.
- Le riunioni si riaprono anche se una riga della trascrizione ha gli orari invertiti. Scriba corregge la riga, la marca come dubbia e spiega la correzione nella pagina Risultato.

## [0.1.6] - 2026-11-17

### Aggiunte
- Riconoscimento delle voci più preciso con community-1. I quattro modelli vocali si scaricano al primo avvio e dopo l'aggiornamento, per circa 33 MB.
- Il riconoscimento delle voci usa la scheda video tramite Vulkan quando è disponibile e passa automaticamente al processore se necessario. Il metodo precedente resta disponibile.
- Le proposte modificabili distinguono più voci nello stesso riquadro di Teams e propongono un nome comune per voci molto simili. Le riunioni precedenti si riaprono anche senza connessione.
