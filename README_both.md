# Hikvision Access Control (Home Assistant)

Integrazione nativa (HACS) per controller di accessi Hikvision con ISAPI (testato su DS-K2604T).
I sottodispositivi usano l'API `ChildDeviceInfo` di Home Assistant Core 2026.11.2; le versioni precedenti non sono state verificate.

La versione nel manifest viene incrementata a ogni modifica.

## Installazione
1. HACS → ⋮ → *Repository personalizzati* → URL di questo repository, categoria *Integrazione*.
2. Scarica, riavvia Home Assistant.
3. *Impostazioni → Dispositivi e servizi → Aggiungi integrazione → Hikvision Access Control* (IP, porta, utente, password).

## Entità
- Gli ID delle entità iniziano con `hikaccess_` dopo il dominio. Per le porte seguono lo schema `sensor.hikaccess_<dispositivo>_<porta>_<entità>` e `button.hikaccess_<dispositivo>_<porta>_apri`. Gli ID generati delle entità esistenti possono cambiare con la versione 1.00: controllare automazioni, dashboard e altre configurazioni. Un successivo cambio di nome della porta non rinomina automaticamente gli ID già registrati.
- `sensor` **Ultimo evento**: mostra il nome del catalogo, eventualmente rinominato, e, per eventi di accesso, il nome utente o il codice scheda se il nome non è disponibile. La porta è indicata nel valore generale ma non in quello specifico della porta. Gli attributi includono descrizione originale, utente, scheda, porta, lettore e codici major/minor. Il sensore mostra solo l'ultimo evento inoltrato: un evento successivo può sostituirlo rapidamente. I codici scheda possono essere PIN e il valore del sensore può essere conservato nello storico di Home Assistant.
- `sensor` **Schede registrate**, **Utenti** (elenco nomi negli attributi), **Porta N** (stato)
- `button` **Apri [nome porta]** per ogni porta dichiarata compatibile con il comando ISAPI `open`. È un comando momentaneo, non indica lo stato della serratura. I pulsanti non vengono creati se le capability non sono leggibili o non dichiarano `open`.

## Eventi (push)
Per impostazione predefinita ascolta `alertStream` ISAPI. In *Dispositivi e servizi → Hikvision Access Control → Configura → Sorgente eventi* si può scegliere SDK e la relativa porta (8000 per impostazione predefinita) per ogni dispositivo. La sorgente scelta è esclusiva; gestione utenti, schede, porte e stato continua a usare ISAPI. SDK usa un processo isolato per dispositivo e richiede Linux x86_64 e le librerie 6.1.11.40; ARM64 non è ancora supportato. Le credenziali sono trasmesse al processo attraverso stdin, non negli argomenti. I problemi di connessione sono segnalati nel registro; dopo un errore di credenziali SDK non viene effettuato un nuovo tentativo automatico.

Le librerie SDK proprietarie sono escluse dal repository: per l'uso personale devono essere fornite separatamente nella cartella `custom_components/hikvision_access_control/lib-amd64-6.1.11.40` sul sistema Home Assistant. Il core di Home Assistant OS usa musl, mentre l'SDK richiede glibc: il worker parte quindi con il runtime glibc locale in `custom_components/hikvision_access_control/runtime-glibc` (loader e librerie glibc in `lib/`, Python 3.12 glibc in `python/`), avviato tramite il proprio loader `ld-linux-x86-64.so.2`; se l'host ha già glibc viene usato Python di sistema. Anche il runtime è escluso dal repository. Un'installazione da HACS non fornisce né SDK né runtime.

L'integrazione lancia `hikvision_access_control_event` con `user`, `employee_no`, `card`, `door`, `door_name`, `major`, `minor`, `description`, `time`. `name` resta il nome dell'evento nel catalogo; `display_name` aggiunge il nome porta quando il dispositivo invia un `doorNo` valido. Il sensore usa `display_name` e può aggiungere utente o scheda per gli eventi di accesso. Se il numero non è presente non viene dedotto dal lettore. Usalo come trigger nelle automazioni. Il log memorizzato ISAPI del controller viene scartato alla connessione; l'SDK richiede gli eventi in tempo reale, senza recupero degli eventi offline.

Con SDK, lo sblocco citofono con codice, scheda, volto o impronta aggiorna anche l'autenticazione autorizzata; la scheda illegale e l'allarme «troppi codici errati» aggiornano il tentativo rifiutato. Gli sblocchi remoti (centrale, app, Bluetooth, QR) non sono considerati autenticazioni. Gli allarmi citofono SDK (porta non chiusa/aperta, forzatura, manomissione, coercizione, SOS, suonata, zona) sono eventi `VideoIntercomAlarm` con codice `intercom_alarm:<tipo>` e `lockId` in `raw`. Il codice digitato non è un campo documentato dall'SDK: per uno sblocco con codice, `raw.controlSource` riporta il campo grezzo dell'SDK solo a scopo diagnostico, e per un codice errato il dispositivo segnala soltanto l'allarme ripetuto, senza il valore. Un evento di sblocco resta distinto dallo stato fisico della porta. Il numero serratura SDK del citofono è disponibile in `raw.lockId` nell'evento generale e non viene convertito automaticamente nel numero porta ISAPI. I dati effettivamente trasmessi e la compatibilità dipendono da dispositivo e firmware: verificare gli eventi prima di usarli in automazioni.

Il collegamento SDK con il runtime glibc è stato provato su un ambiente musl (Alpine) con login e sottoscrizione riuscite sul citofono strada; i payload degli eventi e il funzionamento nell'ambiente Home Assistant non sono ancora stati verificati. Gli allarmi SDK non decodificati vengono segnalati una volta per codice nel registro.

## Catalogo eventi
Ogni tipo di evento ricevuto entra in un catalogo, con nome leggibile ricavato dalla tabella ISAPI (es. "Valid Card Authentication Completed").
*Dispositivi e servizi → Hikvision Access Control → Configura*:
- **Scegli eventi da inoltrare**: solo quelli selezionati generano l'evento `hikvision_access_control_event` e aggiornano "Ultimo evento". Di default sono inoltrati gli eventi del controllo accessi, non gli altri (es. videoloss).
- **Rinomina un evento**: il nome scelto compare nell'attributo `name` dell'evento e nel sensore.
Tutti gli eventi (inoltrati o no) restano nel log degli ultimi 200, leggibile con il servizio `get_event_log`.
I messaggi periodici `videoloss` con stato `inactive` e `activePostCount` 0 o 1 sono trattati come heartbeat e non entrano nel catalogo o nel log. Gli eventi già registrati non vengono eliminati.

### Automazioni per autenticazioni

Per ogni dispositivo sono disponibili i sensori generali **Porte - Ultimo evento**, **Porte - Orario ultimo evento**, **Porte - Ultimo accesso** (`accepted`/`rejected`, visualizzati come Autorizzato/Rifiutato), **Porte - Ultimo utente**, **Porte - Ultimo input** e **Porte - Ultima porta**. Se risultano più porte, ogni porta ha un sottodispositivo con i cinque sensori specifici, il proprio stato e il pulsante di apertura quando disponibili. Il sottodispositivo usa il numero ISAPI come identità stabile e il nome della porta come nome visualizzato; lettori e antimanomissione rimangono sul dispositivo principale. Con una sola porta rimane solo il dispositivo principale e non si duplicano i sensori evento; le vecchie entità evento per porta singola vengono rimosse quando il conteggio è noto. La configurazione delle porte viene rilevata all'avvio: ricaricare l'integrazione se cambia. Gli eventi senza numero di porta valido, come quelli dei citofoni SDK, aggiornano solo i sensori generali.

**Ultimo input** mostra il codice dell'ultima autenticazione, autorizzata o rifiutata. Per un codice autorizzato mostra anche l'eventuale descrizione salvata; il codice rifiutato è mostrato senza descrizione. Se il dispositivo non trasmette il codice, il valore diventa sconosciuto. **Orario ultimo evento** mostra data e ora trasmesse dal dispositivo per l'ultimo evento inoltrato, incluso il fuso se presente; se l'orario non è fornito diventa sconosciuto. Entrambi i nuovi sensori iniziano senza valore fino al primo evento pertinente, poi il valore viene ripristinato dopo i riavvii. Le vecchie entità «Ultimo autorizzato» e «Ultimo rifiutato» vengono rimosse: aggiornare eventuali automazioni e dashboard che le usavano. Gli attributi includono i dettagli ricevuti, tra cui `card`, `result` e `time`.

L'ultimo stato e i suoi attributi, incluso l'orario originale se disponibile, vengono ripristinati da Home Assistant al riavvio anche per **Ultimo evento**. Il ripristino non genera eventi di accesso: il valore può quindi essere precedente al riavvio. Quando manca il nome, l'integrazione può ricavarlo da una corrispondenza univoca tra scheda e utente presenti sullo stesso dispositivo, aggiornata circa ogni cinque minuti. Non viene indovinato per schede sconosciute, ambigue o in conflitto con la matricola trasmessa.

Dalla versione 0.92 i dati dei sensori evento vengono salvati separatamente anche quando un'interruzione rende l'entità non disponibile. Se il valore è già andato perso prima dell'aggiornamento, è necessario un nuovo evento prima che possa essere ripristinato. Le richieste ISAPI negoziano una nuova challenge Digest; un 401 `invalidOperation` senza challenge dopo l'invio dell'autorizzazione è segnalato come errore dell'operazione, non come password errata. Altri 401 possono ancora richiedere la riautenticazione.

Per attivare un'automazione a ogni tentativo, anche se lo stesso codice viene ripetuto, usare l'evento `hikvision_access_control_authentication`, non la sola variazione dello stato del sensore. Il payload include `config_entry_id`, `device`, `result` (`accepted`/`rejected`), `user`, `employee_no`, `card`, `door`, `door_name`, `reader`, `time`, `code`, `major` e `minor`. I codici scheda nell'evento dedicato sono stringhe: gli zeri iniziali sono conservati se inviati dal dispositivo. Non tutti i dispositivi inviano tutti i campi. I sensori e l'evento considerano solo i tipi di autenticazione riconosciuti e abilitati nel filtro del catalogo; altri eventi restano gestiti normalmente.

Esempio: reagire a ogni tentativo con un codice rifiutato su un dispositivo:

```yaml
triggers:
  - trigger: event
    event_type: hikvision_access_control_authentication
    event_data:
      device: "192.0.2.10"
      result: rejected
      card: "43443"
actions:
  - action: scene.turn_on
    target:
      entity_id: scene.esempio
```

Per un utente autorizzato, usare `result: accepted` e `user: "Nome utente"`; `employee_no` identifica la matricola. Al posto di `device` si può usare `config_entry_id`, ricavandolo dai dati di un evento. `accepted` significa autenticazione riuscita, non conferma fisica dell'apertura: l'evento di sblocco è distinto. Un rifiuto non prova da solo un'effrazione. Testare i dati effettivi prima di usarli in automazioni di sicurezza.

Per configurarlo nell'interfaccia: in **Strumenti per sviluppatori → Eventi**, ascoltare `hikvision_access_control_authentication` e fare una prova per controllare i campi realmente ricevuti. Poi in **Impostazioni → Automazioni e scene**, creare un'automazione con trigger **Evento**, inserire il tipo `hikvision_access_control_authentication` e nei dati dell'evento, per esempio:

```yaml
device: "192.0.2.10"
result: rejected
card: "43443"
```

Sostituire IP e codice con quelli effettivi e aggiungere come azione l'attivazione della scena desiderata. Per un'altra scheda, creare un'altra automazione con il suo codice e la sua scena. Un trigger sullo stato del sensore è utile quando interessa un cambiamento, ma non garantisce un'attivazione per letture identiche consecutive.

I codici trasmessi come schede possono essere PIN: sensori, attributi, eventi, storico, log persistente dell'integrazione e backup possono contenerli. Anche gli eventi non inoltrati sono conservati nel log dell'integrazione. Limitare l'accesso a Home Assistant e valutare le impostazioni del registratore prima di usare questa funzione.

## Lettori e antimanomissione
Sul DS-K2604T i dati non sono chiari, quindi i sensori **Lettore N** e **Antimanomissione** sono creati ma disabilitati (i lettori risultati online sono abilitati) e mostrano il valore grezzo negli attributi. Abilitali da *Entità* per verificare sul campo.

## Dispositivi supportati
Controllori di accessi e postazioni porta (es. DS-KD8003) con `UserInfo`/`CardInfo` ISAPI. I limiti (porte, schede per utente, PIN, numero stanza) si leggono dalle capability di ogni dispositivo: la postazione porta non ha PIN e ha una sola porta per utente. Stato porte, lettori e antimanomissione compaiono solo se il dispositivo li espone.

## Importazione / copia utenti
- `copy_users`: copia utenti e schede da un dispositivo a un altro (vanno aggiunti entrambi).
- `export_users` / `import_users`: stesso formato JSON, per backup o caricamento da elenco (`pin` opzionale in import).
- Le porte non valide per il destinatario vengono scartate, gli errori sono nel risultato per utente. I PIN non sono leggibili dal dispositivo, quindi non si copiano.

## Pannello "Accessi Hikvision"

Voce nella barra laterale (solo amministratori), con una schermata principale e le funzioni avanzate:

- **Per utente**: ogni riga mostra in alto nome, matricola e schede, sotto le porte raggruppate per dispositivo e le descrizioni delle schede. Le modifiche restano in attesa fino a **Salva modifiche**; deselezionare l'ultima porta rimuove l'utente e le sue schede da quel dispositivo. La rimozione dall'ultimo dispositivo richiede conferma e fa perdere le informazioni non conservate altrove. PIN e altre impostazioni specifiche possono andare persi già alla rimozione da un solo dispositivo. I PIN non vengono copiati.
- Ogni codice scheda può avere una descrizione libera (ad esempio badge, PIN trasmesso come scheda, anello RFID). Dopo aver aggiunto un codice, esci dal campo delle schede per compilare la sua descrizione e salva la riga. Le descrizioni sono condivise per codice fra dispositivi e salvate in Home Assistant, non sul dispositivo; rimangono anche quando una scheda viene rimossa. Per cancellarne una, svuota il campo e salva. Sono incluse nei backup di Home Assistant e i codici possono contenere dati sensibili.
- Le persone sono associate esclusivamente tramite la stessa matricola. Se nomi o schede differiscono, il pannello lo segnala; modificando un campo, il nuovo valore viene applicato ai dispositivi con porte selezionate. Prima della scrittura vengono verificati i dati letti e i limiti dei dispositivi, quindi viene riletta la situazione per confermare le modifiche; eventuali esiti parziali richiedono un aggiornamento della schermata. Le modifiche in attesa sono conservate solo nella pagina aperta.
- **Per dispositivo**: dispositivi con modello e riquadri per porta con le caselle degli utenti, filtrabili per utente e dispositivo. Sono visibili anche utenti non ancora associati, che possono essere autorizzati; al salvataggio vengono aggiunti al dispositivo con le loro schede. Le caselle mostrano i permessi configurati, non l'accesso effettivo di un utente disattivato. In **Impostazioni utenti del dispositivo** si trovano modifica, creazione ed eliminazione (e PIN/interno dove supportati).
- Nell'intestazione di ogni dispositivo è possibile scrivere **Note** indipendentemente dagli utenti. Il salvataggio parte quando il campo o la finestra perde il focus; attendere che scompaia l'indicatore di salvataggio prima di chiudere la pagina. In caso di errore la bozza rimane nella pagina e si può riprovare. Sono memorizzate in Home Assistant per configurazione del dispositivo, non sul dispositivo, e sono incluse nei backup; svuotare il campo e uscire per eliminarle. Rimuovendo e aggiungendo nuovamente l'integrazione del dispositivo le note non vengono automaticamente riassociate.
- Le modifiche alle porte condividono la stessa bozza tra le due viste: **Salva modifiche** applica tutte le modifiche in attesa per quell'utente, anche se inserite nell'altra vista.
- Il selettore **Lingua** permette di scegliere italiano o inglese per il pannello; la scelta è memorizzata nel browser. Configurazione e servizi seguono la lingua di Home Assistant; i nomi delle entità seguono la lingua del server alla creazione, mentre i nomi impostati dall'utente o dal dispositivo non vengono tradotti.

I nomi delle porte sono letti dal dispositivo all'avvio e aggiornati circa ogni cinque minuti. Se una lettura fallisce, viene mantenuto l'ultimo nome disponibile; in assenza di un nome viene mostrato il numero della porta. Gli errori sono riportati nei registri di Home Assistant.

Lettori del DS-K2604T: 2 per porta (lettore 1/2 = porta 1, 3/4 = porta 2, ...); vengono create le entità dei lettori rilevati online.

## Servizi
`set_user` (nome, porte, PIN, validità), `delete_user`, `add_card`, `delete_card`, `open_door`, `get_event_log`, `export_users`, `import_users`, `copy_users`.

## Note
- Se `alertStream` risponde 400 `deployExceedMax`, verificare eventuali altri client collegati: l'integrazione riprova con backoff, registra l'errore e mostra una notifica persistente in Home Assistant (una per dispositivo, rimossa alla ricezione del primo evento).
- Dopo un 401 non si ritenta automaticamente, per evitare il blocco dell'account. Il 401 `invalidOperation` senza challenge, ricevuto dopo l'invio dell'autenticazione, ferma lo stream senza richiedere nuovamente la password; utenti e schede restano disponibili. La causa del rifiuto dello stream deve essere verificata sul dispositivo.
- Ogni richiesta negozia HTTP Digest senza riutilizzare challenge delle richieste precedenti; le richieste ordinarie allo stesso dispositivo sono serializzate. Lo stream mantiene una connessione indipendente.
- Per un 401, il registro riporta dispositivo, endpoint, negoziazione Digest e gli eventuali codici ISAPI della risposta, senza registrare la password o gli header di autenticazione.
- Terminali **DS-K1T801M** e simili: non usano ISAPI, non supportati (vedi `archive/`).
- `archive/addon-hikmanager`: prototipo precedente (add-on + MQTT), non più mantenuto.
