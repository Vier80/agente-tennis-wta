#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Agente Tennis WTA · risultati del singolare femminile -> Notion       versione 0.3 (17/12/2026, scheda 83)

CHE COSA FA
  1. Scarica da TennisMyLife (stats.tennismylife.org) i CSV con i tabelloni principali e la Billie Jean King Cup.
  2. Legge da Wikipedia (con lettore_wikipedia.py) ciò che TennisMyLife non ha: le qualificazioni di tutti i
     tornei e la United Cup, quando manca.
  3. Tiene solo: Grande Slam, WTA 1000, WTA 500, WTA 250, WTA Finals, United Cup (incontri femminili),
     BJK Cup Finals, BJK Cup Play-offs e BJK Cup Qualifiers.
  4. Controlla i dati (tabelloni coerenti, tornei mancanti rispetto al calendario).
  5. Scrive in Notion UNA RIGA PER INCONTRO, con la vincitrice sempre come Player 1.
     Scrive solo righe nuove: non modifica e non cancella mai niente.

PERCHÉ NON LEGGE wtatennis.com E billiejeankingcup.com
  Le condizioni d'uso dei due siti vietano l'accesso con programmi automatici.

NOVITÀ 0.3: Notion risponde a caso da una di due copie del database, e a ognuna può mancare qualche riga.
L'agente legge 4 volte e unisce le letture; un incontro «nuovo» di un torneo già scritto è segnalato come
sospetto e NON viene scritto, così non nascono doppioni.

NOVITÀ 0.2 (decisioni di Gualtiero del 16/12/2026): inclusi i BJK Cup Qualifiers; il NOC «POC» (Carol Lee),
che non è un codice olimpico, diventa «USA».

COME SI USA (variabili d'ambiente, di norma compilate dal workflow)
  DRY_RUN=true (predefinito)  solo prova: salva rapporto e CSV, NON scrive. Funziona anche senza Notion.
  DRY_RUN=false               lancio vero.
  SOLO_GARA=rome              facoltativo: solo i tornei il cui nome contiene questo testo.
  STAGIONI=2025,2026          facoltativo: predefinito dal 2025 all'anno in corso.

FILE CHE SERVONO ACCANTO A QUESTO
  lettore_wikipedia.py            legge i tabelloni da Wikipedia
  calendario_wta.csv              elenco dei tornei: date, livello, superficie, pagina di Wikipedia (da aggiornare ogni anno)
  integrazioni_tennis_wta.csv     i pochi incontri che mancano in TennisMyLife, aggiunti a mano con la fonte

Fonti: TennisMyLife (uso personale e non commerciale; vietato ridistribuire i CSV) e Wikipedia (CC BY-SA 4.0).
"""
import csv
import io
import os
import re
import sys
import time
import unicodedata
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path
from urllib.parse import quote

import requests

import lettore_wikipedia as wiki

# ------------------------------------------------------------------ impostazioni
CARTELLA = Path(__file__).resolve().parent
AVVIO = time.monotonic()
OGGI = date.today()

SITO = "https://stats.tennismylife.org/data/"
PRIMA_STAGIONE = 2025
PAUSA = 1.0                 # secondi tra un file e l'altro
PAUSA_NOTION = 0.35         # secondi tra una scrittura e l'altra (limite di Notion: circa 3 al secondo)
LETTURE = 4                 # quante volte si legge il database prima di scrivere (vedi NOVITÀ)
PAUSA_LETTURE = 15          # secondi tra una lettura e l'altra
TEMPO_MAX_MINUTI = 330      # oltre questo tempo ci si ferma; il lancio successivo riprende da dove era
LIMITE_NOTION = 10000       # una ricerca dell'API Notion dà al massimo 10.000 righe (regola 11 del README)

DRY_RUN = os.getenv("DRY_RUN", "true").strip().lower() != "false"
NOTION_TOKEN = os.getenv("NOTION_TOKEN", "").strip()
# accetta sia l'ID da solo sia l'indirizzo intero del database
_grezzo = os.getenv("NOTION_DATABASE_ID", "").strip()
_trovato = re.search(r"[0-9a-f]{32}", _grezzo.replace("-", ""))
DATABASE_ID = _trovato.group(0) if _trovato else ""
# se nel campo è scritto per sbaglio "solo_gara = rome", si tiene solo "rome" (errore già capitato)
SOLO_GARA = re.sub(r"^\s*solo_gara\s*[=:]\s*", "", os.getenv("SOLO_GARA", ""), flags=re.I)
SOLO_GARA = SOLO_GARA.strip().strip("'\"").strip().lower()
STAGIONI = [int(a) for a in re.findall(r"20\d\d", os.getenv("STAGIONI", ""))] \
    or list(range(PRIMA_STAGIONE, OGGI.year + 1))

# ------------------------------------------------------------------ tabelle di traduzione
# categoria scritta in calendario_wta.csv -> Livello (il calendario vince su TennisMyLife)
LIVELLI_CALENDARIO = {"GS": "Grande Slam", "1000": "WTA 1000", "500": "WTA 500", "250": "WTA 250",
                      "FIN": "WTA Finals", "UC": "United Cup",
                      "BJKF": "BJK Cup Finals", "BJKP": "BJK Cup Play-offs", "BJKQ": "BJK Cup Qualifiers"}
# livello scritto da TennisMyLife: serve solo per un torneo che non è ancora nel calendario
LIVELLI = {"G": "Grande Slam", "F": "WTA Finals", "1000": "WTA 1000", "500": "WTA 500", "250": "WTA 250"}
CON_QUALIFICAZIONI = ("GS", "1000", "500", "250")
ID_UNITED_CUP = "2084"

# I BJK Cup Qualifiers di aprile: inclusi (decisione D3 della scheda 83). Con False si escludono.
INCLUDI_BJK_QUALIFIERS = True
# testo nel nome del torneo di TennisMyLife -> codice nel calendario
BJK = {"finals": "BJKF", "play-offs": "BJKP", "qualifying": "BJKQ"}

TURNI = {"F": "Finale", "SF": "Semifinale", "QF": "Quarti di finale", "R16": "Tabellone da 16",
         "R32": "Tabellone da 32", "R64": "Tabellone da 64", "R128": "Tabellone da 128", "RR": "Girone",
         "TU": "Turno unico",
         "Q1": "Qualificazione turno 1", "Q2": "Qualificazione turno 2", "Q3": "Qualificazione turno 3"}
# ordine dei turni a eliminazione: serve al controllo del tabellone
ORDINE = ["R128", "R64", "R32", "R16", "QF", "SF", "F"]
ORDINE_Q = ["Q1", "Q2", "Q3"]
FASI_UNITED_CUP = {"Quarterfinals": "QF", "Semifinals": "SF", "Final": "F"}     # il resto è «Group A», «Group B»…

SUPERFICI = {"Hard": "Cemento", "Clay": "Terra battuta", "Grass": "Erba", "Carpet": "Sintetico"}
ESITI = {"RET": "Ritiro", "W/O": "Walkover", "DEF": "Squalifica", "ABN": "Interrotto", "ABD": "Interrotto"}

# la stessa nazione a volte arriva con un codice diverso da quello olimpico
NOC_CORRETTI = {"PRT": "POR", "PRY": "PAR", "SVN": "SLO", "PRI": "PUR", "BRB": "BAR", "SIN": "SGP",
                "POC": "USA"}           # Carol Young Suh LEE (decisione D7 della scheda 83)
# la stessa giocatrice con due codici in TennisMyLife (stesso nome, nazione ed età): da sostituire -> da tenere
ID_CORRETTI = {"269267": "259733",      # Kaitlin QUEVEDO
               "267020": "266640",      # Teodora KOSTOVIC
               "269265": "223168",      # Mary STOIANA
               "323018": "221369",      # Lisa ZAAR
               "332575": "260581",      # Alevtina IBRAGIMOVA
               "267382": "266644",      # Nauhany Vitoria LEME DA SILVA
               "335958": "266647",      # Xinran SUN
               "266722": "266652"}      # Maaya RAJESHWARAN REVATHI
# nomi di Wikipedia che non si abbinano da soli: nome di Wikipedia -> nome da usare
NOMI_WIKIPEDIA = {"Anastasiia Sobolieva": "Anastasiya Soboleva", "Raluca Șerban": "Raluka Serban",
                  "Mimi Xu": "Mingge Xu", "Lia Karatantcheva": "Lia Karatancheva",
                  "Nadiya Kolb": "Nadiia Kolb", "Elena Malygina": "Elena Malõgina",
                  "Diya Ramesh Ramesh": "Diya Ramesh"}
# Wikipedia non mostra la bandiera di russe e bielorusse: nazione delle giocatrici che TennisMyLife non ha
# (letta nella loro pagina di Wikipedia; Elina NEPLIY non ha una pagina, quindi resta vuota e segnalata)
NOC_NEUTRALI = {n: "RUS" for n in (
    "Ekaterina Makarova", "Mariia Tkacheva", "Ekaterina Yashina", "Marina Melnikova", "Ekaterina Ovcharenko",
    "Amina Anshba", "Sofya Lansere", "Julia Avdeeva", "Maria Kozyreva", "Ekaterina Kazionova", "Alexandra Panova",
    "Valeria Savinykh", "Ksenia Zaytseva", "Anastasia Zolotareva")}
NOC_NEUTRALI["Kristina Dmitruk"] = "BLR"

COLONNE_FONTE = {"tourney_id", "tourney_name", "surface", "tourney_level", "indoor", "tourney_date", "match_num",
                 "winner_id", "winner_name", "winner_ioc", "winner_rank", "loser_id", "loser_name", "loser_ioc",
                 "loser_rank", "score", "best_of", "round"}

# ------------------------------------------------------------------ colonne di Notion (nome ESATTO, tipo)
COLONNE = {
    "Incontro": "title", "Player 1": "rich_text", "NOC 1": "rich_text", "ID TML 1": "rich_text",
    "Rank 1": "number", "Player 2": "rich_text", "NOC 2": "rich_text", "ID TML 2": "rich_text",
    "Rank 2": "number", "Gender": "select", "Disciplina": "select", "Score": "rich_text", "Set": "rich_text",
    "Esito": "select", "Al meglio di": "number", "Fase": "select", "Turno": "select", "Torneo": "select",
    "Livello": "select", "Superficie": "select", "Condizioni": "select", "Data": "date", "Fonte": "url",
    "ID univoco": "rich_text",
}

RAPPORTO = []
AVVISI = []


def log(testo=""):
    """Scrive nel log di GitHub e, insieme, nel rapporto finale."""
    print(testo, flush=True)
    RAPPORTO.append(str(testo))


def avviso(testo):
    AVVISI.append(testo)


def minuti():
    return (time.monotonic() - AVVIO) / 60


def normale(nome):
    """Nome senza accenti, maiuscole e segni: «Nuñez-Vera» -> «nunez vera». Serve solo per i confronti."""
    s = nome.translate(str.maketrans("łŁđĐøØıß", "lLdDoOis"))
    s = unicodedata.normalize("NFD", s)
    s = "".join(c for c in s if unicodedata.category(c) != "Mn").lower()
    return " ".join(re.sub(r"[^a-z0-9 ]", " ", s.replace("'", "").replace("’", "")).split())


def lettere(nome):
    """Le lettere del nome in ordine alfabetico: «Ma Yexin», «Yexin Ma» e «Ye Xin Ma» danno lo stesso risultato."""
    return "".join(sorted(normale(nome).replace(" ", "")))


def intero(testo):
    try:
        return int(float(testo))
    except (TypeError, ValueError):
        return None


# ------------------------------------------------------------------ 1. lettura della fonte
def scarica(nome_file):
    """Scarica un CSV e lo restituisce come lista di righe. None = il file non esiste (404)."""
    url = SITO + nome_file
    errore = ""
    for tentativo in range(4):
        try:
            r = requests.get(url, timeout=60, headers={
                "User-Agent": "agente-tennis-LA28/0.3 (progetto personale non commerciale; github.com/vier80)"})
            if r.status_code == 404:
                return None
            if r.ok:
                return leggi_csv(r.content.decode("utf-8-sig"), nome_file)
            errore = f"risposta {r.status_code}"
        except (requests.RequestException, ValueError) as e:
            errore = str(e)
        time.sleep(5 * (tentativo + 1))
    raise RuntimeError(f"Non riesco a leggere {url}: {errore}")


def leggi_csv(testo, nome_file):
    """Trasforma il testo in righe e controlla che il file sia intero e con le colonne attese."""
    lettore = csv.DictReader(io.StringIO(testo.replace("\r\n", "\n")))
    mancanti = COLONNE_FONTE - set(lettore.fieldnames or [])
    if mancanti:
        raise ValueError(f"{nome_file}: mancano le colonne {', '.join(sorted(mancanti))} "
                         "(la fonte è cambiata o la risposta non è un CSV)")
    righe = list(lettore)
    # una riga con meno celle dell'intestazione = scaricamento interrotto a metà
    if righe and any(v is None for v in righe[-1].values()):
        raise ValueError(f"{nome_file}: l'ultima riga è tagliata, scaricamento incompleto")
    return righe


def leggi_calendario():
    """calendario_wta.csv -> {(stagione, id): riga}. Dà date, livello, superficie e pagina di Wikipedia."""
    with open(CARTELLA / "calendario_wta.csv", encoding="utf-8") as f:
        return {(int(r["stagione"]), r["id_tml"]): r for r in csv.DictReader(f, delimiter=";")}


def riga_calendario(calendario, stagione, idc):
    """La riga del torneo. Se manca (anno nuovo), prova con quella dell'anno prima, senza le date."""
    if (stagione, idc) not in calendario and (stagione - 1, idc) in calendario:
        vecchia = calendario[(stagione - 1, idc)]
        calendario[(stagione, idc)] = dict(vecchia, stagione=str(stagione), inizio="", fine="", pagina_wikipedia=
                                           vecchia["pagina_wikipedia"].replace(str(stagione - 1), str(stagione)))
        avviso(f"DA AGGIUNGERE a calendario_wta.csv: {vecchia['torneo']} {stagione} "
               "(per ora livello, superficie e pagina sono quelli dell'anno prima)")
    return calendario.get((stagione, idc))


# ------------------------------------------------------------------ 2. dalla riga della fonte all'incontro
def leggi_punteggio(grezzo):
    """«6-4 3-6 7-6(5)» -> («2-1», «6-4 3-6 7-6(5)», «Normale»). Nella fonte il vincitore è già per primo.

    Nei ritiri si contano solo i set finiti: «6-2 3-1 RET» -> «1-0»."""
    grezzo = " ".join(grezzo.split())
    esito = "Normale"
    for sigla, nome in ESITI.items():
        if grezzo.upper().endswith(sigla):
            esito, grezzo = nome, grezzo[:-len(sigla)].strip()
            break
    if esito == "Walkover":
        return "W/O", "", esito
    pezzi = grezzo.split()
    vinti = persi = 0
    for pezzo in pezzi:
        m = re.fullmatch(r"\[?(\d+)-(\d+)\]?(?:\(\d+\))?", pezzo)
        if not m:
            return "", grezzo, esito            # formato sconosciuto: lo segnala chi chiama
        a, b = int(m.group(1)), int(m.group(2))
        # un set è finito con 6 giochi e 2 di scarto, oppure con 7; tra parentesi quadre c'è il super tie-break
        finito = pezzo.startswith("[") or (max(a, b) >= 6 and abs(a - b) >= 2) or max(a, b) == 7
        if finito:
            vinti, persi = vinti + (a > b), persi + (b > a)
    if esito == "Normale" and vinti < 2:
        # la fonte a volte dimentica «RET»: «6-2 5-2» con una sola partita finita è un ritiro
        return leggi_punteggio(grezzo + " RET")
    return f"{vinti}-{persi}", grezzo, esito


def punteggio_impossibile(per_set, esito):
    """«6-4 6-3 4-6»: il terzo set non si può giocare se i primi due li ha vinti la stessa giocatrice."""
    esiti = [int(a) > int(b) for a, b in re.findall(r"(\d+)-(\d+)", re.sub(r"\(\d+\)", "", per_set))]
    return esito == "Normale" and len(esiti) == 3 and (esiti[0] == esiti[1] or not esiti[2])


def classifica(r, stagione, calendario):
    """Decide se la riga di TennisMyLife ci interessa.

    Restituisce (codice torneo, id calendario, nome, livello, sigla del turno) oppure il motivo dell'esclusione."""
    if r["tourney_level"] == "D":
        nome = r["tourney_name"].lower()
        idc = next((c for testo, c in BJK.items() if testo in nome), None)
        if not idc:
            return f"DA CONTROLLARE · fase di BJK Cup sconosciuta: {r['tourney_name']}"
        if idc == "BJKQ" and not INCLUDI_BJK_QUALIFIERS:
            return "BJK Cup Qualifiers (non richiesti)"
        # la fonte scrive sempre RR: nelle Finals il turno si ricostruisce dopo (turni_bjk_finals)
        sigla = "RR" if idc == "BJKF" or "group" in nome else "TU"
        return f"{stagione}-{idc}", idc, LIVELLI_CALENDARIO[idc], LIVELLI_CALENDARIO[idc], sigla
    idc = r["tourney_id"].split("-", 1)[-1].lstrip("0")
    cal = riga_calendario(calendario, stagione, idc)
    livello = LIVELLI_CALENDARIO[cal["categoria"]] if cal else LIVELLI.get(r["tourney_level"])
    if not livello:
        return f"DA CONTROLLARE · livello sconosciuto «{r['tourney_level']}»: {r['tourney_name']}"
    if r["round"] not in TURNI:
        return f"DA CONTROLLARE · turno sconosciuto «{r['round']}»: {r['tourney_name']}"
    return f"{stagione}-{idc}", idc, cal["torneo"] if cal else r["tourney_name"].strip(), livello, r["round"]


def crea_incontro(stagione, codice, idc, nome, livello, sigla, p1, p2, grezzo, giorno, fonte, cal,
                  superficie="", condizioni=""):
    """Mette insieme tutte le colonne di un incontro. p1 = vincitrice, p2 = sconfitta."""
    score, per_set, esito = leggi_punteggio(grezzo)
    if not score:
        avviso(f"Punteggio non riconosciuto: {nome} {stagione}, {p1['nome']} - {p2['nome']}: «{grezzo}»")
    elif esito == "Ritiro" and not grezzo.upper().endswith("RET"):
        avviso(f"Incontro non finito, segnato come Ritiro: {nome} {stagione}, {p1['nome']} - {p2['nome']}: «{grezzo}»")
    elif punteggio_impossibile(per_set, esito):
        avviso(f"Ordine dei set impossibile nella fonte: {nome} {stagione}, {p1['nome']} - {p2['nome']}: «{grezzo}»")
    # L'ID univoco usa i due codici in ordine alfabetico: se la fonte corregge la vincitrice non nasce un doppione.
    # Senza codice si usa il nome. NON VA MAI CAMBIATO.
    coppia = sorted(g["id"] or normale(g["nome"]).upper() for g in (p1, p2))
    return {
        "ID univoco": "|".join(["WTA", codice, sigla] + coppia),
        "codice": codice, "idc": idc, "stagione": stagione, "sigla": sigla, "giorno": giorno,
        "Incontro": f"{p1['nome']} vs {p2['nome']}",
        "Player 1": p1["nome"], "NOC 1": p1["noc"], "ID TML 1": p1["id"], "Rank 1": p1.get("rank"),
        "Player 2": p2["nome"], "NOC 2": p2["noc"], "ID TML 2": p2["id"], "Rank 2": p2.get("rank"),
        "Gender": "Women", "Disciplina": "Singolare", "Score": score, "Set": per_set, "Esito": esito,
        "Al meglio di": 3, "Fase": "Qualificazione" if sigla in ORDINE_Q else "Tabellone principale",
        "Turno": TURNI[sigla], "Torneo": f"{nome} {stagione}", "Livello": livello,
        "Superficie": superficie or (cal or {}).get("superficie", ""),
        "Condizioni": condizioni or (cal or {}).get("condizioni", ""),
        "Data": (cal or {}).get("fine", ""), "Fonte": fonte,
    }


def prepara(righe, stagione, file_fonte, calendario, esclusi):
    """Trasforma le righe di un CSV di TennisMyLife in incontri pronti per Notion."""
    uscita = []
    for r in righe:
        r = {k: (v or "").strip() for k, v in r.items() if k}
        c = classifica(r, stagione, calendario)
        if isinstance(c, str):
            esclusi[c] += 1
            continue
        codice, idc, nome, livello, sigla = c
        p1, p2 = ({"id": ID_CORRETTI.get(r[l + "_id"], r[l + "_id"]), "nome": r[l + "_name"],
                   "noc": NOC_CORRETTI.get(r[l + "_ioc"], r[l + "_ioc"]), "rank": intero(r[l + "_rank"])}
                  for l in ("winner", "loser"))
        if not p1["nome"] or not p2["nome"]:
            esclusi["DA CONTROLLARE · giocatrice senza nome: " + nome] += 1
            continue
        uscita.append(crea_incontro(
            stagione, codice, idc, nome, livello, sigla, p1, p2, r["score"], r["tourney_date"], SITO + file_fonte,
            calendario.get((stagione, idc)), superficie=SUPERFICI.get(r["surface"], r["surface"]),
            condizioni={"I": "Indoor", "O": "Outdoor"}.get(r["indoor"], "")))
    return uscita


def turni_bjk_finals(incontri):
    """BJK Cup Finals: la fonte scrive sempre RR. Il turno si ricava contando le sfide giocate da ogni nazione:
    alla prima sfida è un quarto di finale, alla seconda una semifinale, alla terza la finale."""
    per_anno = defaultdict(list)
    for i in incontri:
        if i["idc"] == "BJKF":
            per_anno[i["stagione"]].append(i)
    for anno, gruppo in per_anno.items():
        sfide = {frozenset((i["NOC 1"], i["NOC 2"])) for i in gruppo}
        giocate = Counter(n for s in sfide for n in s)
        sigle = {s: {1: "QF", 2: "SF", 3: "F"}.get(min(giocate[n] for n in s), "RR") for s in sfide}
        conta = Counter(sigle.values())
        if conta != Counter({"QF": 4, "SF": 2, "F": 1}):
            avviso(f"BJK Cup Finals {anno}: sfide non complete o nazioni da controllare {dict(conta)}")
        for i in gruppo:
            sigla = sigle[frozenset((i["NOC 1"], i["NOC 2"]))]
            i["ID univoco"] = i["ID univoco"].replace("|RR|", f"|{sigla}|", 1)
            i["sigla"], i["Turno"] = sigla, TURNI[sigla]


# ------------------------------------------------------------------ 2b. le giocatrici di Wikipedia
class Anagrafe:
    """Riconosce in TennisMyLife una giocatrice trovata su Wikipedia, per darle lo stesso nome e lo stesso codice.

    Tre tentativi, dal più sicuro: stesso nome · stesse lettere in ordine diverso (cognome prima del nome) ·
    nome più corto contenuto in quello lungo («Anca Todoni» in «Anca Alexia Todoni»), solo se la nazione coincide."""

    def __init__(self, righe):
        self.nomi, self.lettere, self.noc = {}, defaultdict(set), defaultdict(Counter)
        per_nome = defaultdict(set)
        for anno, r in righe:
            for l in ("winner", "loser"):
                idg, nome = ID_CORRETTI.get(r[l + "_id"], r[l + "_id"]), r[l + "_name"].strip()
                self.nomi.setdefault(idg, nome)
                self.lettere[lettere(nome)].add(idg)
                per_nome[lettere(nome)].add(idg)
                if r[l + "_ioc"]:
                    self.noc[idg][(anno, NOC_CORRETTI.get(r[l + "_ioc"], r[l + "_ioc"]))] += 1
        for ids in per_nome.values():
            if len(ids) > 1:
                avviso("Due codici TML per lo stesso nome, da aggiungere a ID_CORRETTI: "
                       + ", ".join(f"{self.nomi[i]} {i}" for i in sorted(ids)))
        self.per_contenuto, self.sconosciute = set(), Counter()

    def nazioni(self, idg):
        return {n for _, n in self.noc[idg]}

    def trova(self, nome, noc, stagione):
        noc = NOC_CORRETTI.get(noc, noc)
        usato = NOMI_WIKIPEDIA.get(nome, nome)
        candidate = self.lettere.get(lettere(usato), set())
        if not candidate:
            pezzi = set(normale(usato).split())
            if len(pezzi) >= 2:
                for idg, altro in self.nomi.items():
                    suoi = set(normale(altro).split())
                    if len(suoi) >= 2 and (pezzi < suoi or suoi < pezzi) and noc in self.nazioni(idg):
                        candidate = candidate | {idg}
                if len(candidate) == 1:
                    self.per_contenuto.add(f"{usato} = {self.nomi[next(iter(candidate))]}")
        if len(candidate) == 1:
            idg = next(iter(candidate))
            if not noc:             # bandiera neutra: si prende la nazione che TennisMyLife usa in quella stagione
                anni = Counter({n: c for (a, n), c in self.noc[idg].items() if a == stagione}) \
                    or Counter(n for _, n in self.noc[idg].elements())
                noc = anni.most_common(1)[0][0] if anni else ""
            return {"id": idg, "nome": self.nomi[idg], "noc": noc}
        self.sconosciute[usato] += 1
        return {"id": "", "nome": usato, "noc": noc or NOC_NEUTRALI.get(usato, "")}


def indirizzo(pagina):
    return "https://en.wikipedia.org/wiki/" + quote(pagina.replace(" ", "_"), safe="/_(),'")


def qualificazioni(conclusi, calendario, anagrafe):
    """Legge da Wikipedia le qualificazioni dei tornei conclusi. 'conclusi' = insieme di (stagione, id)."""
    pagine = {}
    for chiave in sorted(conclusi):
        cal = calendario.get(chiave)
        if cal and cal["categoria"] in CON_QUALIFICAZIONI and cal["pagina_wikipedia"]:
            # negli Slam le qualificazioni hanno una pagina propria, negli altri tornei sono una sezione
            pagine[chiave] = cal["pagina_wikipedia"] + (" qualifying" if cal["categoria"] == "GS" else "")
    testi = wiki.scarica_pagine(pagine.values())
    uscita = []
    for (stagione, idc), pagina in pagine.items():
        cal, testo = calendario[(stagione, idc)], testi[pagina]
        nome = cal["torneo"]
        if not testo:
            avviso(f"Pagina di Wikipedia non trovata: {pagina}")
            continue
        trovati, problemi = wiki.leggi_tabelloni(testo if cal["categoria"] == "GS"
                                                 else wiki.sezione_qualificazioni(testo))
        for p in problemi:
            avviso(f"Wikipedia, qualificazioni di {nome} {stagione}: {p}")
        # Ogni qualificata esce da un tabellone con lo stesso numero di turni. Un tabellone diverso non è una
        # qualificazione (caso vero: lo spareggio per una wild card nella pagina dello US Open 2026).
        turni = defaultdict(int)
        for t in trovati:
            turni[t["tabellone"]] = max(turni[t["tabellone"]], t["turno"])
        giusto = Counter(turni.values()).most_common(1)[0][0] if turni else 0
        for t in trovati:
            if turni[t["tabellone"]] != giusto:
                avviso(f"Wikipedia, {nome} {stagione}: scartato un incontro fuori dalle qualificazioni: "
                       f"{t['vince']['nome']} - {t['perde']['nome']}")
                continue
            p1, p2 = (anagrafe.trova(t[l]["nome"], t[l]["noc"], stagione) for l in ("vince", "perde"))
            uscita.append(crea_incontro(stagione, f"{stagione}-{idc}", idc, nome, LIVELLI_CALENDARIO[cal["categoria"]],
                                        f"Q{t['turno']}", p1, p2, t["score"], "", indirizzo(pagina), cal))
    return uscita


def united_cup(stagione, calendario, anagrafe):
    """I singolari femminili della United Cup da Wikipedia, per le stagioni in cui TennisMyLife non li ha."""
    cal = riga_calendario(calendario, stagione, ID_UNITED_CUP)
    testo = wiki.scarica_pagine([cal["pagina_wikipedia"]])[cal["pagina_wikipedia"]] if cal else None
    if not testo:
        avviso(f"United Cup {stagione}: pagina di Wikipedia non trovata")
        return []
    trovati, _ = wiki.leggi_squadre(testo)
    uscita, sfide = [], Counter()
    for t in trovati:
        # la pagina contiene anche gli uomini: un incontro è femminile se almeno una giocatrice è in TennisMyLife
        note = [bool(anagrafe.lettere.get(lettere(NOMI_WIKIPEDIA.get(t[l]["nome"], t[l]["nome"]))))
                for l in ("vince", "perde")]
        sfide[(t["fase"], t["sfida"])] += any(note)
        if any(note):
            p1, p2 = (anagrafe.trova(t[l]["nome"], t[l]["noc"], stagione) for l in ("vince", "perde"))
            uscita.append(crea_incontro(stagione, f"{stagione}-{ID_UNITED_CUP}", ID_UNITED_CUP, "United Cup", "United Cup",
                                        FASI_UNITED_CUP.get(t["fase"], "RR"), p1, p2, t["score"], "",
                                        indirizzo(cal["pagina_wikipedia"]), cal))
    for (fase, sfida), n in sfide.items():
        if n != 1:
            avviso(f"United Cup {stagione}, {fase}, {sfida}: trovati {n} singolari femminili invece di 1")
    return uscita


def integrazioni(calendario, anagrafe, presenti):
    """Gli incontri di integrazioni_tennis_wta.csv, solo se TennisMyLife nel frattempo non li ha aggiunti."""
    uscita = []
    with open(CARTELLA / "integrazioni_tennis_wta.csv", encoding="utf-8") as f:
        for r in csv.DictReader(f, delimiter=";"):
            anno = int(r["stagione"])
            cal = calendario.get((anno, r["id_tml"]))
            if anno not in STAGIONI or not cal:
                continue
            p1, p2 = (anagrafe.trova(r[l], "", anno) for l in ("vincitrice", "sconfitta"))
            i = crea_incontro(anno, f"{anno}-{r['id_tml']}", r["id_tml"], cal["torneo"],
                              LIVELLI_CALENDARIO[cal["categoria"]], r["turno"], p1, p2, r["punteggio"], "", r["fonte"], cal)
            if impronte(i) & presenti:
                avviso(f"Integrazione non più necessaria (ora c'è in TennisMyLife): {i['Torneo']}, {i['Incontro']}")
            else:
                uscita.append(i)
    return uscita


def impronte(i):
    """Seconda chiave anti-doppioni, basata sui nomi: protegge se la fonte cambia il codice o il nome di una giocatrice.

    Nei tornei a eliminazione ogni giocatrice gioca UNA volta per turno: basta che una delle due sia già presente
    in quel turno. Nei gironi e nelle gare a squadre servono tutte e due."""
    pezzi = i["ID univoco"].split("|")
    base = "|".join(pezzi[1:3])
    nomi = sorted(lettere(i["Player " + n]) for n in "12")
    a_squadre = "BJK" in pezzi[1] or pezzi[1].endswith("-" + ID_UNITED_CUP)
    if a_squadre or pezzi[2] in ("RR", "TU"):
        return {"|".join([base] + nomi)}
    return {f"{base}|{n}" for n in nomi}


def completa_noc(incontri):
    """Se a un giocatore manca la nazione in qualche riga, la prende dalle sue altre righe (solo se è una sola)."""
    noti = defaultdict(set)
    for i in incontri:
        for n in "12":
            if i["ID TML " + n] and i["NOC " + n]:
                noti[i["ID TML " + n]].add(i["NOC " + n])
    senza = set()
    for i in incontri:
        for n in "12":
            if not i["NOC " + n]:
                trovati = noti.get(i["ID TML " + n], set())
                if len(trovati) == 1:
                    i["NOC " + n] = next(iter(trovati))
                else:
                    senza.add(i["Player " + n])
            if not i["ID TML " + n]:
                pass                    # normale: chi gioca solo le qualificazioni non è in TennisMyLife
    for nome in sorted(senza):
        avviso(f"NOC mancante nella fonte (colonna vuota): {nome}")


def uniforma_tornei(incontri, calendario):
    """Un torneo ha un solo livello, una sola superficie e una sola condizione (indoor/outdoor).

    I tre valori vengono da calendario_wta.csv; se il torneo non c'è, dal tabellone principale.
    La BJK Cup resta com'è: ogni sfida si gioca in un posto diverso."""
    tornei = defaultdict(list)
    for i in incontri:
        if not i["Livello"].startswith("BJK"):
            tornei[i["codice"]].append(i)
    for gruppo in tornei.values():
        principali = [i for i in gruppo if i["Fase"] == "Tabellone principale"] or gruppo
        cal = calendario.get((gruppo[0]["stagione"], gruppo[0]["idc"]))
        for colonna in ("Livello", "Superficie", "Condizioni"):
            valori = Counter(i[colonna] for i in principali if i[colonna])
            giusto = valori.most_common(1)[0][0] if valori else ""
            if cal:
                giusto = LIVELLI_CALENDARIO[cal["categoria"]] if colonna == "Livello" else cal[colonna.lower()] or giusto
            corretti = Counter()
            for i in gruppo:
                if i[colonna] != giusto:
                    if i[colonna]:                  # una cella vuota riempita non è un errore della fonte
                        corretti[(i["Fase"], i[colonna])] += 1
                    i[colonna] = giusto
            for (fase, vecchio), n in corretti.items():
                avviso(f"Corretto {colonna}: {gruppo[0]['Torneo']}, {fase}: «{vecchio}» -> «{giusto}» ({n} incontri)")


# ------------------------------------------------------------------ 3. controlli
def solo_conclusi(incontri):
    """Tiene un torneo solo se nella fonte c'è la sua finale. La BJK Cup senza finale si tiene se è passata la data."""
    con_finale = {i["codice"] for i in incontri if i["sigla"] == "F"}
    ultimo = defaultdict(str)
    for i in incontri:
        ultimo[i["codice"]] = max(ultimo[i["codice"]], i["giorno"])
    tenuti, in_corso = [], Counter()
    for i in incontri:
        if not i["Data"]:
            # torneo non ancora in calendario_wta.csv: si usa l'ultimo giorno che compare nella fonte
            g = ultimo[i["codice"]]
            i["Data"] = f"{g[:4]}-{g[4:6]}-{g[6:8]}" if len(g) >= 8 else ""
        senza_finale = i["idc"] in ("BJKP", "BJKQ")
        if i["codice"] in con_finale or (senza_finale and i["Data"] < OGGI.isoformat()):
            tenuti.append(i)
        else:
            in_corso[i["Torneo"]] += 1
    for nome, n in in_corso.items():
        avviso(f"Torneo senza finale nella fonte, rimandato al prossimo lancio: {nome} ({n} incontri)")
    return tenuti


def controlla_tabelloni(incontri):
    """Chi vince un turno deve comparire nel turno dopo, e chi perde non deve comparire più.

    Non vale per United Cup e BJK Cup, che sono gare a squadre."""
    def chi(i, n):
        return i["ID TML " + n] or lettere(i["Player " + n])

    gruppi = defaultdict(lambda: defaultdict(list))
    for i in incontri:
        if i["sigla"] != "RR" and i["Livello"] != "United Cup" and not i["Livello"].startswith("BJK"):
            gruppi[(i["Torneo"], i["Fase"])][i["sigla"]].append(i)
    problemi = 0
    # quanti incontri deve avere un turno: F 1, SF 2, QF 4, R16 8 (nei turni prima possono esserci i bye)
    for (torneo, fase), turni in sorted(gruppi.items()):
        if fase == "Tabellone principale":
            for sigla, attesi in (("F", 1), ("SF", 2), ("QF", 4), ("R16", 8)):
                if len(turni[sigla]) != attesi and torneo.rsplit(" ", 1)[0] != "WTA Finals":
                    problemi += 1
                    avviso(f"Numero di incontri da controllare: {torneo}, {TURNI[sigla]}: {len(turni[sigla])} invece di {attesi}")
    for (torneo, fase), turni in sorted(gruppi.items()):
        ordine = [t for t in (ORDINE if fase == "Tabellone principale" else ORDINE_Q) if turni.get(t)]
        for prima, dopo in zip(ordine, ordine[1:]):
            # si confrontano i codici, perché lo stesso nome può essere scritto in due modi (Xinyu/Xin Yu Wang)
            presenti = {chi(i, n) for i in turni[dopo] for n in "12"}
            for i in turni[prima]:
                if chi(i, "1") not in presenti:
                    problemi += 1
                    avviso(f"Tabellone da controllare: {torneo}, {i['Turno']}: {i['Player 1']} passa il turno ma non è in quello dopo")
                if chi(i, "2") in presenti:
                    problemi += 1
                    avviso(f"Tabellone da controllare: {torneo}, {i['Turno']}: {i['Player 2']} perde ma è nel turno dopo")
    return problemi


def controlla_calendario(incontri, calendario):
    """Tornei finiti secondo il calendario ma assenti nella fonte, e tornei senza calendario."""
    principali = {(i["stagione"], i["idc"]) for i in incontri if i["Fase"] == "Tabellone principale"}
    qualif = {(i["stagione"], i["idc"]) for i in incontri if i["Fase"] == "Qualificazione"}
    for chiave, r in calendario.items():
        if chiave[0] not in STAGIONI or not r["fine"] or r["fine"] >= OGGI.isoformat():
            continue
        if r["categoria"] == "BJKQ" and not INCLUDI_BJK_QUALIFIERS:
            continue
        if chiave not in principali:
            avviso(f"MANCA NELLA FONTE: {r['torneo']} {chiave[0]} (finito il {r['fine']})")
        elif r["categoria"] in CON_QUALIFICAZIONI and chiave not in qualif:
            avviso(f"MANCANO LE QUALIFICAZIONI: {r['torneo']} {chiave[0]}")
    for s, i in sorted(principali - set(calendario)):
        avviso(f"Torneo non presente in calendario_wta.csv (data presa dalla fonte): {i} {s}")


# ------------------------------------------------------------------ 4. Notion
class RispostaIncerta(Exception):
    """Notion non ha confermato una scrittura: potrebbe essere riuscita lo stesso."""


def notion(metodo, percorso, corpo=None, scrittura=False):
    """Chiamata all'API di Notion; riprova se è occupata (429) o in errore.

    Se 'scrittura' è vero, dopo un errore del server NON riprova alla cieca: potrebbe creare un doppione."""
    testo = ""
    for tentativo in range(6):
        try:
            r = requests.request(metodo, "https://api.notion.com/v1" + percorso, json=corpo, timeout=60, headers={
                "Authorization": f"Bearer {NOTION_TOKEN}", "Notion-Version": "2022-06-28"})
        except requests.RequestException as e:
            if scrittura:
                raise RispostaIncerta(str(e))
            testo = str(e)
            time.sleep(2 + tentativo * 2)
            continue
        if r.status_code == 429:
            time.sleep(float(r.headers.get("Retry-After", 2)) + tentativo)
            continue
        if r.status_code >= 500:
            if scrittura:
                raise RispostaIncerta(f"errore {r.status_code}")
            testo = f"errore {r.status_code}"
            time.sleep(2 + tentativo * 2)
            continue
        if r.status_code == 404:
            raise RuntimeError("Notion non trova il database: aprilo, ••• → Connessioni, aggiungi «Agente Squash».")
        if not r.ok:
            raise RuntimeError(f"Notion ha risposto {r.status_code}: {r.text[:400]}")
        return r.json()
    raise RuntimeError(f"Notion non risponde: {testo or 'troppe richieste'}")


def controlla_colonne():
    """Si ferma se una colonna manca o ha un tipo diverso. Restituisce le opzioni di Livello già presenti."""
    prop = notion("GET", f"/databases/{DATABASE_ID}")["properties"]
    errori = [f"{c} (atteso {t}, trovato {prop[c]['type'] if c in prop else 'niente'})"
              for c, t in COLONNE.items() if c not in prop or prop[c]["type"] != t]
    if errori:
        raise RuntimeError("Colonne del database da sistemare: " + "; ".join(errori))
    return [o["name"] for o in prop["Livello"]["select"]["options"]]


def cerca(filtro):
    """Tutte le righe vive che rispettano il filtro, in ordine fisso (lezione della scheda 61 §12)."""
    righe, cursore = {}, None
    while True:
        corpo = {"page_size": 100, "filter": filtro,
                 "sorts": [{"property": "ID univoco", "direction": "ascending"}]}
        if cursore:
            corpo["start_cursor"] = cursore
        r = notion("POST", f"/databases/{DATABASE_ID}/query", corpo)
        for p in r["results"]:
            if not (p.get("archived") or p.get("in_trash")):    # le righe nel cestino non contano
                righe[p["id"]] = p
        if len(righe) >= LIMITE_NOTION:
            raise RuntimeError("Una ricerca in Notion è arrivata a 10.000 righe: va divisa in blocchi più piccoli.")
        if not r.get("has_more"):
            return list(righe.values())
        cursore = r["next_cursor"]


def testo_di(pagina, colonna):
    p = pagina["properties"][colonna]
    return "".join(t["plain_text"] for t in p[p["type"]])


def chiavi_in_notion(livelli):
    """ID univoci e impronte già presenti, letti un Livello alla volta per restare sotto le 10.000 righe."""
    filtri = [{"property": "Livello", "select": {"equals": l}} for l in livelli]
    filtri.append({"property": "Livello", "select": {"is_empty": True}})
    ids, gia_viste = set(), set()
    for giro, f in [(g, f) for g in range(LETTURE) for f in filtri]:
        if giro and f is filtri[0]:
            time.sleep(PAUSA_LETTURE)
        for p in cerca(f):
            riga = {c: testo_di(p, c) for c in ("ID univoco", "Player 1", "Player 2")}
            ids.add(riga["ID univoco"])
            if riga["ID univoco"].count("|") >= 4:
                gia_viste |= impronte(riga)
    return ids, gia_viste


def esiste(uid):
    """Domanda diretta a Notion su un solo incontro."""
    return bool(cerca({"property": "ID univoco", "rich_text": {"equals": uid}}))


def gruppo(uid):
    """Il «blocco» di incontri che l'agente scrive tutto insieme: il tabellone di un torneo concluso (o tutta la
    gara a squadre) oppure le sue qualificazioni, che nella fonte possono arrivare in un altro momento."""
    torneo, turno = uid.split("|")[1:3]
    return torneo, "qualificazioni" if re.fullmatch(r"Q\d", turno) else "tabellone"


def scrivi(i):
    """Crea la riga di un incontro."""
    prop = {}
    for colonna, tipo in COLONNE.items():
        v = i[colonna]
        if v in ("", None):
            continue                                    # valore mancante = cella vuota
        if tipo in ("title", "rich_text"):
            prop[colonna] = {tipo: [{"text": {"content": v}}]}
        elif tipo == "select":
            prop[colonna] = {"select": {"name": v}}
        elif tipo == "date":
            prop[colonna] = {"date": {"start": v}}
        else:                                           # number e url
            prop[colonna] = {tipo: v}
    corpo = {"parent": {"database_id": DATABASE_ID}, "properties": prop}
    for tentativo in range(4):
        try:
            notion("POST", "/pages", corpo, scrittura=True)
            return
        except RispostaIncerta:
            time.sleep(5 + tentativo * 5)
            if esiste(i["ID univoco"]):                 # la scrittura era riuscita
                return
    raise RuntimeError("scrittura non riuscita dopo 4 tentativi")


# ------------------------------------------------------------------ 5. programma principale
def raccogli():
    """Legge le fonti e restituisce gli incontri controllati e senza ripetizioni."""
    calendario = leggi_calendario()
    esclusi, tutti, righe_tml = Counter(), [], {}
    # 1) TennisMyLife: si leggono sempre tutte le stagioni, perché servono a riconoscere le giocatrici di Wikipedia
    for anno in range(PRIMA_STAGIONE, max(STAGIONI + [OGGI.year]) + 1):
        righe = scarica(f"{anno}_wta.csv")
        time.sleep(PAUSA)
        if righe is None:
            avviso(f"File non ancora pubblicato dalla fonte: {anno}_wta.csv")
        else:
            righe_tml[anno] = righe
    anagrafe = Anagrafe([(anno, r) for anno, righe in righe_tml.items() for r in righe])
    for anno in STAGIONI:
        if anno in righe_tml:
            buoni = prepara(righe_tml[anno], anno, f"{anno}_wta.csv", calendario, esclusi)
            log(f"{anno}_wta.csv: {len(righe_tml[anno])} righe lette, {len(buoni)} nel perimetro")
            tutti += buoni
    if not tutti:
        raise RuntimeError("Nessun incontro letto: la fonte è vuota o è cambiata.")
    turni_bjk_finals(tutti)
    # 2) incontri mancanti in TennisMyLife
    aggiunti = integrazioni(calendario, anagrafe, {x for i in tutti for x in impronte(i)})
    log(f"integrazioni_tennis_wta.csv: {len(aggiunti)} incontri")
    tutti += aggiunti
    # 3) Wikipedia
    for anno in STAGIONI:
        if anno in righe_tml and not any(i["codice"] == f"{anno}-{ID_UNITED_CUP}" for i in tutti):
            coppa = united_cup(anno, calendario, anagrafe)
            log(f"Wikipedia, United Cup {anno}: {len(coppa)} incontri femminili")
            tutti += coppa
    tutti = solo_conclusi(tutti)
    quali = qualificazioni({(i["stagione"], i["idc"]) for i in tutti}, calendario, anagrafe)
    fine = {i["codice"]: i["Data"] for i in tutti}
    for i in quali:
        i["Data"] = i["Data"] or fine[i["codice"]]
    log(f"Wikipedia, qualificazioni: {len(quali)} incontri")
    tutti += quali
    completa_noc(tutti)
    uniforma_tornei(tutti, calendario)
    visti, unici = set(), []
    for i in tutti:
        chiavi = {i["ID univoco"]} | impronte(i)
        if chiavi & visti:
            avviso(f"Incontro ripetuto, scritto una volta sola: {i['Torneo']}, {i['Turno']}, {i['Incontro']}")
            continue
        visti |= chiavi
        unici.append(i)
    problemi = controlla_tabelloni(unici)
    controlla_calendario(unici, calendario)
    log(f"\nIncoerenze nei tabelloni: {problemi}")
    log(f"Giocatrici presenti solo nelle qualificazioni (senza ID TML): {len(anagrafe.sconosciute)}")
    if anagrafe.per_contenuto:
        log("Nomi abbinati perché uno contiene l'altro (dare un'occhiata): " + " · ".join(sorted(anagrafe.per_contenuto)))
    log("\nRighe escluse:")
    for motivo, n in esclusi.most_common():
        log(f"  {n:5d}  {motivo}")
    if SOLO_GARA:
        unici = [i for i in unici if SOLO_GARA in i["Torneo"].lower()]
        log(f"\nFiltro SOLO_GARA «{SOLO_GARA}»: {len(unici)} incontri")
    # dal torneo più vecchio al più recente
    unici.sort(key=lambda i: (i["Data"], i["Torneo"], i["Fase"] == "Tabellone principale", i["giorno"]))
    return unici


def riepilogo(incontri):
    log(f"\nINCONTRI DA SCRIVERE SE IL DATABASE È VUOTO: {len(incontri)}")
    conta = Counter((i["stagione"], i["Livello"], i["Fase"]) for i in incontri)
    tornei = defaultdict(set)
    for i in incontri:
        tornei[(i["stagione"], i["Livello"], i["Fase"])].add(i["Torneo"])
    for k, n in sorted(conta.items()):
        log(f"  {k[0]} · {k[1]:32s} {k[2]:22s} {len(tornei[k]):3d} tornei {n:5d} incontri")
    log("  Esito: " + " · ".join(f"{k} {n}" for k, n in Counter(i["Esito"] for i in incontri).most_common()))
    log(f"  Giocatrici diverse: {len({i['ID TML ' + n] or i['Player ' + n] for i in incontri for n in '12'})}")
    log(f"  Incontri con almeno una italiana: {sum('ITA' in (i['NOC 1'], i['NOC 2']) for i in incontri)}")


def salva_csv(incontri):
    """prova_tennis_wta.csv: si apre con Excel (punto e virgola). Solo per uso personale."""
    with open(CARTELLA / "prova_tennis_wta.csv", "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, list(COLONNE), delimiter=";", extrasaction="ignore")
        w.writeheader()
        w.writerows(incontri)


def scrivi_su_notion(incontri):
    livelli = controlla_colonne()
    ids, gia_viste = chiavi_in_notion(livelli)
    nuovi = [i for i in incontri if i["ID univoco"] not in ids and not impronte(i) & gia_viste]
    # Un incontro «nuovo» di un blocco già scritto è sospetto: quasi sempre la riga c'è, ma Notion la nasconde.
    # Non si scrive, per non creare doppioni. Se manca davvero, si rilancia con il campo solo_gara compilato.
    blocchi = {gruppo(u) for u in ids if u.count("|") >= 4}
    sospetti = [] if SOLO_GARA else [i for i in nuovi if gruppo(i["ID univoco"]) in blocchi]
    nuovi = [i for i in nuovi if i not in sospetti]
    log(f"\nRighe già presenti in Notion: {len(ids)} · incontri nuovi: {len(nuovi)} · sospetti, non scritti: {len(sospetti)}")
    for i in sospetti:
        avviso(f"Sospetto, non scritto (il resto del blocco è già in Notion): {i['Torneo']}, {i['Turno']}, {i['Incontro']}")
    if DRY_RUN:
        return 0
    # Con il database vuoto il doppio controllo riga per riga non serve (e raddoppierebbe i tempi)
    doppio_controllo = bool(ids)
    scritte = errori = trovate = 0
    for n, i in enumerate(nuovi, 1):
        if minuti() > TEMPO_MAX_MINUTI:
            log(f"Tempo massimo raggiunto: restano {len(nuovi) - n + 1} incontri, rilancia il workflow.")
            break
        try:
            if doppio_controllo and esiste(i["ID univoco"]):
                trovate += 1
                continue
            scrivi(i)
            scritte += 1
        except RuntimeError as e:
            errori += 1
            avviso(f"Non scritto: {i['Torneo']}, {i['Incontro']}: {e}")
            if errori >= 20:
                log("Troppi errori: mi fermo.")
                break
        if n % 250 == 0:
            log(f"  {n}/{len(nuovi)} · {minuti():.0f} minuti")
        time.sleep(PAUSA_NOTION)
    log(f"Righe scritte: {scritte} · già presenti al doppio controllo: {trovate} · errori: {errori}")
    return errori


def main():
    log(f"AGENTE TENNIS WTA 0.3 · {OGGI} · " + ("SOLO PROVA (non scrivo)" if DRY_RUN else "LANCIO VERO"))
    log(f"Stagioni: {', '.join(map(str, STAGIONI))}\n")
    errori = 0
    try:
        incontri = raccogli()
        riepilogo(incontri)
        salva_csv(incontri)
        if NOTION_TOKEN and DATABASE_ID:
            errori = scrivi_su_notion(incontri)
        elif DRY_RUN:
            log("\nNotion non collegato: in prova va bene così.")
        else:
            raise RuntimeError("Per il lancio vero servono i Secrets NOTION_TOKEN e NOTION_DATABASE_ID.")
    except RuntimeError as e:
        log(f"\nERRORE: {e}")
        errori = 1
    log(f"\nAVVISI ({len(AVVISI)}):")
    for a in AVVISI:
        log("  - " + a)
    log(f"\nDurata: {minuti():.1f} minuti")
    (CARTELLA / "rapporto_tennis_wta.txt").write_text("\n".join(RAPPORTO), encoding="utf-8")
    sys.exit(1 if errori else 0)


if __name__ == "__main__":
    main()
