# -*- coding: utf-8 -*-
"""
Lettore Wikipedia · qualificazioni WTA e United Cup                     versione 0.1 (16/12/2026, scheda 83)

A COSA SERVE
  TennisMyLife non ha le qualificazioni femminili, e nel 2026 nemmeno la United Cup. Questo file le legge da
  Wikipedia in inglese, con l'API ufficiale fatta apposta per i programmi (licenza dei testi: CC BY-SA 4.0).
  Non si lancia da solo: lo usa scrape_tennis_wta.py.

COME FUNZIONA
  Il testo di una pagina di Wikipedia contiene i tabelloni in questa forma:
      | RD1-team1='''{{flagicon|USA}} [[Katie Volynets]]'''      (tra ''' ''' = ha vinto)
      | RD1-score1-1='''6'''                                      (giochi del 1° set)
      | RD1-score2-1=6<sup>4</sup>                                (perso al tie-break, 4 punti)
  RD1, RD2, RD3 sono i turni; team1 gioca contro team2, team3 contro team4, e così via.
"""
import re
import time

import requests

API = "https://en.wikipedia.org/w/api.php"
# Wikipedia chiede ai programmi di presentarsi con un nome e un contatto
CHI_SONO = "agente-tennis-LA28/0.1 (progetto personale non commerciale; https://github.com/vier80)"
PAGINE_PER_VOLTA = 20
PAUSA = 1.0


# ------------------------------------------------------------------ 1. scaricare le pagine
def scarica_pagine(titoli):
    """Titoli -> {titolo chiesto: testo}. Una pagina che non esiste vale None."""
    uscita = {}
    titoli = list(dict.fromkeys(titoli))
    for n in range(0, len(titoli), PAGINE_PER_VOLTA):
        gruppo = titoli[n:n + PAGINE_PER_VOLTA]
        dati = _chiedi({"action": "query", "prop": "revisions", "rvprop": "content", "rvslots": "main",
                        "redirects": "1", "format": "json", "formatversion": "2", "maxlag": "5",
                        "titles": "|".join(gruppo)})
        # Wikipedia può cambiare il titolo (maiuscole, reindirizzamenti): si ricostruisce il percorso
        passaggi = {x["from"]: x["to"] for x in dati.get("normalized", []) + dati.get("redirects", [])}
        testi = {p["title"]: p["revisions"][0]["slots"]["main"]["content"]
                 for p in dati.get("pages", []) if p.get("revisions")}
        for t in gruppo:
            finale = t
            while finale in passaggi:
                finale = passaggi[finale]
            uscita[t] = testi.get(finale)
        time.sleep(PAUSA)
    return uscita


def _chiedi(parametri):
    errore = ""
    for tentativo in range(5):
        try:
            r = requests.get(API, params=parametri, timeout=60, headers={"User-Agent": CHI_SONO})
            if r.ok:
                j = r.json()
                # "maxlag" = Wikipedia è sotto sforzo e chiede di ripassare; "continue" = risposta a metà
                if "error" not in j and "continue" not in j:
                    return j["query"]
                errore = str(j.get("error", "risposta incompleta"))[:200]
            else:
                errore = f"risposta {r.status_code}"
        except (requests.RequestException, ValueError, KeyError) as e:
            errore = str(e)
        time.sleep(5 * (tentativo + 1))
    raise RuntimeError(f"Wikipedia non risponde: {errore}")


# ------------------------------------------------------------------ 2. pezzi di testo
def _modelli(testo, inizio):
    """Tutti i {{modelli}} il cui nome corrisponde a 'inizio', interi, contando le parentesi aperte e chiuse."""
    for m in re.finditer(r"\{\{\s*(?:" + inizio + ")", testo):
        livello, i = 0, m.start()
        while i < len(testo):
            if testo.startswith("{{", i):
                livello, i = livello + 1, i + 2
            elif testo.startswith("}}", i):
                livello, i = livello - 1, i + 2
                if livello == 0:
                    break
            else:
                i += 1
        yield testo[m.start() + 2:i - 2]


def _campi(modello):
    """Divide un modello sulle barre | esterne, senza toccare quelle dentro [[ ]] e {{ }}."""
    pezzi, livello, inizio, i = [], 0, 0, 0
    while i < len(modello):
        due = modello[i:i + 2]
        if due in ("{{", "[["):
            livello, i = livello + 1, i + 2
        elif due in ("}}", "]]"):
            livello, i = livello - 1, i + 2
        elif modello[i] == "|" and livello == 0:
            pezzi.append(modello[inizio:i])
            i += 1
            inizio = i
        else:
            i += 1
    return pezzi + [modello[inizio:]]


def _pulisci(testo):
    testo = re.sub(r"<ref[^>]*/>|<ref.*?</ref>|<!--.*?-->", "", testo, flags=re.S)
    return testo.replace("&nbsp;", " ").strip()


def _giocatrice(testo):
    """«'''{{flagicon|CHN}} [[Zhu Lin (tennis)|L Zhu]]'''» -> nome «Zhu Lin», NOC «CHN», vinto True.

    Il nome completo è quello della pagina collegata, perché quello mostrato a volte è abbreviato."""
    testo = _pulisci(testo)
    vinto = "'''" in testo
    b = re.search(r"\{\{\s*flag(?:icon|deco|athlete)?\s*\|\s*([A-Z]{3})?", testo, flags=re.I)
    noc = (b.group(1) or "") if b else ""
    c = re.search(r"\[\[([^\]|#]+)", testo)
    if c:
        nome = re.sub(r"\s*\(.*?\)\s*$", "", c.group(1))
    else:
        nome = re.sub(r"\{\{.*?\}\}|<[^>]+>|'''?", "", testo)
    return {"nome": " ".join(nome.replace("_", " ").split()), "noc": noc, "vinto": vinto}


def _set(testo):
    """Una casella del punteggio -> (giochi, punti del tie-break, nota). Vuota = None.

    nota: «r» = ritiro, «w» = non giocato (walkover), «[» = super tie-break al posto del set."""
    t = _pulisci(testo).replace("'''", "").replace("''", "")
    if re.search(r"w\s*/\s*o", t, flags=re.I):
        return None, None, "w"
    apice = re.search(r"<sup>\(?\s*(\w+)", t)
    apice = apice.group(1) if apice else ""
    numero = re.match(r"\s*(\[)?\s*(\d+)", re.sub(r"<sup>.*?</sup>", "", t))
    nota = "r" if apice.lower().startswith("r") else ("[" if numero and numero.group(1) else "")
    if not numero:
        return None, None, nota
    return int(numero.group(2)), int(apice) if apice.isdigit() else None, nota


def _punteggio(set1, set2):
    """Le caselle della vincitrice e della sconfitta -> «6-4 3-6 7-6(5)», «6-2 1-0 RET», «W/O»."""
    note = {s[2] for s in set1 + set2}
    if "w" in note:
        return "W/O"
    pezzi = []
    for (a, ta, na), (b, tb, nb) in zip(set1, set2):
        if a is None and b is None:
            continue
        a, b = a or 0, b or 0
        if na == "[" or nb == "[":
            pezzi.append(f"[{a}-{b}]")
            continue
        minore = min((x for x in (ta, tb) if x is not None), default=None)
        tie = f"({minore})" if minore is not None and {a, b} == {6, 7} else ""
        pezzi.append(f"{a}-{b}{tie}")
    return " ".join(pezzi + (["RET"] if "r" in note else []))


# ------------------------------------------------------------------ 3. i tabelloni a eliminazione
def leggi_tabelloni(testo):
    """Tutti gli incontri dei tabelloni in un testo. Restituisce (incontri, problemi)."""
    incontri, problemi = [], []
    for numero, modello in enumerate(_modelli(testo, r"\d+TeamBracket"), 1):
        campi, etichette = {}, {}
        for pezzo in _campi(modello)[1:]:
            chiave, uguale, valore = pezzo.partition("=")
            m = re.fullmatch(r"\s*RD(\d+)-(team|score)0*(\d+)(?:-(\d+))?\s*", chiave)
            e = re.fullmatch(r"\s*RD(\d+)\s*", chiave)
            if m and uguale:
                campi[(int(m[1]), m[2], int(m[3]), int(m[4] or 1))] = valore
            elif e:
                etichette[int(e[1])] = _pulisci(valore)
        for turno, _, posto, _ in sorted(k for k in campi if k[1] == "team" and k[2] % 2 == 1):
            uno = _giocatrice(campi[(turno, "team", posto, 1)])
            due = _giocatrice(campi.get((turno, "team", posto + 1, 1), ""))
            vuote = [g for g in (uno, due) if not g["nome"] or g["nome"].lower() in ("bye", "tbd")]
            if vuote:
                continue                                    # posto vuoto: bye, oppure turno non ancora giocato
            s1, s2 = ([_set(campi.get((turno, "score", p, n), "")) for n in range(1, 4)] for p in (posto, posto + 1))
            giocato = any(s[0] is not None or s[2] for s in s1 + s2)
            if uno["vinto"] == due["vinto"]:
                if giocato:
                    problemi.append(f"non si capisce chi ha vinto: {uno['nome']} - {due['nome']}")
                continue
            if due["vinto"]:
                uno, due, s1, s2 = due, uno, s2, s1
            incontri.append({"turno": turno, "etichetta": etichette.get(turno, ""), "tabellone": numero,
                             "vince": uno, "perde": due, "score": _punteggio(s1, s2)})
    return incontri, problemi


def sezione_qualificazioni(testo):
    """La parte della pagina «Singles» che va da == Qualifying == al titolo successivo dello stesso livello."""
    m = re.search(r"^==\s*Qualifying\s*==\s*$", testo or "", flags=re.M)
    if not m:
        return ""
    resto = testo[m.end():]
    fine = re.search(r"^==[^=].*$", resto, flags=re.M)
    return resto[:fine.start()] if fine else resto


# ------------------------------------------------------------------ 4. le sfide a squadre (United Cup)
def _set_squadre(testo):
    """Nelle sfide a squadre il tie-break è scritto in decimali: 6.035 = 6 giochi, 4 punti nel tie-break."""
    t = _pulisci(testo).replace("'''", "")
    m = re.match(r"(\d+)(?:\.(\d+))?", t)
    if not m:
        return None, None, "w" if re.search(r"w/?o", t, flags=re.I) else ""
    return int(m[1]), tiebreak_decimale(m[2]), "r" if re.search(r"\br\b|<sup>r", t) else ""


def tiebreak_decimale(d):
    return None if not d else int(round(float("0." + d) * 100 + 1e-6))


def leggi_squadre(testo):
    """Tutti i singolari delle sfide a squadre, uomini e donne insieme (li separa chi chiama).

    Restituisce righe con fase, squadre, data e le due giocatrici (o giocatori) nell'ordine vincitore-sconfitto."""
    incontri, problemi = [], []
    for sfida in _modelli(testo, r"(?:United Cup box|FedCupbox|DavisCupbox)"):
        posizione = testo.find(sfida)
        titoli = re.findall(r"^===([^=].*?)===\s*$", testo[:posizione], flags=re.M)
        campi = dict((k.strip(), v) for k, _, v in (p.partition("=") for p in _campi(sfida)[1:]))
        squadre = [_pulisci(campi.get(f"team{n}", "")) for n in (1, 2)]
        for nome, valore in campi.items():
            if not re.fullmatch(r"R\d", nome):
                continue
            for modello in _modelli(valore, "TennisMatch"):
                lati, corrente = {1: [], 2: []}, 1
                persone = {1: [], 2: []}
                for p in _campi(modello)[1:]:
                    k = re.fullmatch(r"\s*T(\d)P(\d)\s*=(.*)", p, flags=re.S)
                    if k:
                        corrente = int(k[1])
                        persone[corrente].append(_giocatrice(k[3])["nome"])
                    elif "=" not in p:
                        lati[corrente].append(_set_squadre(p))
                if len(persone[1]) != 1 or len(persone[2]) != 1:
                    continue                                # doppio
                s1, s2 = ((lati[n] + [(None, None, "")] * 3)[:3] for n in (1, 2))
                if all(s[0] is None for s in s1 + s2):
                    continue                                # singolare non giocato
                vinti = [sum((a[0] or 0) > (b[0] or 0) for a, b in zip(x, y)) for x, y in ((s1, s2), (s2, s1))]
                if vinti[0] == vinti[1]:
                    problemi.append(f"non si capisce chi ha vinto: {persone[1][0]} - {persone[2][0]}")
                    continue
                g1, g2 = ({"nome": persone[n][0], "noc": squadre[n - 1]} for n in (1, 2))
                if vinti[1] > vinti[0]:
                    g1, g2, s1, s2 = g2, g1, s2, s1
                incontri.append({"fase": titoli[-1].strip() if titoli else "", "data": _pulisci(campi.get("date", "")),
                                 "sfida": " - ".join(squadre), "vince": g1, "perde": g2, "score": _punteggio(s1, s2)})
    return incontri, problemi
