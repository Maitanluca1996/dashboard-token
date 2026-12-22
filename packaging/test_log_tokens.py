"""Test dell'hook Stop (log_tokens.py) con piu' sessioni in parallelo.

Si lancia senza dipendenze esterne (niente pytest):

    python packaging/test_log_tokens.py

Ogni turno di Claude Code lancia un processo log_tokens.py separato: con
piu' sessioni aperte, due processi possono lavorare nello stesso istante
sugli stessi file. Un errore qui non da' un messaggio, da' token contati due
volte (o righe perse) in tokens.csv.

Per questo l'hook viene lanciato come processo vero, non importato: la corsa
esiste solo fra processi. La HOME e' una cartella temporanea e i transcript
sono finti: nessun file vero dell'utente viene toccato.

[EN] Tests of the Stop hook (log_tokens.py) with several sessions in
parallel.

Runs with no external dependencies (no pytest):

    python packaging/test_log_tokens.py

Each Claude Code turn launches a separate log_tokens.py process: with
several sessions open, two processes can be working on the same files at the
same instant. A mistake here does not give a message, it gives tokens
counted twice (or lost rows) in tokens.csv.

That is why the hook is launched as a real process, not imported: the race
only exists between processes. HOME is a temporary folder and the
transcripts are fake: no real user file is touched.
"""
import csv
import json
import os
import shutil
import subprocess
import sys
import tempfile

HOOK = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "installer", "hooks", "log_tokens.py",
)

SESSIONI = 12
TURNI = 6
# Le corse sono questione di fortuna: piu' giri, ognuno da una HOME vuota
# (dove va creata anche l'intestazione del CSV), le rendono quasi certe.
# [EN] Races are a matter of luck: several rounds, each from an empty HOME
# [EN] (where the CSV header must be created too), make them almost certain.
GIRI = 4

# Colonne di tokens.csv confrontate, nell'ordine usato da _consumo().
# [EN] tokens.csv columns being compared, in the order used by _consumo().
CAMPI = ["input_tokens", "output_tokens", "cache_write_tokens",
         "cache_read_tokens", "cache_write_1h_tokens"]


# ------------------------------------------------------------- strumenti --
# [EN] ---------------------------------------------------------- helpers --

ESITI = []


def verifica(nome, condizione, dettaglio=""):
    ESITI.append((nome, bool(condizione), dettaglio))
    print("  {} {}{}".format("OK  " if condizione else "FALLITO", nome,
                             "" if condizione else "  -> " + str(dettaglio)))


def _consumo(s, t):
    """Consumo del turno t della sessione s: valori tutti diversi, cosi' uno
    scambio fra sessioni o turni non puo' passare inosservato.

    [EN] Consumption of turn t of session s: all different values, so a
    mix-up between sessions or turns cannot go unnoticed."""
    base = (s + 1) * 1000 + t + 1
    return [base, base * 2, base * 3, base * 5, base]


class Ambiente(object):
    """HOME temporanea con transcript finti, su cui lanciare l'hook.

    [EN] Temporary HOME with fake transcripts, to launch the hook on."""

    def __enter__(self):
        self.home = tempfile.mkdtemp(prefix="dt_test_hook_")
        self.logs = os.path.join(self.home, ".claude", "logs")
        self.csv = os.path.join(self.logs, "tokens.csv")
        self.vecchio_stato = os.path.join(self.logs, "session_cumulative_state.json")
        self.progetto = os.path.join(self.home, ".claude", "projects", "prova")
        os.makedirs(self.progetto)
        return self

    def __exit__(self, *_):
        shutil.rmtree(self.home, ignore_errors=True)

    def sid(self, s):
        return "00000000-0000-4000-8000-{:012d}".format(s)

    def transcript(self, s):
        return os.path.join(self.progetto, self.sid(s) + ".jsonl")

    def aggiungi_turno(self, s, t):
        """Accoda al transcript della sessione le righe di un nuovo turno.

        [EN] Appends the lines of a new turn to the session's transcript."""
        inp, out, cw, cr, cw_1h = _consumo(s, t)
        ts = "2026-01-01T10:{:02d}:00.000Z".format(t)
        righe = [
            {"type": "queue-operation", "operation": "enqueue",
             "timestamp": ts, "content": "sessione {} turno {}".format(s, t)},
            {"type": "assistant", "timestamp": ts, "message": {
                "id": "msg_{}_{}".format(s, t), "model": "claude-opus-5",
                "usage": {
                    "input_tokens": inp, "output_tokens": out,
                    "cache_creation_input_tokens": cw,
                    "cache_read_input_tokens": cr,
                    "cache_creation": {"ephemeral_1h_input_tokens": cw_1h},
                }}},
        ]
        with open(self.transcript(s), "a", encoding="utf-8") as f:
            for r in righe:
                f.write(json.dumps(r) + "\n")

    def scrivi_vecchio_stato(self, testo):
        os.makedirs(self.logs, exist_ok=True)
        with open(self.vecchio_stato, "w", encoding="utf-8") as f:
            f.write(testo)

    def lancia_hook(self, sessioni):
        """Un hook per sessione, tutti insieme; restituisce gli errori.

        Ogni processo si ferma a leggere stdin finche' non lo si chiude: si
        avviano tutti prima e si consegnano i payload dopo, cosi' partono
        quasi nello stesso istante invece che scaglionati dal tempo di avvio
        di Python.

        [EN] One hook per session, all together; returns the errors.

        Each process blocks reading stdin until it is closed: they are all
        started first and the payloads handed over afterwards, so they set
        off almost at the same instant instead of being staggered by
        Python's startup time."""
        env = dict(os.environ)
        # expanduser("~") guarda HOME su macOS/Linux e USERPROFILE su Windows.
        # [EN] expanduser("~") looks at HOME on macOS/Linux and USERPROFILE
        # [EN] on Windows.
        env.update(HOME=self.home, USERPROFILE=self.home, APPDATA=self.home,
                   PYTHONDONTWRITEBYTECODE="1")
        processi = [
            (s, subprocess.Popen([sys.executable, HOOK], env=env,
                                 stdin=subprocess.PIPE,
                                 stdout=subprocess.DEVNULL,
                                 stderr=subprocess.PIPE))
            for s in sessioni
        ]
        for s, p in processi:
            p.stdin.write(json.dumps({
                "session_id": self.sid(s),
                "transcript_path": self.transcript(s),
            }).encode("utf-8"))
            p.stdin.flush()
        for _, p in processi:
            p.stdin.close()
        errori = []
        for s, p in processi:
            testo = p.stderr.read().decode("utf-8", "replace")
            p.stderr.close()
            if p.wait() != 0:
                errori.append((s, testo[-300:]))
        return errori

    def turno(self, sessioni, t):
        for s in sessioni:
            self.aggiungi_turno(s, t)
        return self.lancia_hook(sessioni)

    def righe(self):
        with open(self.csv, newline="", encoding="utf-8") as f:
            return list(csv.DictReader(f))

    def registrati(self, s):
        """I consumi registrati per una sessione, una lista per riga.

        [EN] The consumption recorded for a session, one list per row."""
        return [[int(r[c]) for c in CAMPI] for r in self.righe()
                if r.get("session_id") == self.sid(s)]


# ---------------------------------------------------------------- i test --
# [EN] -------------------------------------------------------- the tests --

def test_sessioni_parallele():
    """N hook insieme per piu' turni: ogni riga di tokens.csv deve valere
    esattamente il consumo del suo turno, ne' uno di piu' ne' uno di meno.

    [EN] N hooks together for several turns: every tokens.csv row must be
    worth exactly its own turn's consumption, not one more, not one less."""
    print("Sessioni parallele ({} sessioni x {} turni):".format(SESSIONI, TURNI))
    for giro in range(1, GIRI + 1):
        with Ambiente() as amb:
            errori = []
            for t in range(TURNI):
                errori += amb.turno(range(SESSIONI), t)
            verifica("giro {}: nessun hook fallisce".format(giro), not errori, errori[:2])

            with open(amb.csv, encoding="utf-8") as f:
                righe = f.read().splitlines()
            intestazioni = [i for i, r in enumerate(righe) if r.startswith("timestamp,")]
            verifica("giro {}: una sola intestazione, in cima".format(giro),
                     intestazioni == [0], intestazioni)

            sbagliate = [
                s for s in range(SESSIONI)
                if amb.registrati(s) != [_consumo(s, t) for t in range(TURNI)]
            ]
            verifica("giro {}: ogni turno contato una volta sola".format(giro),
                     not sbagliate, "sessioni errate: {}".format(sbagliate))

            attesi = [sum(_consumo(s, t)[i] for s in range(SESSIONI) for t in range(TURNI))
                      for i in range(len(CAMPI))]
            # isdigit: un'intestazione doppia deve risultare un controllo
            # fallito (sopra), non far saltare il test.
            # [EN] isdigit: a doubled header must show up as a failed check
            # [EN] (above), not blow up the test.
            totali = [sum(int(r[c]) for r in amb.righe() if (r.get(c) or "").isdigit())
                      for c in CAMPI]
            verifica("giro {}: totale del CSV = totale dei transcript".format(giro),
                     totali == attesi, "{} invece di {}".format(totali, attesi))


def test_migrazione():
    """Chi aggiorna ha le basi di tutte le sessioni nel vecchio file unico:
    il primo turno dopo l'aggiornamento deve ripartire da li', non da zero.

    [EN] Whoever upgrades has the baselines of all the sessions in the old
    single file: the first turn after the upgrade must start from there, not
    from zero."""
    print("Migrazione dal vecchio file unico:")
    with Ambiente() as amb:
        stato = {}
        for s in range(SESSIONI):
            amb.aggiungi_turno(s, 0)
            inp, out, cw, cr, cw_1h = _consumo(s, 0)
            stato[amb.sid(s)] = {"input": inp, "output": out, "cache_write": cw,
                                 "cache_read": cr, "cache_write_1h": cw_1h}
        amb.scrivi_vecchio_stato(json.dumps(stato))
        for t in (1, 2):
            amb.turno(range(SESSIONI), t)
        sbagliate = [s for s in range(SESSIONI)
                     if amb.registrati(s) != [_consumo(s, 1), _consumo(s, 2)]]
        verifica("il pregresso non viene ricontato", not sbagliate,
                 "sessioni errate: {}".format(sbagliate))


def test_vecchio_file_corrotto():
    """Il guasto piu' grave del formato unico: un file scritto a meta'
    azzerava la base di TUTTE le sessioni.

    [EN] The single format's worst failure: a half-written file reset the
    baseline of ALL the sessions."""
    print("Vecchio file unico scritto a meta':")
    with Ambiente() as amb:
        amb.turno([0, 1], 0)
        amb.scrivi_vecchio_stato('{"' + amb.sid(0) + '": {"inp')
        amb.turno([0, 1], 1)
        for s in (0, 1):
            verifica("sessione {}: nessun riconteggio".format(s),
                     amb.registrati(s) == [_consumo(s, 0), _consumo(s, 1)],
                     amb.registrati(s))


def test_csv_vuoto():
    """Un tokens.csv esistente ma vuoto e' cio' che un hook vede se arriva
    fra la creazione del file e la scrittura dell'intestazione: senza
    intestazione, la prima riga di dati verrebbe scambiata per i nomi delle
    colonne.

    [EN] A tokens.csv that exists but is empty is what a hook sees if it
    arrives between the file's creation and the writing of the header:
    without a header, the first data row would be mistaken for the column
    names."""
    print("tokens.csv presente ma vuoto:")
    with Ambiente() as amb:
        os.makedirs(amb.logs)
        open(amb.csv, "w").close()
        amb.turno([0], 0)
        verifica("l'intestazione viene scritta", amb.registrati(0) == [_consumo(0, 0)],
                 amb.righe())


def main():
    print("Test dell'hook Stop (log_tokens)\n")
    test_sessioni_parallele()
    test_migrazione()
    test_vecchio_file_corrotto()
    test_csv_vuoto()

    falliti = [n for n, ok, _ in ESITI if not ok]
    print("")
    if falliti:
        print("{} test FALLITI su {}:".format(len(falliti), len(ESITI)))
        for n in falliti:
            print("  - {}".format(n))
        return 1
    print("Tutti i {} controlli passati.".format(len(ESITI)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
