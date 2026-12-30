"""
Spotify Playlist Exporter
A small PySide6 desktop application to export Spotify playlist metadata to CSV.
"""

import base64
import csv
import hashlib
import json
import secrets
import threading
import time
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import requests
from PySide6.QtCore import QSettings, QThread, Signal, Qt
from PySide6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, QLabel,
    QLineEdit, QPushButton, QTableWidget, QTableWidgetItem, QFileDialog,
    QMessageBox, QProgressBar, QHeaderView, QGroupBox
)

API_BASE = "https://api.spotify.com/v1"
AUTHORIZE_URL = "https://accounts.spotify.com/authorize"
TOKEN_URL = "https://accounts.spotify.com/api/token"
DEFAULT_REDIRECT_URI = "http://127.0.0.1:8888/callback"
SCOPES = "playlist-read-private playlist-read-collaborative"

# The first four columns intentionally follow the requested order.
CSV_COLUMNS = [
    "Playlist", "Artiste", "Album", "Titre",
    "Date d'ajout", "Durée (ms)", "Popularité", "Explicite",
    "Date de sortie de l'album", "Numéro de piste", "Nombre de pistes de l'album",
    "Type", "URL Spotify", "URL de l'album", "URL de la playlist",
    "Identifiant du morceau", "Identifiants des artistes",
]


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


class OAuthThread(QThread):
    authenticated = Signal(dict)
    error = Signal(str)
    status = Signal(str)

    def __init__(self, client_id: str, redirect_uri: str):
        super().__init__()
        self.client_id = client_id.strip()
        self.redirect_uri = redirect_uri.strip()

    def run(self):
        try:
            parsed = urllib.parse.urlparse(self.redirect_uri)
            if parsed.scheme != "http" or parsed.hostname not in ("127.0.0.1", "localhost"):
                raise ValueError("Pour cette application locale, l'URI doit utiliser http://127.0.0.1.")
            if not parsed.port:
                raise ValueError("L'URI de redirection doit contenir un port, par exemple :8888.")
            callback_path = parsed.path or "/"
            state = secrets.token_urlsafe(24)
            verifier = _b64url(secrets.token_bytes(64))
            challenge = _b64url(hashlib.sha256(verifier.encode("ascii")).digest())

            result = {}
            class CallbackHandler(BaseHTTPRequestHandler):
                def do_GET(self):
                    query = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
                    if self.path.split("?")[0] != callback_path:
                        self.send_response(404)
                        self.end_headers()
                        return
                    if query.get("state", [""])[0] != state:
                        result["error"] = "État OAuth invalide. Recommence la connexion."
                    elif "error" in query:
                        result["error"] = query["error"][0]
                    else:
                        result["code"] = query.get("code", [""])[0]
                    body = ("<html><meta charset='utf-8'><body style='font-family:sans-serif'>"
                            "<h2>Spotify : autorisation reçue.</h2>"
                            "<p>Tu peux fermer cette fenêtre et revenir à l'application.</p>"
                            "</body></html>").encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)

                def log_message(self, *_):
                    pass

            server = HTTPServer((parsed.hostname, parsed.port), CallbackHandler)
            server.timeout = 180
            params = {
                "client_id": self.client_id,
                "response_type": "code",
                "redirect_uri": self.redirect_uri,
                "scope": SCOPES,
                "state": state,
                "code_challenge_method": "S256",
                "code_challenge": challenge,
            }
            url = AUTHORIZE_URL + "?" + urllib.parse.urlencode(params)
            self.status.emit("Ouverture du navigateur pour autoriser l'accès à Spotify…")
            webbrowser.open(url)
            self.status.emit("En attente de la réponse de Spotify (maximum 3 minutes)…")
            server.handle_request()
            server.server_close()

            if "error" in result:
                raise RuntimeError(result["error"])
            if not result.get("code"):
                raise TimeoutError("Aucune réponse reçue. Vérifie l'URI de redirection et réessaie.")

            response = requests.post(TOKEN_URL, data={
                "client_id": self.client_id,
                "grant_type": "authorization_code",
                "code": result["code"],
                "redirect_uri": self.redirect_uri,
                "code_verifier": verifier,
            }, timeout=30)
            if not response.ok:
                raise RuntimeError(f"Spotify n'a pas délivré le jeton : {response.status_code} — {response.text}")
            self.authenticated.emit(response.json())
        except Exception as exc:
            self.error.emit(str(exc))


class FetchThread(QThread):
    rows_ready = Signal(list)
    progress = Signal(int, int, str)
    error = Signal(str)
    finished_message = Signal(str)

    def __init__(self, access_token: str):
        super().__init__()
        self.access_token = access_token
        self.session = requests.Session()
        self.session.headers.update({"Authorization": f"Bearer {access_token}"})

    def get_json(self, url, params=None):
        for attempt in range(5):
            response = self.session.get(url, params=params, timeout=40)
            if response.status_code == 429:
                wait = int(response.headers.get("Retry-After", "2"))
                time.sleep(min(wait, 30))
                continue
            if response.status_code == 401:
                raise RuntimeError("Le jeton Spotify a expiré. Reconnecte-toi.")
            if not response.ok:
                raise RuntimeError(f"Erreur Spotify {response.status_code} : {response.text[:500]}")
            return response.json()
        raise RuntimeError("Limite de requêtes Spotify atteinte. Réessaie dans quelques instants.")

    def run(self):
        try:
            playlists = []
            offset = 0
            while True:
                data = self.get_json(f"{API_BASE}/me/playlists", {"limit": 50, "offset": offset})
                batch = data.get("items", [])
                playlists.extend(batch)
                if not data.get("next") or not batch:
                    break
                offset += len(batch)

            total = len(playlists)
            rows = []
            for index, playlist in enumerate(playlists, 1):
                name = playlist.get("name", "")
                pid = playlist.get("id")
                purl = playlist.get("external_urls", {}).get("spotify", "")
                self.progress.emit(index - 1, total, f"Lecture : {name}")
                offset = 0
                while True:
                    data = self.get_json(f"{API_BASE}/playlists/{pid}/items",
                                         {"limit": 100, "offset": offset})
                    items = data.get("items", [])
                    for entry in items:
                        track = entry.get("item") or entry.get("track") or {}
                        if not track:
                            continue
                        # Episodes and unavailable/deleted items are retained where possible.
                        artists = track.get("artists") or []
                        album = track.get("album") or {}
                        rows.append({
                            "Playlist": name,
                            "Artiste": ", ".join(a.get("name", "") for a in artists),
                            "Album": album.get("name", ""),
                            "Titre": track.get("name", ""),
                            "Date d'ajout": entry.get("added_at", ""),
                            "Durée (ms)": track.get("duration_ms", ""),
                            "Popularité": track.get("popularity", ""),
                            "Explicite": track.get("explicit", ""),
                            "Date de sortie de l'album": album.get("release_date", ""),
                            "Numéro de piste": track.get("track_number", ""),
                            "Nombre de pistes de l'album": album.get("total_tracks", ""),
                            "Type": track.get("type", ""),
                            "URL Spotify": track.get("external_urls", {}).get("spotify", ""),
                            "URL de l'album": album.get("external_urls", {}).get("spotify", ""),
                            "URL de la playlist": purl,
                            "Identifiant du morceau": track.get("id", ""),
                            "Identifiants des artistes": ", ".join(a.get("id", "") for a in artists),
                        })
                    if not data.get("next") or not items:
                        break
                    offset += len(items)
                self.progress.emit(index, total, f"Playlists traitées : {index}/{total}")

            self.rows_ready.emit(rows)
            self.finished_message.emit(f"Récupération terminée : {total} playlist(s), {len(rows)} entrée(s).")
        except Exception as exc:
            self.error.emit(str(exc))


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Spotify Playlist Exporter")
        self.resize(1120, 720)
        self.settings = QSettings("SpotifyPlaylistExporter", "SpotifyPlaylistExporter")
        self.token = None
        self.refresh_token = None
        self.rows = []
        self.oauth_thread = None
        self.fetch_thread = None

        root = QWidget()
        self.setCentralWidget(root)
        layout = QVBoxLayout(root)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.setSpacing(12)

        title = QLabel("Spotify Playlist Exporter")
        title.setObjectName("title")
        subtitle = QLabel("Récupère tes playlists Spotify et exporte leurs morceaux en CSV.")
        subtitle.setObjectName("subtitle")
        layout.addWidget(title)
        layout.addWidget(subtitle)

        config = QGroupBox("Connexion Spotify")
        config_layout = QVBoxLayout(config)
        row1 = QHBoxLayout()
        row1.addWidget(QLabel("Client ID :"))
        self.client_id = QLineEdit(self.settings.value("client_id", ""))
        self.client_id.setPlaceholderText("Colle ici le Client ID de ton application Spotify")
        row1.addWidget(self.client_id, 1)
        config_layout.addLayout(row1)
        row2 = QHBoxLayout()
        row2.addWidget(QLabel("URI de redirection :"))
        self.redirect_uri = QLineEdit(self.settings.value("redirect_uri", DEFAULT_REDIRECT_URI))
        row2.addWidget(self.redirect_uri, 1)
        self.connect_btn = QPushButton("Se connecter à Spotify")
        self.connect_btn.clicked.connect(self.connect_spotify)
        row2.addWidget(self.connect_btn)
        config_layout.addLayout(row2)
        layout.addWidget(config)

        actions = QHBoxLayout()
        self.fetch_btn = QPushButton("Récupérer toutes les playlists")
        self.fetch_btn.setEnabled(False)
        self.fetch_btn.clicked.connect(self.fetch_playlists)
        actions.addWidget(self.fetch_btn)
        self.export_btn = QPushButton("Exporter en CSV…")
        self.export_btn.setEnabled(False)
        self.export_btn.clicked.connect(self.export_csv)
        actions.addWidget(self.export_btn)
        actions.addStretch()
        layout.addLayout(actions)

        self.status = QLabel("Prêt. Renseigne ton Client ID Spotify pour commencer.")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.progress = QProgressBar()
        self.progress.setValue(0)
        layout.addWidget(self.progress)

        self.table = QTableWidget(0, len(CSV_COLUMNS))
        self.table.setHorizontalHeaderLabels(CSV_COLUMNS)
        self.table.setAlternatingRowColors(True)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setStretchLastSection(True)
        layout.addWidget(self.table, 1)

        note = QLabel(
            "Les playlists privées nécessitent l'autorisation playlist-read-private. "
            "Les données sont lues depuis l'API Spotify ; aucun fichier audio n'est téléchargé."
        )
        note.setObjectName("note")
        note.setWordWrap(True)
        layout.addWidget(note)

        self.setStyleSheet("""
            QMainWindow, QWidget { background: #101820; color: #e8edf2; font-size: 10pt; }
            QGroupBox { border: 1px solid #344454; border-radius: 8px; margin-top: 10px; padding: 10px; }
            QGroupBox::title { subcontrol-origin: margin; left: 10px; padding: 0 5px; color: #9fb3c8; }
            QLabel#title { font-size: 22pt; font-weight: 700; color: #ffffff; }
            QLabel#subtitle, QLabel#note { color: #a9bac9; }
            QLineEdit { background: #1b2936; border: 1px solid #405466; border-radius: 5px; padding: 8px; }
            QPushButton { background: #1db954; color: #07140b; border: 0; border-radius: 5px; padding: 9px 14px; font-weight: 700; }
            QPushButton:hover { background: #35d36e; }
            QPushButton:disabled { background: #405466; color: #aab6c0; }
            QTableWidget { background: #172431; alternate-background-color: #1c2b39; gridline-color: #344454; border: 1px solid #344454; }
            QHeaderView::section { background: #26394a; color: #e8edf2; padding: 7px; border: 0; }
            QProgressBar { border: 1px solid #405466; border-radius: 5px; text-align: center; background: #1b2936; }
            QProgressBar::chunk { background: #1db954; border-radius: 4px; }
        """)

    def connect_spotify(self):
        cid = self.client_id.text().strip()
        redirect = self.redirect_uri.text().strip()
        if not cid:
            QMessageBox.warning(self, "Client ID manquant", "Crée une application Spotify et colle son Client ID ici.")
            return
        self.settings.setValue("client_id", cid)
        self.settings.setValue("redirect_uri", redirect)
        self.connect_btn.setEnabled(False)
        self.status.setText("Préparation de la connexion…")
        self.oauth_thread = OAuthThread(cid, redirect)
        self.oauth_thread.status.connect(self.status.setText)
        self.oauth_thread.authenticated.connect(self.on_authenticated)
        self.oauth_thread.error.connect(self.on_error)
        self.oauth_thread.finished.connect(lambda: self.connect_btn.setEnabled(True))
        self.oauth_thread.start()

    def on_authenticated(self, token_data):
        self.token = token_data.get("access_token")
        self.refresh_token = token_data.get("refresh_token")
        self.fetch_btn.setEnabled(bool(self.token))
        self.status.setText("Connexion autorisée. Tu peux récupérer tes playlists.")
        QMessageBox.information(self, "Spotify connecté", "Autorisation réussie !")

    def fetch_playlists(self):
        if not self.token:
            return
        self.fetch_btn.setEnabled(False)
        self.export_btn.setEnabled(False)
        self.progress.setValue(0)
        self.rows = []
        self.table.setRowCount(0)
        self.fetch_thread = FetchThread(self.token)
        self.fetch_thread.progress.connect(self.on_progress)
        self.fetch_thread.rows_ready.connect(self.on_rows)
        self.fetch_thread.error.connect(self.on_error)
        self.fetch_thread.finished_message.connect(self.on_fetch_finished)
        self.fetch_thread.finished.connect(lambda: self.fetch_btn.setEnabled(bool(self.token)))
        self.fetch_thread.start()

    def on_progress(self, current, total, message):
        self.status.setText(message)
        self.progress.setMaximum(max(total, 1))
        self.progress.setValue(current)

    def on_rows(self, rows):
        self.rows = rows
        self.table.setRowCount(len(rows))
        for r, row in enumerate(rows):
            for c, column in enumerate(CSV_COLUMNS):
                value = row.get(column, "")
                item = QTableWidgetItem(str(value))
                item.setToolTip(str(value))
                self.table.setItem(r, c, item)
        self.export_btn.setEnabled(bool(rows))
        self.table.resizeRowsToContents()

    def on_fetch_finished(self, message):
        self.status.setText(message)
        self.progress.setValue(self.progress.maximum())

    def on_error(self, message):
        self.status.setText("Une erreur est survenue.")
        QMessageBox.critical(self, "Erreur", message)

    def export_csv(self):
        if not self.rows:
            return
        filename, _ = QFileDialog.getSaveFileName(
            self, "Exporter les playlists", "spotify_playlists.csv", "Fichiers CSV (*.csv)"
        )
        if not filename:
            return
        if not filename.lower().endswith(".csv"):
            filename += ".csv"
        try:
            # utf-8-sig improves compatibility with Excel while preserving UTF-8.
            with open(filename, "w", newline="", encoding="utf-8-sig") as f:
                writer = csv.DictWriter(f, fieldnames=CSV_COLUMNS, delimiter=";")
                writer.writeheader()
                writer.writerows(self.rows)
            QMessageBox.information(self, "Export terminé", f"Fichier CSV créé :\n{filename}")
            self.status.setText(f"Export effectué : {filename}")
        except Exception as exc:
            self.on_error(f"Impossible d'écrire le CSV : {exc}")


def main():
    app = QApplication([])
    app.setApplicationName("Spotify Playlist Exporter")
    window = MainWindow()
    window.show()
    app.exec()


if __name__ == "__main__":
    main()
