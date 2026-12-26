<p align="center">
  <img src="docs/images/logo.png" width="112" alt="Backup Drop">
</p>

<h1 align="center">Backup Drop</h1>

<p align="center">
  Μικρή εφαρμογή επιφάνειας εργασίας που στέλνει αρχεία και φακέλους στο δικό σου Telegram bot.<br>
  Σύρε κάτι στο παράθυρο ή όρισε ένα path και άφησέ το να τρέχει με πρόγραμμα.
</p>

<p align="center">
  <a href="README.md">English</a> · <b>Ελληνικά</b>
</p>

<p align="center">
  <img src="docs/images/dashboard.png" alt="Το Backup Drop στέλνει έναν φάκελο στο Telegram" width="860">
</p>

## Τι κάνει

- **Drag and drop.** Σέρνεις αρχεία ή φακέλους. Οι φάκελοι γίνονται zip αυτόματα.
- **Μεγάλα αρχεία.** Τα bots του Telegram ανεβάζουν έως 50 MB ανά αρχείο, οπότε τα μεγαλύτερα σπάνε σε κομμάτια των 49 MiB
  (`όνομα.zip.001`, `όνομα.zip.002`, …). Το τελευταίο κομμάτι έχει στο σχόλιο το `sha256` ολόκληρου του αρχείου.
- **Αυτόματα backup.** Ορίζεις αρχείο ή φάκελο και διάστημα. Με το «Μόνο αν άλλαξε» ενεργό, δεν στέλνεται τίποτα αν δεν άλλαξε κάτι. Το app κρατά αρχείο με ό,τι έχει ήδη σταλεί (μικρή βάση ανά πηγή), οπότε δεν ξαναστέλνει αμετάβλητα αρχεία ούτε μετά από αποτυχία ή αλλαγή στο job.
- **Μόνο οι αλλαγές (προαιρετικό).** Με το «Μόνο τα αρχεία που άλλαξαν» σε job φακέλου, κάθε φορά στέλνονται μόνο τα νέα και τα αλλαγμένα αρχεία σε `...-changes.zip`. Το πρώτο backup, και ένα ακόμα κάθε 7 μέρες, είναι πλήρες. Για επαναφορά: το τελευταίο πλήρες και μετά τα `changes` με τη σειρά.
- **Μία κάρτα ανά backup.** Όνομα, αριθμός, πρώτο ή πλήρες ή μόνο αλλαγές, μέγεθος, προηγούμενο backup, τι άλλαξε ανά φάκελο και κατάσταση που ενημερώνεται όσο ανεβαίνει. Τα κομμάτια έρχονται σιωπηλά από κάτω. Τα τεχνικά αρχεία (`.git`, `node_modules`) μόνο μετριούνται και η πλήρης λίστα έρχεται ως ένα αρχείο κειμένου. Πατώντας το hashtag της κάρτας βλέπεις ό,τι ανήκει σε εκείνο το backup.
- **Εντολές από το Telegram.** `/backup`, `/backup όνομα`, `/list`, `/status`. Ακούει μόνο στο chat που έχεις ορίσει.
- **Καρτέλα «Ένωση».** Ενώνει τα κομμάτια που κατέβασες, ελέγχει ότι δεν λείπει κανένα και συγκρίνει το αποτέλεσμα με το `sha256`.
- **Στο background.** Προαιρετική εκκίνηση με το σύστημα, με εικονίδιο στη menu bar (macOS) ή στο tray (Windows, Linux).
- **Τοπικά.** Το token μένει σε αρχείο που διαβάζεις μόνο εσύ. Δεν υπάρχει λογαριασμός, telemetry ή server.

Η εφαρμογή είναι για προσωπικά αρχεία (project, σημειώσεις, ρυθμίσεις, exports). Δεν αντικαθιστά σοβαρό σύστημα backup.

## Εγκατάσταση

Χρειάζεσαι Python 3.10+ και ένα Telegram bot ([οδηγός](docs/telegram-setup.md), δύο λεπτά).

### macOS

```sh
git clone https://github.com/NikosTzivas/backup-drop.git
cd backup-drop
./scripts/build-mac.sh
cp -R "dist/Backup Drop.app" /Applications/
```

Το πρώτο build φτιάχνει virtual environment και εγκαθιστά `pywebview` και PyObjC (λίγα λεπτά).
Η εφαρμογή τρέχει το Python που βρίσκεται μέσα σε αυτόν τον φάκελο, οπότε μην τον μετακινήσεις. Αν τον μετακινήσεις, ξανατρέξε το `./scripts/build-mac.sh`.

### Windows

Στο PowerShell:

```powershell
git clone https://github.com/NikosTzivas/backup-drop.git
cd backup-drop
powershell -ExecutionPolicy Bypass -File scripts\install-windows.ps1
```

Φτιάχνει `.venv` μέσα στον φάκελο, εγκαθιστά τις βιβλιοθήκες και προσθέτει συντόμευση **Backup Drop** στο Start Menu (με `-Desktop` και στην επιφάνεια εργασίας).
Μην μετακινήσεις τον φάκελο· αν το κάνεις, ξανατρέξε το script. Το `-Uninstall` αφαιρεί τις συντομεύσεις και την εκκίνηση με τα Windows.
Χρειάζεται Python 3.10+ ([python.org](https://www.python.org/downloads/windows/), με τικ στο "Add python.exe to PATH") και το Edge WebView2 (υπάρχει στα Windows 11).
Η υποστήριξη Windows είναι καινούργια και έχει δοκιμαστεί λιγότερο.

### Linux (Debian, Ubuntu, Linux Mint)

```sh
git clone https://github.com/NikosTzivas/backup-drop.git
cd backup-drop
./scripts/install-linux.sh
```

Εγκαθιστά GTK, WebKitGTK και βιβλιοθήκη tray με `apt`, αντιγράφει την εφαρμογή στο `~/.local/share/backup-drop-app` και προσθέτει εικονίδιο στο μενού.
Για update τρέξε το ξανά. Απεγκατάσταση: `./scripts/install-linux.sh --uninstall`.
Η υποστήριξη Linux είναι πιο πρόσφατη και έχει δοκιμαστεί λιγότερο.

## Πρώτη χρήση

1. Φτιάξε bot από το [@BotFather](https://t.me/BotFather) και αντίγραψε το token.
2. Γράψε ένα μήνυμα στο bot σου. Στις **Ρυθμίσεις** βάλε το token, πάτα «Εντοπισμός chat» και μετά «Αποθήκευση και δοκιμή».
3. Θα έρθει μήνυμα επιβεβαίωσης. Σύρε ένα αρχείο στο παράθυρο για δοκιμή.

## Επαναφορά από κομμάτια

Κατέβασε όλα τα κομμάτια από το Telegram σε έναν φάκελο, άνοιξε την καρτέλα **Ένωση**, σύρε τον φάκελο και πάτα «Ένωση και αποθήκευση…».
Αν επικολλήσεις το `sha256` από το σχόλιο του τελευταίου κομματιού, γίνεται και έλεγχος ακεραιότητας.
Από terminal: `cat όνομα.zip.0* > όνομα.zip`.

## Πού αποθηκεύονται τα δεδομένα

| | macOS | Windows | Linux |
| --- | --- | --- | --- |
| Ρυθμίσεις, ιστορικό | `~/Library/Application Support/BackupDrop/` | `%APPDATA%\BackupDrop\` | `~/.local/share/BackupDrop/` |
| Logs | `~/Library/Logs/BackupDrop/` | `%LOCALAPPDATA%\BackupDrop\Logs\` | `~/.local/state/BackupDrop/logs/` |

## Ασφάλεια και περιορισμοί

- Τα αρχεία πηγαίνουν στο Telegram. **Η εφαρμογή δεν τα κρυπτογραφεί.** Αν έχει σημασία, κρυπτογράφησέ τα πρώτα (π.χ. με `age` ή `gpg`).
- Όποιος έχει το token μπορεί να γράφει ως το bot, και όποιος είναι στο chat βλέπει ό,τι στέλνεται. Χρησιμοποίησε ιδιωτικό chat.
- Οι αλλαγές εντοπίζονται από μέγεθος και ώρα τροποποίησης, όχι από το περιεχόμενο.
- Για να δουλεύουν τα αυτόματα backup και οι εντολές, η εφαρμογή πρέπει να τρέχει.
- Το περιβάλλον χρήστη είναι προς το παρόν μόνο στα ελληνικά.

Περισσότερα: [docs/architecture.md](docs/architecture.md), [CONTRIBUTING.md](CONTRIBUTING.md), [SECURITY.md](SECURITY.md).

## Άδεια

[MIT](LICENSE)
