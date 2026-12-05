"""Uploads finished tracks to a Yoto "Make Your Own" playlist (make_audio.py --yoto / --yoto-only).

The playlist is found by name: the one in your Yoto library titled exactly like the card's title in card.json.
None yet -> it's created with the first upload. Each finished track replaces its own slot (track 4 -> slot 4)
and the playlist is saved after every track, so it fills in as the build goes. Nothing is stored locally
except the login token (.yoto_token.json, not in git). Uses the Yoto API (yoto.dev); no extra packages."""
import base64, hashlib, http.server, json, os, queue, secrets, threading, time, urllib.error, urllib.parse, urllib.request
import webbrowser

import env

TOKEN_PATH = os.path.join(env.HERE, ".yoto_token.json")
AUTH = "https://login.yotoplay.com"
API = "https://api.yotoplay.com"
SCOPE = "offline_access user:content:view user:content:manage"
CALLBACK = "http://127.0.0.1:8787/callback"   # must be registered on your client at dashboard.yoto.dev
DEFAULT_ICON = "yoto:#aUm9i3ex3qqAMYBv-i-O-pYMKuMJGICtR3Vhf289u2Q"   # Yoto's default track icon
TRANSCODE_WAIT = 300   # seconds to wait for Yoto to finish converting one track
TRANSCODE_POLL = 2


class YotoError(Exception):
    def __init__(self, message, status=None, code=None):
        super().__init__(message)
        self.status, self.code = status, code


def _http(method, url, data=None, headers=None, form=False, timeout=60):
    headers = dict(headers or {})
    body = None
    if isinstance(data, bytes):
        body = data
    elif form:
        body = urllib.parse.urlencode(data).encode()
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    elif data is not None:
        body = json.dumps(data).encode()
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read()
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            payload = json.loads(raw)
        except ValueError:
            payload = {}
        err = payload.get("error")
        # login errors look like {"error": "access_denied", "error_description": ...}, API errors like {"error": {"code", "message"}}
        if isinstance(err, dict):
            code, msg = err.get("code"), err.get("message") or err.get("code")
        else:
            code, msg = err, " - ".join(filter(None, [err, payload.get("error_description")]))
        raise YotoError("%s %s -> HTTP %d: %s" % (method, url.split("?")[0], e.code, msg or raw[:200].decode("utf-8", "replace")),
                        status=e.code, code=code)
    except urllib.error.URLError as e:
        raise YotoError("%s %s -> %s" % (method, url.split("?")[0], e.reason))
    try:
        return json.loads(raw) if raw else {}
    except ValueError:
        return {}


# ---------------------------------------------------------------- login
class Client:
    def __init__(self, client_id, client_secret=None):
        self.client_id, self.client_secret = client_id, client_secret
        self.token = None
        self.lock = threading.Lock()

    def login(self):
        """Use the saved login if there is one; otherwise ask you to approve this script in a browser (once)."""
        saved = None
        if os.path.exists(TOKEN_PATH):
            try:
                saved = json.load(open(TOKEN_PATH, encoding="utf-8"))
            except ValueError:
                pass
        if saved and saved.get("refresh_token"):
            try:
                self._refresh(saved["refresh_token"])
                return
            except YotoError as e:
                if e.status not in (400, 401, 403):
                    raise
                print("Your saved Yoto login has expired; logging in again.")
        self._browser_login()

    def _save(self, resp, old_refresh=None):
        self.token = {"access_token": resp["access_token"],
                      # refresh tokens are single-use: always keep the newest one
                      "refresh_token": resp.get("refresh_token") or old_refresh,
                      "expires_at": time.time() + int(resp.get("expires_in", 3600))}
        fd = os.open(TOKEN_PATH, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(self.token, f)

    def _refresh(self, refresh_token):
        self._save(self._token_request(grant_type="refresh_token", refresh_token=refresh_token), refresh_token)

    def _token_request(self, **fields):
        fields["client_id"] = self.client_id
        if self.client_secret:   # only Confidential clients have one
            fields["client_secret"] = self.client_secret
        return _http("POST", AUTH + "/oauth/token", form=True, data=fields)

    def _browser_login(self):
        """Yoto's login for scripts: you approve in the browser, which hands a code back to CALLBACK on this computer."""
        verifier = secrets.token_urlsafe(64)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
        state = secrets.token_urlsafe(16)
        url = AUTH + "/authorize?" + urllib.parse.urlencode({
            "audience": API, "scope": SCOPE, "response_type": "code", "client_id": self.client_id,
            "code_challenge": challenge, "code_challenge_method": "S256", "redirect_uri": CALLBACK, "state": state})
        got = {}

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
                if q.get("state", [None])[0] == state:
                    got.update({k: v[0] for k, v in q.items()})
                self.send_response(200)
                self.send_header("Content-Type", "text/plain; charset=utf-8")
                self.end_headers()
                self.wfile.write(b"Done. You can close this tab and go back to the terminal.")

            def log_message(self, *args):
                pass

        parsed = urllib.parse.urlparse(CALLBACK)
        server = http.server.HTTPServer((parsed.hostname, parsed.port), Handler)
        server.timeout = 5
        print("\nLog in to Yoto in your browser to let this script upload (once). If it doesn't open, go to:\n  %s\n" % url)
        webbrowser.open(url)
        deadline = time.time() + 300
        while not got and time.time() < deadline:   # wait for the browser to come back with the code
            server.handle_request()
        server.server_close()
        if "code" not in got:
            raise YotoError("Yoto login didn't finish%s" % (": " + got.get("error_description", got["error"]) if "error" in got else ""))
        try:
            resp = self._token_request(grant_type="authorization_code", code_verifier=verifier,
                                       code=got["code"], redirect_uri=CALLBACK)
        except YotoError as e:
            if e.status == 401:
                raise YotoError("Yoto refused the client ID%s. A Confidential client needs YOTO_CLIENT_SECRET in .env "
                                "as well. (%s)" % (" and secret" if self.client_secret else "", e))
            raise
        self._save(resp)
        print("Logged in to Yoto.")

    def access_token(self):
        with self.lock:
            if self.token["expires_at"] - time.time() < 120:
                self._refresh(self.token["refresh_token"])
            return self.token["access_token"]

    def api(self, method, path, data=None, timeout=60):
        return _http(method, API + path, data=data, timeout=timeout,
                     headers={"Authorization": "Bearer " + self.access_token(), "Accept": "application/json"})


# ---------------------------------------------------------------- playlists and uploads
def find_playlist(client, title):
    """The one playlist of yours called exactly `title` (with its tracks), or None. Stops if there's more than one."""
    cards = client.api("GET", "/content/mine").get("cards", [])
    hits = [c for c in cards if c.get("title") == title and not c.get("deleted")]
    if len(hits) > 1:
        raise YotoError("More than one Yoto playlist is called %r. Delete or rename the extras in the Yoto app, "
                        "then try again." % title)
    if not hits:
        return None
    return client.api("GET", "/content/%s" % urllib.parse.quote(hits[0]["cardId"]))["card"]


def upload_audio(client, path):
    """Upload one MP3 and wait for Yoto to convert it. Returns Yoto's transcode info (transcodedSha256, transcodedInfo)."""
    data = open(path, "rb").read()
    sha = hashlib.sha256(data).hexdigest()
    up = client.api("GET", "/media/transcode/audio/uploadUrl?" + urllib.parse.urlencode(
        {"sha256": sha, "filename": os.path.basename(path)}))["upload"]
    if up.get("uploadUrl"):   # no URL means Yoto already has this exact file
        _http("PUT", up["uploadUrl"], data=data, headers={"Content-Type": "audio/mpeg"}, timeout=600)
    deadline = time.time() + TRANSCODE_WAIT
    while time.time() < deadline:
        resp = client.api("GET", "/media/upload/%s/transcoded?loudnorm=false" % urllib.parse.quote(up["uploadId"]))
        t = resp.get("transcode") or resp.get("data", {}).get("transcode") or {}
        if t.get("transcodedSha256"):
            return t
        time.sleep(TRANSCODE_POLL)
    raise YotoError("Yoto didn't finish converting it within %d minutes" % (TRANSCODE_WAIT // 60))


def make_chapter(num, title, t):
    key, label = "%02d" % num, str(num)
    info = t.get("transcodedInfo", {})
    track = {"key": key, "title": title, "trackUrl": "yoto:#" + t["transcodedSha256"], "type": "audio",
             "overlayLabel": label, "duration": info.get("duration"), "fileSize": info.get("fileSize"),
             "channels": info.get("channels"), "format": info.get("format"), "display": {"icon16x16": DEFAULT_ICON}}
    return {"key": key, "title": title, "overlayLabel": label, "tracks": [track], "display": {"icon16x16": DEFAULT_ICON}}


class Playlist:
    """The card's Yoto playlist. Each saved track replaces its own slot; every other slot is kept."""

    def __init__(self, client, title):
        self.client, self.title = client, title
        card = find_playlist(client, title)
        self.card_id = card and card["cardId"]
        # keep whatever else the playlist has (cover, settings), only chapters and their totals are rewritten
        self.content = dict(card.get("content") or {}) if card else {}
        self.metadata = dict(card.get("metadata") or {}) if card else {}
        self.chapters = {ch.get("key"): ch for ch in self.content.pop("chapters", None) or []}

    def save_track(self, num, title, path):
        t = upload_audio(self.client, path)
        self.chapters["%02d" % num] = make_chapter(num, title, t)
        chapters = [self.chapters[k] for k in sorted(self.chapters, key=lambda k: (len(k or ""), k or ""))]
        tracks = [tr for ch in chapters for tr in ch.get("tracks", [])]
        size = sum(tr.get("fileSize") or 0 for tr in tracks)
        media = dict(self.metadata.get("media") or {})
        media.update(duration=sum(tr.get("duration") or 0 for tr in tracks), fileSize=size,
                     readableFileSize=round(size / 1024 / 1024, 1))
        body = {"title": self.title, "content": dict(self.content, chapters=chapters),
                "metadata": dict(self.metadata, media=media)}
        if self.card_id:
            body["cardId"] = self.card_id
        self.card_id = self.client.api("POST", "/content", body)["card"]["cardId"]


class Uploader:
    """Uploads tracks one at a time in the background while the build carries on."""

    def __init__(self, card_title):
        client_id = env.get("YOTO_CLIENT_ID")
        if not client_id:
            raise SystemExit("--yoto needs YOTO_CLIENT_ID in .env. Make a free public client at "
                             "https://dashboard.yoto.dev/ and copy its client ID (see README, Uploading to Yoto).")
        client = Client(client_id, env.get("YOTO_CLIENT_SECRET"))
        try:
            client.login()
            self.playlist = Playlist(client, card_title)
        except YotoError as e:
            raise SystemExit("Yoto: %s" % e)
        print("Yoto: %s playlist %r" % ("updating" if self.playlist.card_id else "will create", card_title))
        self.done, self.failed = [], {}
        self.queue = queue.Queue()
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def add(self, num, title, path):
        self.queue.put((num, title, path))

    def _run(self):
        while True:
            item = self.queue.get()
            if item is None:
                return
            num, title, path = item
            try:
                self.playlist.save_track(num, title, path)
                self.done.append(num)
                print("  Yoto: track %d uploaded" % num)
            except Exception as e:   # one bad upload shouldn't stop the rest
                self.failed[num] = str(e)
                print("  Yoto: track %d FAILED: %s" % (num, e))

    def finish(self):
        """Wait for the uploads still queued."""
        if self.thread.is_alive():
            if not self.queue.empty():
                print("Waiting for the last Yoto uploads...")
            self.queue.put(None)
            self.thread.join()
