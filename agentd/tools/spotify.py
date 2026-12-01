"""Local Spotify Web API integration using OAuth Authorization Code + PKCE.

No client secret is stored. The user's Spotify app Client ID lives in
<data_dir>/spotify_client_id.txt and OAuth tokens live in spotify_tokens.json.
"""

import base64
import hashlib
import json
import os
import re
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .registry import tool

_REDIRECT_URI = "http://127.0.0.1:8765/callback"
_SCOPES = "user-read-playback-state user-modify-playback-state playlist-read-private playlist-read-collaborative"
_API = "https://api.spotify.com/v1"
_ACCOUNTS = "https://accounts.spotify.com"


class SpotifyError(RuntimeError):
    pass


class SpotifyClient:
    def __init__(self, data_dir: Path):
        self._data_dir = Path(data_dir)
        self._data_dir.mkdir(parents=True, exist_ok=True)
        self._client_id_path = self._data_dir / "spotify_client_id.txt"
        self._token_path = self._data_dir / "spotify_tokens.json"
        self._auth_lock = threading.Lock()
        self._auth_server: ThreadingHTTPServer | None = None
        if not self._client_id_path.exists():
            self._client_id_path.write_text(
                "Paste your Spotify Developer Dashboard Client ID here.\n",
                encoding="utf-8",
            )

    def _client_id(self) -> str:
        try:
            value = self._client_id_path.read_text(encoding="utf-8").strip()
        except OSError as exc:
            raise SpotifyError(f"could not read {self._client_id_path.name}: {exc}") from exc
        if not value or value.startswith("Paste your"):
            raise SpotifyError(
                "Spotify isn't configured yet. Put your Spotify app Client ID in "
                f"{self._client_id_path}."
            )
        return value

    def connect(self) -> str:
        client_id = self._client_id()
        with self._auth_lock:
            if self._auth_server is not None:
                return "Spotify authorization is already waiting in your browser. Finish that login first."

            verifier = secrets.token_urlsafe(64)
            challenge = base64.urlsafe_b64encode(
                hashlib.sha256(verifier.encode("ascii")).digest()
            ).decode("ascii").rstrip("=")
            state = secrets.token_urlsafe(24)
            params = {
                "client_id": client_id,
                "response_type": "code",
                "redirect_uri": _REDIRECT_URI,
                "scope": _SCOPES,
                "state": state,
                "code_challenge_method": "S256",
                "code_challenge": challenge,
            }
            auth_url = _ACCOUNTS + "/authorize?" + urllib.parse.urlencode(params)
            owner = self

            class CallbackHandler(BaseHTTPRequestHandler):
                def do_GET(self):  # noqa: N802 - BaseHTTPRequestHandler API
                    parsed = urllib.parse.urlparse(self.path)
                    query = urllib.parse.parse_qs(parsed.query)
                    if parsed.path != "/callback":
                        self._reply(404, "Not found.")
                        return
                    if query.get("state", [""])[0] != state:
                        self._reply(400, "Spotify authorization state did not match. You can close this tab.")
                        return
                    if query.get("error"):
                        self._reply(400, "Spotify authorization was declined. You can close this tab.")
                        owner._stop_auth_server()
                        return
                    code = query.get("code", [""])[0]
                    if not code:
                        self._reply(400, "Spotify did not return an authorization code. You can close this tab.")
                        owner._stop_auth_server()
                        return
                    try:
                        owner._exchange_code(code, verifier, client_id)
                        self._reply(200, "Friday is now connected to Spotify. You can close this tab and return to Friday.")
                    except Exception as exc:  # report a concise failure in the browser
                        self._reply(500, f"Spotify connection failed: {exc}")
                    finally:
                        owner._stop_auth_server()

                def _reply(self, status: int, message: str):
                    body = (
                        "<!doctype html><html><head><meta charset='utf-8'>"
                        "<title>Friday / Spotify</title></head><body style='font:16px sans-serif;"
                        "max-width:620px;margin:12vh auto;padding:24px'>"
                        f"<h2>{message}</h2><p>You may close this tab.</p></body></html>"
                    ).encode("utf-8")
                    self.send_response(status)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)

                def log_message(self, _format, *args):
                    return

            try:
                server = ThreadingHTTPServer(("127.0.0.1", 8765), CallbackHandler)
            except OSError as exc:
                raise SpotifyError(
                    "could not open the local Spotify callback on 127.0.0.1:8765; "
                    "another program may already be using that port"
                ) from exc
            self._auth_server = server
            threading.Thread(target=server.serve_forever, name="spotify-oauth-callback", daemon=True).start()

        if not webbrowser.open(auth_url):
            return "I started Spotify authorization, but couldn't open your browser. Open this URL manually: " + auth_url
        return "I opened Spotify authorization in your browser. Approve Friday's access; then come back and say 'Spotify status'."

    def _stop_auth_server(self) -> None:
        server = self._auth_server
        self._auth_server = None
        if server is not None:
            threading.Thread(target=server.shutdown, daemon=True).start()
            threading.Thread(target=server.server_close, daemon=True).start()

    def _token_request(self, values: dict) -> dict:
        request = urllib.request.Request(
            _ACCOUNTS + "/api/token",
            data=urllib.parse.urlencode(values).encode("utf-8"),
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=20) as response:
                return json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")[:500]
            raise SpotifyError(f"Spotify token request failed ({exc.code}): {detail}") from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise SpotifyError(f"could not reach Spotify accounts service: {exc}") from exc

    def _exchange_code(self, code: str, verifier: str, client_id: str) -> None:
        token = self._token_request({
            "client_id": client_id,
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": _REDIRECT_URI,
            "code_verifier": verifier,
        })
        token["expires_at"] = time.time() + int(token.get("expires_in", 3600))
        self._save_tokens(token)

    def _load_tokens(self) -> dict:
        try:
            value = json.loads(self._token_path.read_text(encoding="utf-8"))
            return value if isinstance(value, dict) else {}
        except (OSError, ValueError, TypeError):
            return {}

    def _save_tokens(self, tokens: dict) -> None:
        tmp = self._token_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(tokens, indent=2), encoding="utf-8")
        tmp.replace(self._token_path)

    def _refresh(self, tokens: dict) -> dict:
        refresh_token = tokens.get("refresh_token")
        if not refresh_token:
            raise SpotifyError("Spotify isn't connected. Say 'connect Spotify' first.")
        refreshed = self._token_request({
            "client_id": self._client_id(),
            "grant_type": "refresh_token",
            "refresh_token": refresh_token,
        })
        tokens.update(refreshed)
        tokens["refresh_token"] = refreshed.get("refresh_token", refresh_token)
        tokens["expires_at"] = time.time() + int(refreshed.get("expires_in", 3600))
        self._save_tokens(tokens)
        return tokens

    def _access_token(self, force_refresh: bool = False) -> str:
        tokens = self._load_tokens()
        if not tokens.get("access_token") or not tokens.get("refresh_token"):
            raise SpotifyError("Spotify isn't connected yet. Say 'connect Spotify' to authorize Friday.")
        if force_refresh or float(tokens.get("expires_at", 0)) <= time.time() + 60:
            tokens = self._refresh(tokens)
        return str(tokens["access_token"])

    def _api(self, method: str, path: str, body: dict | None = None, retry: bool = True):
        token = self._access_token()
        url = path if path.startswith("https://") else _API + path
        data = json.dumps(body).encode("utf-8") if body is not None else None
        headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
        if data is not None:
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(request, timeout=20) as response:
                raw = response.read()
                return json.loads(raw.decode("utf-8")) if raw else {}
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")[:600]
            if exc.code == 401 and retry:
                self._refresh(self._load_tokens())
                return self._api(method, path, body, retry=False)
            if exc.code == 403:
                raise SpotifyError(
                    "Spotify rejected that playback request. Playback control requires Spotify Premium "
                    "and an available Spotify device. " + detail
                ) from exc
            if exc.code == 404:
                raise SpotifyError("Spotify couldn't find an active playback device. Open Spotify on the device you want to use, then try again.") from exc
            if exc.code == 429:
                raise SpotifyError("Spotify is rate-limiting requests. Wait a moment and try again.") from exc
            raise SpotifyError(f"Spotify API request failed ({exc.code}): {detail}") from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise SpotifyError(f"could not reach Spotify: {exc}") from exc

    @staticmethod
    def _normalise_name(value: str) -> str:
        return re.sub(r"[^a-z0-9]", "", value.casefold())

    @staticmethod
    def _playlist_uri(value: str) -> str | None:
        value = value.strip()
        if re.fullmatch(r"spotify:playlist:[A-Za-z0-9]+", value):
            return value
        match = re.search(r"open\.spotify\.com/playlist/([A-Za-z0-9]+)", value)
        if match:
            return "spotify:playlist:" + match.group(1)
        return None

    def _find_playlist(self, query: str) -> tuple[str, str]:
        direct_uri = self._playlist_uri(query)
        if direct_uri:
            return direct_uri, query

        wanted = self._normalise_name(query)
        # Prefer an exact match in the user's own playlists, including private ones.
        try:
            page = self._api("GET", "/me/playlists?limit=50")
            pages = 0
            while page and pages < 10:
                for item in page.get("items", []):
                    if item and self._normalise_name(item.get("name", "")) == wanted and item.get("uri"):
                        return item["uri"], item.get("name", query)
                next_url = page.get("next")
                if not next_url:
                    break
                page = self._api("GET", next_url)
                pages += 1
        except SpotifyError:
            # Search can still find public playlists if private-library access is unavailable.
            pass

        params = urllib.parse.urlencode({"q": query, "type": "playlist", "limit": 10})
        results = self._api("GET", "/search?" + params)
        items = (results.get("playlists") or {}).get("items") or []
        items = [item for item in items if item and item.get("uri")]
        if not items:
            raise SpotifyError(f"I couldn't find a Spotify playlist matching '{query}'. Try its exact name or paste its Spotify link into the task instructions.")
        exact = [item for item in items if self._normalise_name(item.get("name", "")) == wanted]
        chosen = exact[0] if exact else items[0]
        owner = (chosen.get("owner") or {}).get("display_name")
        label = chosen.get("name", query) + (f" by {owner}" if owner else "")
        return chosen["uri"], label

    def _require_device(self) -> str:
        result = self._api("GET", "/me/player/devices")
        devices = result.get("devices", []) if isinstance(result, dict) else []
        if not devices:
            # Starting the desktop client makes it available as a Spotify Connect device.
            try:
                os.startfile("spotify:")
            except (AttributeError, OSError):
                webbrowser.open("https://open.spotify.com/")
            for _ in range(10):
                time.sleep(1)
                result = self._api("GET", "/me/player/devices")
                devices = result.get("devices", []) if isinstance(result, dict) else []
                if devices:
                    break
        if not devices:
            raise SpotifyError("No Spotify playback device became available. Open Spotify on your PC, sign in, and try again.")
        active = next((device for device in devices if device.get("is_active")), None)
        if active:
            return str(active.get("id", ""))
        if len(devices) == 1:
            return str(devices[0].get("id", ""))
        names = ", ".join(device.get("name", "Spotify device") for device in devices[:5])
        raise SpotifyError(f"There isn't an active Spotify device. Choose one in Spotify first. Available: {names}.")

    def play_playlist(self, query: str) -> str:
        query = query.strip()
        if not query:
            raise SpotifyError("Tell me the playlist name or give me its Spotify link.")
        uri, label = self._find_playlist(query)
        device_id = self._require_device()
        path = "/me/player/play"
        if device_id:
            path += "?" + urllib.parse.urlencode({"device_id": device_id})
        self._api("PUT", path, {"context_uri": uri})
        return f"Playing {label}."

    def pause(self) -> str:
        self._api("PUT", "/me/player/pause")
        return "Spotify playback paused."

    def resume(self) -> str:
        self._api("PUT", "/me/player/play", {})
        return "Spotify playback resumed."

    def next(self) -> str:
        self._api("POST", "/me/player/next")
        return "Skipped to the next track."

    def previous(self) -> str:
        self._api("POST", "/me/player/previous")
        return "Went back to the previous track."

    def set_volume(self, volume_percent: int) -> str:
        value = max(0, min(100, int(volume_percent)))
        self._api("PUT", "/me/player/volume?" + urllib.parse.urlencode({"volume_percent": value}))
        return f"Spotify volume set to {value} percent."

    def status(self) -> str:
        try:
            player = self._api("GET", "/me/player")
        except SpotifyError as exc:
            return str(exc)
        if not player:
            return "Spotify is connected, but nothing is currently playing."
        item = player.get("item") or {}
        name = item.get("name") or "an unknown track"
        artists = ", ".join(a.get("name", "") for a in item.get("artists", []) if a.get("name"))
        device = (player.get("device") or {}).get("name", "your Spotify device")
        state = "playing" if player.get("is_playing") else "paused"
        return f"Spotify is {state}: {name}" + (f" by {artists}" if artists else "") + f" on {device}."


_client: SpotifyClient | None = None


def install(data_dir: Path) -> SpotifyClient:
    global _client
    _client = SpotifyClient(data_dir)
    return _client


def _get_client() -> SpotifyClient:
    if _client is None:
        raise SpotifyError("Spotify integration hasn't been initialized by Friday yet.")
    return _client


def connect() -> str:
    try:
        return _get_client().connect()
    except SpotifyError as exc:
        return str(exc)


def status() -> str:
    try:
        return _get_client().status()
    except SpotifyError as exc:
        return str(exc)


@tool("Play a Spotify playlist by its name or Spotify playlist URL. Requires Spotify to be connected and a playback device to be available.")
def spotify_play_playlist(query: str) -> str:
    return _get_client().play_playlist(query)


@tool("Pause playback on the user's Spotify account.")
def spotify_pause() -> str:
    return _get_client().pause()


@tool("Resume the current Spotify playback.")
def spotify_resume() -> str:
    return _get_client().resume()


@tool("Skip to the next Spotify track.")
def spotify_next() -> str:
    return _get_client().next()


@tool("Go back to the previous Spotify track.")
def spotify_previous() -> str:
    return _get_client().previous()


@tool("Set Spotify playback volume to a percentage from 0 to 100.")
def spotify_set_volume(volume_percent: int) -> str:
    if not 0 <= int(volume_percent) <= 100:
        return "error: volume must be between 0 and 100"
    return _get_client().set_volume(volume_percent)


@tool("Report the current Spotify playback status.")
def spotify_status() -> str:
    return _get_client().status()
