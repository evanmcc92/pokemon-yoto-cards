"""Uploads finished tracks to the card's Yoto "Make Your Own" playlist (make_audio.py --yoto / --yoto-only).

The playlist is the one in your Yoto library titled exactly like the card's title, created with the first upload
if there isn't one. Each track replaces its own slot (track 4 -> slot 4) and the playlist is saved after every
track. Only the login is kept on this computer, in .yoto_token.json. API docs: https://yoto.dev"""
import base64, hashlib, http.server, json, os, queue, secrets, threading, time, urllib.error, urllib.parse, urllib.request
import webbrowser

import env

TOKEN_PATH = os.path.join(env.HERE, ".yoto_token.json")
AUTH = "https://login.yotoplay.com"
API = "https://api.yotoplay.com"
SCOPE = "offline_access user:content:view user:content:manage"
CALLBACK = "http://127.0.0.1:8787/callback"   # must be registered on your client at dashboard.yoto.dev
DEFAULT_ICON = "yoto:#aUm9i3ex3qqAMYBv-i-O-pYMKuMJGICtR3Vhf289u2Q"   # Yoto's own default; the API wants an icon
TRANSCODE_WAIT = 300   # seconds to wait for Yoto to finish converting one track


class YotoError(Exception):
    def __init__(self, message, status=None):
        super().__init__(message)
        self.status = status


def _http(method, url, data=None, headers=None, form=False, timeout=60):
    headers = dict(headers or {})
    body = data
    if form:
        body = urllib.parse.urlencode(data).encode()
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    elif isinstance(data, dict):
        body = json.dumps(data).encode()
        headers["Content-Type"] = "application/json"
    try:
        with urllib.request.urlopen(urllib.request.Request(url, body, headers, method=method), timeout=timeout) as r:
            raw = r.read()
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            payload = json.loads(raw)
        except ValueError:
            payload = {}
        # login errors: {"error": "access_denied", "error_description": ...}; API errors: {"error": {"message": ...}}
        err = payload.get("error")
        msg = err.get("message") if isinstance(err, dict) else " - ".join(filter(None, [err, payload.get("error_description")]))
        raise YotoError("%s %s -> HTTP %d: %s" % (method, url.split("?")[0], e.code, msg or raw[:200].decode("utf-8", "replace")),
                        status=e.code)
    except urllib.error.URLError as e:
        raise YotoError("%s %s -> %s" % (method, url.split("?")[0], e.reason))
    return json.loads(raw) if raw else {}


# ---------------------------------------------------------------- login
class Client:
    def __init__(self, client_id, client_secret=None):
        self.client_id, self.client_secret = client_id, client_secret
        self.token = None

    def login(self):
        """Refresh the saved login, or log in through the browser if there isn't one (or it has expired)."""
        if os.path.exists(TOKEN_PATH):
            try:
                self._refresh(json.load(open(TOKEN_PATH, encoding="utf-8"))["refresh_token"])
                return
            except YotoError as e:
                if e.status not in (400, 401, 403):
                    raise
                print("Your saved Yoto login has expired; logging in again.")
        self._browser_login()

    def _token_request(self, **fields):
        fields["client_id"] = self.client_id
        if self.client_secret:   # Confidential clients only
            fields["client_secret"] = self.client_secret
        resp = _http("POST", AUTH + "/oauth/token", form=True, data=fields)
        self.token = {"access_token": resp["access_token"],
                      # refresh tokens are single-use, so the newest one must always be saved
                      "refresh_token": resp.get("refresh_token") or fields.get("refresh_token"),
                      "expires_at": time.time() + int(resp.get("expires_in", 3600))}
        fd = os.open(TOKEN_PATH, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(self.token, f)

    def _refresh(self, refresh_token):
        self._token_request(grant_type="refresh_token", refresh_token=refresh_token)

    def _browser_login(self):
        """You approve in the browser, which sends a code back to CALLBACK; the code is then swapped for a login
        (PKCE: the verifier proves it's the same script asking)."""
        verifier = secrets.token_urlsafe(64)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
        state = secrets.token_urlsafe(16)
        url = AUTH + "/authorize?" + urllib.parse.urlencode({
            "audience": API, "scope": SCOPE, "response_type": "code", "client_id": self.client_id,
            "code_challenge": challenge, "code_challenge_method": "S256", "redirect_uri": CALLBACK, "state": state})
        reply = {}

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
                if q.get("state", [None])[0] == state:   # ignore anything that isn't Yoto's answer (like a favicon)
                    reply.update({k: v[0] for k, v in q.items()})
                self.send_response(200)
                self.send_header("Content-Type", "text/plain; charset=utf-8")
                self.end_headers()
                self.wfile.write(b"Done. You can close this tab and go back to the terminal.")

            def log_message(self, *args):
                pass

        cb = urllib.parse.urlparse(CALLBACK)
        server = http.server.HTTPServer((cb.hostname, cb.port), Handler)
        server.timeout = 5
        print("\nLog in to Yoto in your browser to let this script upload (once). If it doesn't open, go to:\n  %s\n" % url)
        webbrowser.open(url)
        deadline = time.time() + 300
        while not reply and time.time() < deadline:
            server.handle_request()
        server.server_close()
        if "code" not in reply:
            raise YotoError("Yoto login didn't finish" + (": " + reply.get("error_description", reply["error"]) if "error" in reply else ""))
        try:
            self._token_request(grant_type="authorization_code", code=reply["code"], code_verifier=verifier, redirect_uri=CALLBACK)
        except YotoError as e:
            if e.status == 401 and not self.client_secret:
                raise YotoError("Yoto refused the client ID. A Confidential client also needs YOTO_CLIENT_SECRET in .env. (%s)" % e)
            raise
        print("Logged in to Yoto.")

    def api(self, method, path, data=None):
        if self.token["expires_at"] - time.time() < 120:
            self._refresh(self.token["refresh_token"])
        return _http(method, API + path, data=data, headers={"Authorization": "Bearer " + self.token["access_token"]})


# ---------------------------------------------------------------- playlist
def upload_audio(client, path):
    """Upload one MP3 and wait for Yoto to convert it. Returns Yoto's transcode info."""
    data = open(path, "rb").read()
    up = client.api("GET", "/media/transcode/audio/uploadUrl?" + urllib.parse.urlencode(
        {"sha256": hashlib.sha256(data).hexdigest(), "filename": os.path.basename(path)}))["upload"]
    if up.get("uploadUrl"):   # no URL means Yoto already has this exact file
        _http("PUT", up["uploadUrl"], data=data, headers={"Content-Type": "audio/mpeg"}, timeout=600)
    deadline = time.time() + TRANSCODE_WAIT
    while time.time() < deadline:
        t = client.api("GET", "/media/upload/%s/transcoded?loudnorm=false" % up["uploadId"])["transcode"]
        if t.get("transcodedSha256"):
            return t
        time.sleep(2)
    raise YotoError("Yoto didn't finish converting it within %d minutes" % (TRANSCODE_WAIT // 60))


def make_chapter(num, title, t):
    key, label = "%02d" % num, str(num)
    info = t.get("transcodedInfo", {})
    track = {"key": key, "title": title, "trackUrl": "yoto:#" + t["transcodedSha256"], "type": "audio",
             "overlayLabel": label, "duration": info.get("duration"), "fileSize": info.get("fileSize"),
             "channels": info.get("channels"), "format": info.get("format"), "display": {"icon16x16": DEFAULT_ICON}}
    return {"key": key, "title": title, "overlayLabel": label, "tracks": [track], "display": {"icon16x16": DEFAULT_ICON}}


class Playlist:
    def __init__(self, client, title):
        self.client, self.title = client, title
        hits = [c for c in client.api("GET", "/content/mine")["cards"] if c.get("title") == title and not c.get("deleted")]
        if len(hits) > 1:
            raise YotoError("More than one Yoto playlist is called %r. Delete or rename the extras in the Yoto app, "
                            "then try again." % title)
        # the list leaves out the tracks, so fetch the playlist itself
        card = client.api("GET", "/content/%s" % hits[0]["cardId"])["card"] if hits else {}
        self.card_id = card.get("cardId")
        # every save sends the whole playlist: keep what's already there (cover, settings), rewrite only the tracks
        self.content = dict(card.get("content", {}))
        self.metadata = dict(card.get("metadata", {}))
        self.chapters = {ch["key"]: ch for ch in self.content.pop("chapters", [])}

    def save_track(self, num, title, path):
        self.chapters["%02d" % num] = make_chapter(num, title, upload_audio(self.client, path))
        chapters = [self.chapters[k] for k in sorted(self.chapters)]
        tracks = [tr for ch in chapters for tr in ch["tracks"]]
        size = sum(tr.get("fileSize") or 0 for tr in tracks)
        media = {"duration": sum(tr.get("duration") or 0 for tr in tracks), "fileSize": size,
                 "readableFileSize": round(size / 1024 / 1024, 1)}
        body = {"title": self.title, "content": dict(self.content, chapters=chapters), "metadata": dict(self.metadata, media=media)}
        if self.card_id:   # without it Yoto makes a new playlist
            body["cardId"] = self.card_id
        self.card_id = self.client.api("POST", "/content", body)["card"]["cardId"]


class Uploader:
    """Logs in and finds the playlist straight away, then uploads tracks one at a time in the background.
    One at a time because each save sends the whole playlist: two at once could undo each other's track."""

    def __init__(self, card_title):
        client_id = env.get("YOTO_CLIENT_ID")
        if not client_id:
            raise SystemExit("--yoto needs YOTO_CLIENT_ID in .env (see README, Uploading to Yoto).")
        try:
            client = Client(client_id, env.get("YOTO_CLIENT_SECRET"))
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
        for num, title, path in iter(self.queue.get, None):
            try:
                self.playlist.save_track(num, title, path)
                self.done.append(num)
                print("  Yoto: track %d uploaded" % num)
            except Exception as e:   # one bad upload shouldn't stop the rest
                self.failed[num] = str(e)
                print("  Yoto: track %d FAILED: %s" % (num, e))

    def finish(self):
        if not self.queue.empty():
            print("Waiting for the last Yoto uploads...")
        self.queue.put(None)
        self.thread.join()
