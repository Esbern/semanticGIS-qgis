"""The user's own keys for services that need one, added to each request as it is sent.

Each access profile (Data/Access Profiles on the site) names the hosts that need a key and the
query parameter it travels as. Keys are never written into layer sources: a QGIS request
preprocessor adds `<param>=<key>` to every request to a matching host. A saved or shared project
therefore contains no keys, and whoever opens it uses their own.

Keys are kept in the QGIS settings of the user profile, or, when chosen in Settings, encrypted in
the QGIS authentication database (unlocked with the QGIS master password). They stay in QGIS; Settings ›
Keys › Export for scripts shows them as .env lines to copy into a project.

Beside each key (not secret, always in the QGIS settings): when it expires, if it does, and how its last
test or use went, so that Settings › Keys can show it and the panel can warn before and after it stops working.
"""
import datetime

from qgis.core import QgsApplication, QgsBlockingNetworkRequest, QgsNetworkAccessManager, QgsSettings
from qgis.PyQt.QtCore import QUrl, QUrlQuery
from qgis.PyQt.QtNetwork import QNetworkRequest

from .catalogue import BUILTIN_PROFILES, AccessProfile
from .catalogue_v2 import SHARE

KEY_PREFIX = "semanticgis/keys/"
KEY_IDS = "semanticgis/key_ids"            # profiles with a stored key (the encrypted store cannot list)
ENCRYPTED = "semanticgis/keys_encrypted"
EXPIRES = "semanticgis/key_expires/"     # <profile id> -> ISO date
STATUS = "semanticgis/key_status/"       # <profile id> -> "<state>|<ISO date>"
NO_KEY = b"X-SemanticGIS-No-Key"         # a request that must go without the user's key (the key test's comparison)
WARN_DAYS = 2                            # warn this many days before a key expires
STATES = {"ok": "works", "wrong": "wrong key (refused, 401)", "refused": "not allowed for this service (403)",
          "failed": "could not be tested (no answer)", "untested": "not tested (the provider gives no way to test a key)"}
LEGACY_SETTINGS = {"dataforsyningen": "semanticgis/dataforsyningen_token", "datafordeler": "semanticgis/datafordeler_api_key"}


# The data share: a link and a password instead of a key in the URL (no hosts, so nothing is added to requests).
SHARE_PROFILES = {
    SHARE + "-link": AccessProfile(SHARE + "-link", "RUC data share: link", "", [], page="/Access Profiles/ruc-data-share", env="RUC_SHAR"),
    SHARE: AccessProfile(SHARE, "RUC data share: password", "", [], page="/Access Profiles/ruc-data-share", env="RUC_SHAR_TOKEN"),
}


class KeyStore:
    def __init__(self):
        self.profiles = {**BUILTIN_PROFILES, **SHARE_PROFILES}
        self._keys = {}
        self.loaded = False
        self._preprocessor = None
        self._warn = None
        self._warned = set()

    # -- profiles and keys ---------------------------------------------------------------

    def set_profiles(self, profiles):
        self.profiles = dict(BUILTIN_PROFILES)
        self.profiles.update(profiles or {})
        self.profiles.update(SHARE_PROFILES)

    @staticmethod
    def encrypted():
        return QgsSettings().value(ENCRYPTED, False, type=bool)

    def _stored_ids(self):
        return [i for i in (QgsSettings().value(KEY_IDS, "") or "").split(",") if i]

    def load(self, prompt=True):
        """Read the keys into memory. With the encrypted store this needs the master password: it is
        asked for only when `prompt` is true. Returns whether the keys are available."""
        settings = QgsSettings()
        for profile_id, legacy in LEGACY_SETTINGS.items():   # keys saved by plugin versions before 0.7
            value = settings.value(legacy, "")
            if value and not self.encrypted() and not settings.value(KEY_PREFIX + profile_id, ""):
                settings.setValue(KEY_PREFIX + profile_id, value)
                settings.setValue(KEY_IDS, ",".join(sorted(set(self._stored_ids()) | {profile_id})))
            if value:
                settings.remove(legacy)
        if self.encrypted():
            manager = QgsApplication.authManager()
            if manager.isDisabled():
                return False
            if not manager.masterPasswordIsSet() and (not prompt or not manager.setMasterPassword(True)):
                return False
            self._keys = {i: manager.authSetting(KEY_PREFIX + i, "", True) or "" for i in self._stored_ids()}
        else:
            self._keys = {i: settings.value(KEY_PREFIX + i, "") or "" for i in self._stored_ids()}
        self._keys = {i: k for i, k in self._keys.items() if k}
        self.loaded = True
        self._open_share()
        return True

    def save(self, keys, encrypted):
        """Store the keys (a dict profile id -> key; empty removes) in the chosen store."""
        settings = QgsSettings()
        manager = QgsApplication.authManager()
        if encrypted and not manager.masterPasswordIsSet() and not manager.setMasterPassword(True):
            raise RuntimeError("The QGIS master password is needed to store keys encrypted.")
        keys = {**self._keys, **{i: (k or "").strip() for i, k in keys.items()}}   # profiles not shown keep theirs
        for profile_id in set(self._stored_ids()) | set(keys):   # clear both stores, then write one
            settings.remove(KEY_PREFIX + profile_id)
            if manager.existsAuthSetting(KEY_PREFIX + profile_id):
                manager.removeAuthSetting(KEY_PREFIX + profile_id)
        kept = {i: k for i, k in keys.items() if k}
        for profile_id, key in kept.items():
            if encrypted:
                manager.storeAuthSetting(KEY_PREFIX + profile_id, key, True)
            else:
                settings.setValue(KEY_PREFIX + profile_id, key)
        settings.setValue(KEY_IDS, ",".join(sorted(kept)))
        settings.setValue(ENCRYPTED, bool(encrypted))
        self._keys = kept
        self.loaded = True
        self._warned.clear()      # a new key may be refused again: warn again
        self._open_share()

    def use(self, keys):
        """Use these keys (profile id -> key) in this session without storing them (scripts, tests)."""
        self._keys.update({i: k for i, k in keys.items() if k})
        self.loaded = True
        self._open_share()

    # The .env names of semanticGIS-code, for scripts and tests.
    ENV = {SHARE + "-link": "RUC_SHAR", SHARE: "RUC_SHAR_TOKEN", "datafordeler": "DATAFORDELER_API_KEY", "dataforsyningen": "DATAFORSYNINGEN_TOKEN", "carto": "CARTO_API_KEY"}

    def use_environment(self):
        import os

        self.use({i: os.environ.get(name, "") for i, name in self.ENV.items()})

    def _open_share(self):
        from .share import configure

        configure(self._keys.get(SHARE + "-link"), self._keys.get(SHARE))
        from .sources import configure_all, load_sources

        configure_all(load_sources(), self)         # the user's own sources: each login for its own address

    def key(self, profile_id):
        return self._keys.get(profile_id, "")

    def has_key(self, profile_id):
        if profile_id == SHARE:                  # usable only with both
            from .share import base_path

            return bool(self._keys.get(SHARE) and base_path(self._keys.get(SHARE + "-link")))
        return bool(self._keys.get(profile_id))

    # -- expiry, tests and export (Settings › Keys) ----------------------------------------

    @staticmethod
    def expires(profile_id):
        value = QgsSettings().value(EXPIRES + profile_id, "")
        try:
            return datetime.date.fromisoformat(value) if value else None
        except (TypeError, ValueError):
            return None

    @staticmethod
    def set_expires(profile_id, day):
        if day:
            QgsSettings().setValue(EXPIRES + profile_id, day.isoformat())
        else:
            QgsSettings().remove(EXPIRES + profile_id)

    @staticmethod
    def status(profile_id):
        """(state, date) of the key's last test or refusal, or (None, None)."""
        state, _, day = (QgsSettings().value(STATUS + profile_id, "") or "").partition("|")
        return (state or None), (day or None)

    @staticmethod
    def set_status(profile_id, state):
        if state:
            QgsSettings().setValue(STATUS + profile_id, f"{state}|{datetime.date.today().isoformat()}")
        else:
            QgsSettings().remove(STATUS + profile_id)

    @staticmethod
    def test(profile, key, timeout=20):
        """Try `key` on the profile's test address: ok (200), wrong (401), refused (403), failed or untested."""
        from .layers import with_params

        if not profile.test_url or not key:
            return "untested"
        def get(url, bare=False):
            request = QNetworkRequest(QUrl(url))
            if bare:
                request.setRawHeader(NO_KEY, b"1")
            request.setTransferTimeout(timeout * 1000)
            blocking = QgsBlockingNetworkRequest()
            blocking.get(request, True)
            reply = blocking.reply()
            code = reply.attribute(QNetworkRequest.Attribute.HttpStatusCodeAttribute)
            return (int(code) if code else 0), bytes(reply.content())

        code, body = get(with_params(profile.test_url, **{profile.param: key}))
        if code == 200 and profile.test_placeholder:     # a wrong key gets the no-key placeholder, also with 200
            plain_code, plain = get(profile.test_url, bare=True)
            return "wrong" if plain_code == 200 and plain == body else "ok" if plain_code else "failed"
        return {200: "ok", 401: "wrong", 403: "refused"}.get(code, "failed")

    def expiry_messages(self, today=None):
        """Warnings for keys that have expired or expire within WARN_DAYS days."""
        today = today or datetime.date.today()
        out = []
        for profile_id in sorted(self._keys):
            profile, day = self.profiles.get(profile_id), self.expires(profile_id)
            if profile is None or day is None:
                continue
            left = (day - today).days
            if left < 0:
                out.append(f"Your {profile.title} expired on {day:%d %b %Y}. Make a new one and enter it in SemanticGIS Settings › Keys.")
            elif left <= WARN_DAYS:
                when = "today" if left == 0 else "tomorrow" if left == 1 else f"in {left} days"
                out.append(f"Your {profile.title} expires {when} ({day:%d %b}). Make a new one in time and enter it in SemanticGIS Settings › Keys.")
        return out

    def env_lines(self, keys=None):
        """The keys as lines for a scripts' .env file (NAME=value), for the profiles that name a variable."""
        keys = self._keys if keys is None else keys
        lines = []
        for profile in sorted({**self.profiles, **SHARE_PROFILES}.values(), key=lambda p: p.env or ""):
            value = (keys.get(profile.id) or "").strip()
            if profile.env and value:
                lines.append(f"{profile.env}={value}")
        return lines

    # -- refusals during the session ---------------------------------------------------

    def watch(self, warn):
        """Call warn(message) once per provider when a request carrying the user's key is refused with 401."""
        self._warn = warn
        QgsNetworkAccessManager.instance().finished.connect(self._finished)

    def unwatch(self):
        try:
            QgsNetworkAccessManager.instance().finished.disconnect(self._finished)
        except (TypeError, RuntimeError):
            pass
        self._warn = None

    def _finished(self, content):
        code = content.attribute(QNetworkRequest.Attribute.HttpStatusCodeAttribute)
        if not code or int(code) != 401 or self._warn is None:
            return
        host = content.request().url().host().lower()
        for profile in list(self.profiles.values()):
            if profile.hosts and profile.matches(host) and self._keys.get(profile.id) and profile.id not in self._warned:
                self._warned.add(profile.id)
                self.set_status(profile.id, "wrong")
                self._warn(f"{profile.title}: the provider refused your key (401). It may have expired; "
                           "make a new one and enter it in SemanticGIS Settings › Keys.")
                return

    # -- services ----------------------------------------------------------------------

    def profile_of(self, service):
        return self.profiles.get(service.access) if service.access else None

    def missing(self, service):
        """A message when the service needs a key the user has not set, else None."""
        profile = self.profile_of(service)
        if profile is None or self.has_key(profile.id):
            return None
        if not self.loaded and self.encrypted():
            return f"This service needs your {profile.title}; unlock your keys with the QGIS master password (SemanticGIS Settings)."
        if profile.id == SHARE:
            return "This file is on the RUC data share: give its link (https://…/s/…) and password in SemanticGIS Settings."
        where = f" Get one at {profile.signup_url}." if profile.signup_url else ""
        return f"This service needs your own {profile.title} (SemanticGIS Settings).{where}"

    def url_with_key(self, url, service):
        """`url` with the key in it, for links opened outside QGIS (downloads in the browser)."""
        from .layers import with_params

        profile = self.profile_of(service)
        return with_params(url, **{profile.param: self.key(profile.id)}) if profile else url

    # -- request time ------------------------------------------------------------------

    def preprocess(self, request):
        """Add the matching profile's key to a request (QGIS request preprocessor; any thread)."""
        if request.hasRawHeader(NO_KEY):
            request.setRawHeader(NO_KEY, b"")      # sent without the header's value; no key added
            return
        url = request.url()
        host = url.host().lower()
        for profile in list(self.profiles.values()):
            if not profile.hosts:
                continue
            key = self._keys.get(profile.id)
            if not key or not profile.matches(host):
                continue
            query = QUrlQuery(url)
            if any(name.lower() == profile.param.lower() for name, _ in query.queryItems()):
                return   # the URL already carries a key (e.g. a layer added by an older version)
            query.addQueryItem(profile.param, key)
            url.setQuery(query)
            request.setUrl(url)
            return

    def install(self):
        if self._preprocessor is None:
            self._preprocessor = QgsNetworkAccessManager.setRequestPreprocessor(self.preprocess)

    def uninstall(self):
        if self._preprocessor is not None:
            QgsNetworkAccessManager.removeRequestPreprocessor(self._preprocessor)
            self._preprocessor = None


KEYS = KeyStore()
