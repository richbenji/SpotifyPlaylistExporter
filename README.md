# Spotify Playlist Exporter

Application de bureau Python / PySide6 pour récupérer les playlists d'un compte Spotify et exporter leurs morceaux en CSV.

![Spotify Playlist Exporter](./Spotify Playlist Exporter.png)

## Fonctionnalités

- Connexion Spotify via OAuth 2.0 Authorization Code avec PKCE (pas de Client Secret à stocker).
- Récupération des playlists du compte, y compris les playlists privées autorisées.
- Parcours paginé des playlists et de leurs éléments.
- Aperçu des données dans une table Qt.
- Export CSV UTF-8 avec BOM, séparateur `;` (pratique pour Excel en français).
- Les quatre premières colonnes sont exactement : `Playlist`, `Artiste`, `Album`, `Titre`.
- Colonnes supplémentaires : date d'ajout, durée, popularité si disponible, explicite, date de sortie, numéros de piste, type, URLs et identifiants.

## Prérequis

- Python 3.10 ou plus récent.
- Un compte Spotify.
- Une application créée dans le [tableau de bord Spotify Developer](https://developer.spotify.com/dashboard).

## Configuration Spotify (à faire une seule fois)

1. Crée une application dans le tableau de bord Spotify Developer.
2. Dans les paramètres de l'application, ajoute cette Redirect URI exactement :

   `http://127.0.0.1:8888/callback`

3. Copie le **Client ID** (pas besoin du Client Secret).
4. Lance l'application, colle le Client ID, puis clique sur « Se connecter à Spotify ».
5. Autorise l'accès demandé dans le navigateur. Reviens ensuite à l'application.

Le programme demande uniquement les permissions de lecture des playlists (`playlist-read-private` et `playlist-read-collaborative`). Il ne modifie pas les playlists et ne télécharge aucun fichier audio.

## Installation sous Linux (Kubuntu / Fedora / Manjaro)

Depuis le dossier du projet :

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
pip install -r requirements.txt
python spotify_exporter/main.py
```

Sous certaines distributions, Qt peut nécessiter les bibliothèques système XCB/Wayland habituelles.

## Export CSV

Clique sur « Récupérer toutes les playlists », puis sur « Exporter en CSV… ».

Le fichier est écrit en UTF-8 avec BOM et utilise `;` comme séparateur. Les colonnes de base sont dans l'ordre demandé.

## Notes

- Le port `8888` doit être libre. Si tu modifies l'URI, la même adresse doit être ajoutée dans le tableau de bord Spotify.
- Les limites et autorisations de l'API Spotify peuvent évoluer. En cas d'erreur 403, vérifie les paramètres et l'accès de ton application dans Spotify Developer.
- Les morceaux indisponibles ou supprimés peuvent apparaître avec des champs vides ou ne pas être renvoyés par Spotify.
