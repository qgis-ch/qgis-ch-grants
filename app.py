import streamlit as st
import json
import sqlite3
import pandas as pd
import base64
import hmac
import logging
import math
import os
import random
import re
import time

# --- KONFIGURATION ---
CONFIG_FILE = 'data/projekte.json'
DB_FILE = 'data/votes.db'
TOKENS_FILE = 'data/tokens.txt'
LOGO_FILE = 'logo.png'

# Admin-Zugang: Passwort kommt aus der Umgebung, nicht aus projekte.json
ADMIN_PASSWORD = os.environ.get('ADMIN_PASSWORD', '')
ADMIN_MAX_FAILED = 5          # Fehlversuche ...
ADMIN_WINDOW_SECONDS = 15 * 60  # ... innerhalb dieses Zeitfensters sperren den Login

EMAIL_MAX_LENGTH = 254
EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+\-]+@[A-Za-z0-9\-]+(\.[A-Za-z0-9\-]+)*\.[A-Za-z]{2,}$")
CSV_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")

# Fehler landen mit Traceback im Server-Log (docker logs), Besucher sehen nur diese Meldungen
logger = logging.getLogger("qgis_ch_grants")
MSG_UNAVAILABLE = ("Die Abstimmung ist zurzeit nicht verfügbar, bitte später erneut versuchen. "
                   "- Le vote n'est pas disponible pour le moment, merci de réessayer plus tard.")
MSG_DB_ERROR = ("Technischer Fehler, bitte später erneut versuchen. "
                "- Erreur technique, merci de réessayer plus tard.")

def is_valid_email(email):
    return len(email) <= EMAIL_MAX_LENGTH and EMAIL_RE.match(email) is not None

def fmt_amount(n):
    """Betrag im Schweizer Format mit Apostroph als Tausendertrennzeichen (10'000)."""
    return f"{n:,}".replace(",", "'")

def csv_safe(value):
    """Verhindert Formel-Injection in Excel/LibreOffice (OWASP CSV Injection)."""
    if isinstance(value, str) and value.startswith(CSV_FORMULA_PREFIXES):
        return "'" + value
    return value

def load_config():
    with open(CONFIG_FILE, 'r', encoding='utf-8') as f:
        return json.load(f)

try:
    config = load_config()
except (OSError, ValueError):  # ValueError deckt auch json.JSONDecodeError ab
    logger.exception("Konfiguration %s konnte nicht geladen werden", CONFIG_FILE)
    st.error(MSG_UNAVAILABLE)
    st.stop()

# --- DATENBANK & MIGRATION ---
def init_db():
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    
    # Tabelle erstellen (falls nicht existiert)
    c.execute('''CREATE TABLE IF NOT EXISTS votes
                 (token TEXT PRIMARY KEY, 
                  email TEXT, 
                  selected_projects TEXT, 
                  total_cost INTEGER, 
                  timestamp DATETIME DEFAULT CURRENT_TIMESTAMP)''')
    
    # Fehlversuche beim Admin-Login (global, nicht pro Session)
    c.execute("CREATE TABLE IF NOT EXISTS admin_login_attempts (ts REAL NOT NULL)")

    # MIGRATION: Prüfen, ob Spalte 'email' schon existiert (für Update von alter Version)
    c.execute("PRAGMA table_info(votes)")
    columns = [info[1] for info in c.fetchall()]
    if 'email' not in columns:
        c.execute("ALTER TABLE votes ADD COLUMN email TEXT")
        
    conn.commit()
    conn.close()

def check_admin_password(candidate):
    # Als bytes vergleichen: compare_digest wirft bei Nicht-ASCII-str einen TypeError
    return hmac.compare_digest(candidate.encode('utf-8'), ADMIN_PASSWORD.encode('utf-8'))

def admin_lock_remaining():
    """Sekunden, bis der Admin-Login wieder möglich ist (0 = nicht gesperrt)."""
    now = time.time()
    conn = sqlite3.connect(DB_FILE)
    try:
        rows = conn.execute("SELECT ts FROM admin_login_attempts WHERE ts > ? ORDER BY ts",
                            (now - ADMIN_WINDOW_SECONDS,)).fetchall()
    finally:
        conn.close()
    if len(rows) < ADMIN_MAX_FAILED:
        return 0
    return max(0, rows[-ADMIN_MAX_FAILED][0] + ADMIN_WINDOW_SECONDS - now)

def record_admin_attempt():
    conn = sqlite3.connect(DB_FILE)
    conn.execute("DELETE FROM admin_login_attempts WHERE ts <= ?", (time.time() - ADMIN_WINDOW_SECONDS,))
    conn.execute("INSERT INTO admin_login_attempts (ts) VALUES (?)", (time.time(),))
    conn.commit()
    conn.close()

def clear_admin_attempts():
    conn = sqlite3.connect(DB_FILE)
    conn.execute("DELETE FROM admin_login_attempts")
    conn.commit()
    conn.close()

def check_token_status(token):
    """Gibt "OK", "INVALID", "USED", "ERROR_NO_TOKEN_FILE" oder "ERROR" zurück."""
    if not os.path.exists(TOKENS_FILE):
        return "ERROR_NO_TOKEN_FILE"

    try:
        with open(TOKENS_FILE, 'r') as f:
            valid_tokens = [line.strip() for line in f if line.strip()]

        if token not in valid_tokens:
            return "INVALID"

        conn = sqlite3.connect(DB_FILE)
        try:
            exists = conn.execute("SELECT 1 FROM votes WHERE token=?", (token,)).fetchone()
        finally:
            conn.close()
    except (OSError, sqlite3.Error):
        logger.exception("Token-Prüfung fehlgeschlagen")
        return "ERROR"

    if exists:
        return "USED"
    return "OK"

def save_vote(token, email, selected_ids, total_cost):
    """Gibt "OK", "USED" (Token schon verwendet) oder "ERROR" zurück."""
    ids_str = ",".join(selected_ids)
    try:
        conn = sqlite3.connect(DB_FILE)
        try:
            conn.execute("INSERT INTO votes (token, email, selected_projects, total_cost) VALUES (?, ?, ?, ?)",
                         (token, email, ids_str, total_cost))
            conn.commit()
        finally:
            conn.close()
        return "OK"
    except sqlite3.IntegrityError:
        return "USED"
    except sqlite3.Error:
        logger.exception("Stimme konnte nicht gespeichert werden")
        return "ERROR"

# --- GUI LOGIK ---
st.set_page_config(page_title=config['titel'], page_icon="📊")

# Logo anzeigen falls vorhanden
if os.path.exists(LOGO_FILE):
    st.image(LOGO_FILE, width=200, alt="QGIS-CH Logo")

try:
    init_db()
except sqlite3.Error:
    logger.exception("Datenbank %s konnte nicht initialisiert werden", DB_FILE)
    st.error(MSG_UNAVAILABLE)
    st.stop()

if 'user_type' not in st.session_state:
    st.session_state.user_type = None

# --- ANIMATION ---
def logo_celebration(count=40):
    """Lässt viele QGIS-CH-Logos über den Bildschirm aufsteigen (Ersatz für st.balloons)."""
    if not os.path.exists(LOGO_FILE):
        st.balloons()
        return
    with open(LOGO_FILE, 'rb') as f:
        logo_b64 = base64.b64encode(f.read()).decode('ascii')

    logos = []
    for _ in range(count):
        logos.append(
            '<div class="qgis-logo-fly" style="'
            f'left:{random.uniform(-5, 95):.1f}vw;'
            f'width:{random.uniform(70, 160):.0f}px;'
            f'animation-delay:{random.uniform(0, 2.5):.2f}s;'
            f'animation-duration:{random.uniform(3.5, 6):.2f}s;'
            f'--drift:{random.uniform(-120, 120):.0f}px;'
            f'--rot:{random.uniform(-45, 45):.0f}deg"></div>'
        )

    st.html(f"""
<style>
.qgis-logo-fly {{
    position: fixed;
    bottom: -200px;
    aspect-ratio: 200 / 144;
    background: url("data:image/png;base64,{logo_b64}") center / contain no-repeat;
    pointer-events: none;
    z-index: 999999;
    opacity: 0;
    animation-name: qgis-logo-rise;
    animation-timing-function: ease-out;
    animation-fill-mode: forwards;
}}
@keyframes qgis-logo-rise {{
    0%   {{ transform: translate(0, 0) rotate(0deg); opacity: 0; }}
    8%   {{ opacity: 1; }}
    85%  {{ opacity: 1; }}
    100% {{ transform: translate(var(--drift), -125vh) rotate(var(--rot)); opacity: 0; }}
}}
@media (prefers-reduced-motion: reduce) {{
    .qgis-logo-fly {{ display: none; }}
}}
</style>
<div>{''.join(logos)}</div>
""")

# --- SIDEBAR ---
def logout():
    st.session_state.pop('token', None)
    st.session_state.user_type = None
    st.rerun()

with st.sidebar:
    if st.session_state.user_type is not None:
        mode = "Abstimmung" if st.session_state.user_type == 'voter' else "Admin-Bereich"
        st.caption(f"Angemeldet: {mode}")
        if st.button("Logout", key="logout_button"):
            logout()
    else:
        # Wähler melden sich in der Hauptansicht an (auf dem Handy ist die Sidebar eingeklappt),
        # die Sidebar enthält nur den Admin-Login.
        st.header("Admin")
        if not ADMIN_PASSWORD:
            st.error("Admin-Login deaktiviert: ADMIN_PASSWORD ist nicht gesetzt.")
        else:
            # Formular, damit Enter im Passwortfeld das Login auslöst
            with st.form("admin_login_form"):
                admin_pw = st.text_input("Admin Passwort", type="password", key="admin_pw")
                admin_submitted = st.form_submit_button("Login", key="admin_login_button")
            if admin_submitted:
                try:
                    wait = admin_lock_remaining()
                    if wait > 0:
                        st.error(f"Zu viele Fehlversuche. Bitte in {math.ceil(wait / 60)} Min. erneut versuchen.")
                        login_ok = False
                    else:
                        record_admin_attempt()  # vor dem Vergleich zählen, damit parallele Versuche nicht durchrutschen
                        login_ok = check_admin_password(admin_pw)
                        if login_ok:
                            clear_admin_attempts()
                        else:
                            st.error("Falsches Passwort")
                except sqlite3.Error:
                    # Ohne funktionierende Sperre kein Login (fail closed)
                    logger.exception("Admin-Login: Datenbankfehler")
                    st.error("Datenbankfehler, Login nicht möglich. Details im Server-Log.")
                    login_ok = False
                if login_ok:
                    st.session_state.user_type = 'admin'
                    st.rerun()

# --- VOTER VIEW ---
if st.session_state.user_type == 'voter':
    st.title(config['titel'])

    limit = config['budget_limit']
    currency = config['waehrung']

    # E-Mail Abfrage
    email = st.text_input("Deine offizielle QGIS-CH-Mitglieder-E-Mail-Adresse (Pflichtfeld). - Ton adresse e-mail officielle de membre QGIS-CH (obligatoire).", placeholder="name@beispiel.ch", max_chars=EMAIL_MAX_LENGTH, key="email").strip()
    st.caption("🔒 Datenschutz: Deine E-Mail-Adresse wird zusammen mit deiner Stimme gespeichert und ist für die Admins einsehbar. Sie dient nur der Prüfung der Mitgliedschaft. "
               "- Protection des données : ton adresse e-mail est enregistrée avec ton vote et visible pour les administrateurs. Elle sert uniquement à vérifier l'adhésion.")

    st.divider()
    st.write(f"Wähle deine Favoriten aus, insgesamt höchstens {fmt_amount(limit)} {currency}. - Choisis tes favoris, au total {fmt_amount(limit)} {currency} au maximum.")

    # Checkboxen für Projekte
    selected = []
    for p in config['projekte']:
        label = f"**{p['name']}**"
        if p.get('beschreibung'):
            label += f" - _{p['beschreibung']}_"
        # Präfix, damit Projekt-IDs nicht mit anderen Widget-Keys kollidieren
        if st.checkbox(f"{label}  \n💰 {fmt_amount(p['kosten'])} {currency}", key=f"proj_{p['id']}"):
            selected.append(p)

    selected_ids = [p['id'] for p in selected]
    current_total = sum(p['kosten'] for p in selected)
    remaining = limit - current_total
    over_budget = current_total > limit

    # Zusammenfassung vor dem Absenden
    st.divider()
    st.subheader("Deine Auswahl - Ta sélection")
    if selected:
        st.markdown("\n".join(f"- {p['name']}: {fmt_amount(p['kosten'])} {currency}" for p in selected))
    st.progress(min(current_total / limit, 1.0) if limit > 0 else 0.0,
                text=f"{fmt_amount(current_total)} / {fmt_amount(limit)} {currency}")

    # Gründe, warum noch nicht abgestimmt werden kann
    if over_budget:
        st.error(f"⚠️ Budget um {fmt_amount(-remaining)} {currency} überschritten. - Budget dépassé de {fmt_amount(-remaining)} {currency}.")
    missing = []
    if not selected:
        missing.append("Bitte mindestens ein Projekt auswählen. - Choisis au moins un projet.")
    if not is_valid_email(email):
        missing.append("Bitte eine gültige E-Mail-Adresse eingeben. - Indique une adresse e-mail valide.")
    for msg in missing:
        st.info(msg)

    can_vote = not over_budget and not missing
    if can_vote:
        st.caption("Nach dem Absenden kann die Stimme nicht mehr geändert werden. - Une fois envoyé, le vote ne peut plus être modifié.")

    if st.button("✅ Abstimmen - Voter", type="primary", disabled=not can_vote, width="stretch", key="vote_button"):
        result = save_vote(st.session_state.token, email, selected_ids, current_total)
        if result == "OK":
            st.session_state.pop('token', None)
            st.session_state.user_type = None
            st.session_state.vote_done = True
            st.session_state.celebrate = True
            st.rerun()
        elif result == "USED":
            st.error("Mit diesem Code wurde bereits abgestimmt. - Ce code a déjà été utilisé pour voter.")
        else:
            st.error("Fehler beim Speichern, bitte später erneut versuchen. - Erreur lors de l'enregistrement, merci de réessayer plus tard.")

    # SIDEBAR Budget-Anzeige (Live-Update)
    with st.sidebar:
        st.divider()
        st.subheader("💰 Budget")

        if over_budget:
            st.error(f"{fmt_amount(-remaining)} {currency}", title="Überschritten! - Dépassé !")
        elif current_total == 0:
            st.info(f"{fmt_amount(limit)} {currency}", title="Verfügbar - Disponible")
        else:
            st.success(f"{fmt_amount(remaining)} {currency}", title="Verbleibend - Restant")
            st.caption(f"Ausgewählt - Sélectionné: {fmt_amount(current_total)} {currency}")


# --- ADMIN VIEW ---
elif st.session_state.user_type == 'admin':
    st.title("Admin Dashboard 🔒")
    
    try:
        conn = sqlite3.connect(DB_FILE)
        try:
            df = pd.read_sql_query("SELECT * FROM votes", conn)
        finally:
            conn.close()
    except (sqlite3.Error, pd.errors.DatabaseError):  # pandas verpackt sqlite-Fehler in DatabaseError
        logger.exception("Stimmen konnten nicht gelesen werden")
        st.error("Datenbankfehler, Stimmen können nicht angezeigt werden. Details im Server-Log.")
        st.stop()
    
    st.metric("Abgegebene Stimmen", len(df))
    
    if not df.empty:
        # 1. Rangliste berechnen
        all_votes = []
        for ids_str in df['selected_projects']:
            if ids_str:
                all_votes.extend(ids_str.split(','))
            
        vote_counts = pd.Series(all_votes).value_counts()

        # Mapping erstellen: ID -> Name & Kosten
        proj_map = {p['id']: p for p in config['projekte']}

        # Alle Projekte aus der Config, auch solche ohne Stimmen
        rows = [{'Projekt': p['name'], 'Stimmen': int(vote_counts.get(p['id'], 0)), 'Kosten': p['kosten']}
                for p in config['projekte']]
        # Stimmen für IDs, die nicht (mehr) in der Config stehen
        rows += [{'Projekt': f"Unbekannt ({pid})", 'Stimmen': int(n), 'Kosten': 0}
                 for pid, n in vote_counts.items() if pid not in proj_map]

        ranking = pd.DataFrame(rows)
        ranking['Volumen'] = ranking['Stimmen'] * ranking['Kosten']
        ranking = ranking.sort_values(['Stimmen', 'Projekt'], ascending=[False, True]).reset_index(drop=True)
        ranking.index = ranking.index + 1  # Rang ab 1
        ranking.index.name = 'Rang'

        currency = config['waehrung']
        st.subheader("Rangliste")
        st.dataframe(
            ranking,
            width="stretch",
            column_config={
                # "localized": Tausendertrennzeichen gemäss Browser-Locale (de-CH: 10’000)
                'Kosten': st.column_config.NumberColumn(f"Kosten ({currency})", format="localized"),
                'Volumen': st.column_config.NumberColumn(f"Volumen ({currency})", format="localized",
                                                         help="Stimmen × Kosten"),
            },
            alt="Rangliste der Projekte nach Anzahl Stimmen",
        )

        # 2. Detaillierter CSV Export für Admins
        st.subheader("Datenexport")
        
        # Wir bauen den DataFrame um, damit er lesbarer ist
        export_data = []
        for index, row in df.iterrows():
            sel_ids = row['selected_projects'].split(',') if row['selected_projects'] else []
            
            # Klarnamen und Preise auflisten
            details = []
            for pid in sel_ids:
                p = proj_map.get(pid, {})
                details.append(f"{p.get('name', pid)} ({p.get('kosten', 0)})")
            
            export_data.append({
                "Token": row['token'],
                "Email": row.get('email', '-'), # Fallback für alte Daten
                "Zeitstempel": row['timestamp'],
                "Gesamtkosten": row['total_cost'],
                "Gewählte Projekte (Details)": "; ".join(details),
                "Projekt IDs": row['selected_projects']
            })
            
        export_df = pd.DataFrame(export_data).map(csv_safe)
        csv = export_df.to_csv(index=False).encode('utf-8')
        
        st.download_button(
            "Detaillierte CSV herunterladen",
            data=csv, 
            file_name="budget_abstimmung_detail.csv", 
            mime="text/csv",
            key="csv_download",
        )
    else:
        st.info("Noch keine Daten.")

elif st.session_state.get('vote_done'):
    if st.session_state.pop('celebrate', False):
        logo_celebration()
    st.success("Stimme gespeichert! Vielen Dank. - Vote enregistré ! Merci beaucoup.")
    if st.button("Zurück zum Start - Retour au début", key="back_button"):
        st.session_state.vote_done = False
        st.rerun()

# --- LOGIN WÄHLER ---
else:
    st.title(config['titel'])
    # Formular, damit Enter im Code-Feld das Login auslöst
    with st.form("voter_login_form"):
        token_input = st.text_input("Zugangscode - Code d'accès", type="password", key="token_input")
        voter_submitted = st.form_submit_button("Starten - Commencer", type="primary", key="voter_login_button")
    if voter_submitted:
        # Tokens bestehen nur aus Grossbuchstaben und Ziffern: Leerzeichen und Kleinschreibung tolerieren
        token = token_input.strip().upper()
        status = check_token_status(token)
        if status == "OK":
            st.session_state.user_type = 'voter'
            st.session_state.token = token
            st.session_state.vote_done = False
            st.rerun()
        elif status == "USED":
            st.error("Code bereits verwendet. - Code déjà utilisé.")
        elif status == "ERROR_NO_TOKEN_FILE":
            st.error("Die Abstimmung ist noch nicht eingerichtet. - Le vote n'est pas encore configuré.")
        elif status == "ERROR":
            st.error(MSG_DB_ERROR)
        else:
            st.error("Ungültiger Code. - Code invalide.")
