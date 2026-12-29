"""Offscreen: Settings › Keys, Sources, Advanced. Key status, expiry and its warnings, the .env export, the key dialog
(lifetime filled in), and, with real keys in the environment, the key test (works / wrong key) and the warning when a
provider refuses a stored key during the session. Runs in a throw-away QGIS settings folder; nothing is stored for real.

  QT_QPA_PLATFORM=offscreen SEMANTICGIS_CATALOGUE=<folder or URL> \
    [DATAFORDELER_API_KEY=… DATAFORSYNINGEN_TOKEN=… CARTO_API_KEY=…] python tests/settings_keys.py
"""
import datetime, os, sys, tempfile
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
scratch = tempfile.mkdtemp(prefix="sgis-settings-")
os.environ["QGIS_AUTH_DB_DIR_PATH"] = scratch
from qgis.PyQt.QtCore import QCoreApplication, QSettings, QUrl
from qgis.PyQt.QtNetwork import QNetworkRequest
from qgis.core import QgsApplication, QgsBlockingNetworkRequest, QgsSettings
QCoreApplication.setOrganizationName("SemanticGISTest")
QgsApplication.setPrefixPath(os.environ.get("QGIS_PREFIX", "/Applications/QGIS.app/Contents/MacOS"), True)
app = QgsApplication([], True); app.initQgis()
QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, scratch)
assert QgsSettings().fileName().startswith(scratch), QgsSettings().fileName()

from semanticgis import network; network.install()
from semanticgis.access import KEYS
from semanticgis.catalogue import load_catalogue
from semanticgis.settings import KeyDialog, SettingsDialog, status_text

failures = 0


def expect(label, got, want):
    global failures
    good = got == want
    failures += not good
    print(f"{'ok  ' if good else 'FAIL'} {label}: {got!r}" + ("" if good else f" (expected {want!r})"))


catalogue, _ = load_catalogue(os.environ["SEMANTICGIS_CATALOGUE"])
profiles = catalogue.access_profiles
KEYS.set_profiles(profiles)
KEYS._keys, KEYS.loaded = {}, True
expect("profiles carry the new fields", (bool(profiles["dataforsyningen"].how_to_get), profiles["dataforsyningen"].key_lifetime_days,
                                         profiles["datafordeler"].env, profiles["carto"].test_placeholder), (True, 14, "DATAFORDELER_API_KEY", True))

dialog = SettingsDialog(profiles)
expect("tabs", [dialog.tabs.tabText(i) for i in range(dialog.tabs.count())], ["Keys", "Sources", "Advanced"])
expect("key rows", sorted(dialog.rows), ["carto", "datafordeler", "dataforsyningen"])
expect("share on Sources", sorted(dialog.share_fields), ["ruc-data-share", "ruc-data-share-link"])
expect("no key", dialog.rows["carto"][0].text(), "🔒 no key")
expect("button", dialog.rows["carto"][2].text(), "Add…")

today = datetime.date(2027, 1, 10)
KEYS.use({"dataforsyningen": "abc", "datafordeler": "def"})
KEYS.set_expires("dataforsyningen", today + datetime.timedelta(days=1))
expect("expiry warning", KEYS.expiry_messages(today), ["Your Dataforsyningen token expires tomorrow (11 Jan). Make a new one in time and enter it in SemanticGIS Settings › Keys."])
expect("expired", KEYS.expiry_messages(today + datetime.timedelta(days=3))[0].startswith("Your Dataforsyningen token expired on 11 Jan 2027"), True)
expect("status expiring", status_text("dataforsyningen", True, KEYS.expires("dataforsyningen"), today)[0], "⚠")
KEYS.set_expires("dataforsyningen", None)
expect("no warning without expiry", KEYS.expiry_messages(today), [])
expect(".env lines", KEYS.env_lines({"datafordeler": "def", "dataforsyningen": " abc ", "carto": "", "ruc-data-share-link": "https://x/s/y"}),
       ["DATAFORDELER_API_KEY=def", "DATAFORSYNINGEN_TOKEN=abc", "RUC_SHAR=https://x/s/y"])

key = KeyDialog(profiles["dataforsyningen"])
expect("lifetime filled in", key.expires(), datetime.date.today() + datetime.timedelta(days=14))
key = KeyDialog(profiles["datafordeler"])
expect("no lifetime", key.expires(), None)

live = {i: os.environ.get(n, "") for i, n in (("datafordeler", "DATAFORDELER_API_KEY"), ("dataforsyningen", "DATAFORSYNINGEN_TOKEN"), ("carto", "CARTO_API_KEY"))}
for profile_id, value in live.items():
    if not value:
        print(f"skip live test of {profile_id} (no key in the environment)")
        continue
    expect(f"{profile_id}: good key", KEYS.test(profiles[profile_id], value), "ok")
    expect(f"{profile_id}: wrong key", KEYS.test(profiles[profile_id], "wrong0000wrong"), "wrong")

if live["carto"]:   # as in QGIS: the key stored and added to requests; the comparison tile must still go without it
    KEYS._keys = {"carto": live["carto"]}; KEYS.install()
    expect("carto: good key while a key is stored", KEYS.test(profiles["carto"], live["carto"]), "ok")
    expect("carto: wrong key while a key is stored", KEYS.test(profiles["carto"], "wrong0000wrong"), "wrong")
    KEYS.uninstall()

if live["datafordeler"]:   # a stored key the provider refuses: one warning, and the row says so
    warnings = []
    KEYS._keys = {"datafordeler": "wrong0000wrong"}; KEYS._warned = set(); KEYS.install(); KEYS.watch(warnings.append)
    for _ in range(2):
        QgsBlockingNetworkRequest().get(QNetworkRequest(QUrl(profiles["datafordeler"].test_url)), True)
    app.processEvents()
    expect("refusal warned once", len(warnings), 1)
    expect("row shows wrong key", status_text("datafordeler", True, None)[1].startswith("wrong key"), True)
    KEYS.unwatch(); KEYS.uninstall()

app.exitQgis()
sys.exit(1 if failures else 0)
