"""Plugin settings in three tabs:

- Keys: one row per access profile (from the site's access-path pages): status, expiry, Add… / Change…, which tests
  the key at once. Export for scripts shows the keys as .env lines to copy into a project; they stay in QGIS.
- Sources: places that hold files: the RUC data share (link and password) first, then the user's own sources
  (Nextcloud share, web folder, local folder; sources.py). A source is added only after its catalogue has been read and checked.
- Advanced: catalogue source, documentation site, Test connections.
"""
import datetime
import os

from qgis.core import QgsSettings
from qgis.PyQt.QtCore import QDate, Qt
from qgis.PyQt.QtGui import QGuiApplication
from qgis.PyQt.QtWidgets import (QApplication, QCheckBox, QDateEdit, QDialog, QDialogButtonBox, QFileDialog, QFormLayout,
                                 QGridLayout, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMenu,
                                 QMessageBox, QPlainTextEdit, QPushButton, QTabWidget, QToolButton, QVBoxLayout, QWidget)

from .access import KEYS, SHARE, SHARE_PROFILES, STATES
from .certificates import ConnectionDialog
from .catalogue import DEFAULT_BASE_URL
from . import sources as sources_mod

SETTINGS_PREFIX = "semanticgis/"
DEFAULT_SITE_URL = "https://semanticgis.org/data"
OLD_TEST_SITE_URL = "https://semanticgis.xyz/data"   # default of the v2 test versions (0.9.0-dev1 … dev28)
MARK = {"ok": "🔑", "wrong": "⚠", "refused": "⚠", "failed": "?", "untested": "🔑"}


def forget_test_site():
    """The v2 test versions saved the test site's addresses whenever the settings dialog was closed with OK.
    Now that semanticgis.org is v2, a saved test address is forgotten, so the default (semanticgis.org) applies.
    An address the user typed themselves (any other value) is kept."""
    from .catalogue import OLD_TEST_BASE_URL
    settings = QgsSettings()
    for key, old in (("v2_catalogue_source", OLD_TEST_BASE_URL), ("v2_site_url", OLD_TEST_SITE_URL)):
        value = settings.value(SETTINGS_PREFIX + key, "")
        if isinstance(value, str) and value.strip().rstrip("/") == old.rstrip("/"):
            settings.remove(SETTINGS_PREFIX + key)


def page_link(page):
    """A link to a vault page on the site (as the panel opens it), or '' if there is none."""
    from .provenance import site_url

    return site_url(page) or ""


def status_text(profile_id, has_key, expires, today=None):
    """(mark, words) for a key's row: no key, works, wrong, expiring, expired."""
    if not has_key:
        return "🔒", "no key"
    today = today or datetime.date.today()
    if expires and expires < today:
        return "⚠", f"expired {expires:%d %b %Y}"
    state, day = KEYS.status(profile_id)
    words = STATES.get(state, "not tested yet") if state else "not tested yet"
    if state and day:
        words += f" ({'today' if day == today.isoformat() else day})"
    if expires and (expires - today).days <= 2:
        return "⚠", f"{words}; expires {expires:%d %b}"
    return MARK.get(state, "🔑"), words


class KeyDialog(QDialog):
    """Give, change or remove one key: how to get it, the key, when it expires. OK tests the key first."""

    def __init__(self, profile, key="", expires=None, parent=None):
        super().__init__(parent)
        self.profile, self.result_state, self.removed = profile, None, False
        self.setWindowTitle(profile.title)
        self.setMinimumWidth(460)
        layout = QVBoxLayout(self)
        how = (f"To get one, {profile.how_to_get.rstrip('.')}." if profile.how_to_get
               else f"Get one at {profile.signup_url}." if profile.signup_url else "")
        link = page_link(profile.page)
        text = "<br>".join(filter(None, [
            how, profile.cost and f"Cost: {profile.cost}",
            link and f'<a href="{link}">What it opens and how to get it (semanticgis.org)</a>']))
        intro = QLabel(text)
        intro.setWordWrap(True)
        intro.setOpenExternalLinks(True)
        intro.setTextInteractionFlags(Qt.TextInteractionFlag.TextBrowserInteraction)
        layout.addWidget(intro)

        form = QFormLayout()
        self.key = QLineEdit(key)
        self.key.setEchoMode(QLineEdit.EchoMode.Password)
        self.key.setPlaceholderText("Paste your key here")
        show = QCheckBox("Show")
        show.toggled.connect(lambda on: self.key.setEchoMode(QLineEdit.EchoMode.Normal if on else QLineEdit.EchoMode.Password))
        row = QHBoxLayout()
        row.addWidget(self.key)
        row.addWidget(show)
        form.addRow("Key", row)

        self.expires_on = QCheckBox("Expires on")
        self.expires_date = QDateEdit()
        self.expires_date.setCalendarPopup(True)
        self.expires_date.setDisplayFormat("d MMM yyyy")
        start = expires or (datetime.date.today() + datetime.timedelta(days=profile.key_lifetime_days)
                            if profile.key_lifetime_days else None)
        self.expires_on.setChecked(bool(start))
        day = start or datetime.date.today() + datetime.timedelta(days=30)
        self.expires_date.setDate(QDate(day.year, day.month, day.day))
        self.expires_date.setEnabled(bool(start))
        self.expires_on.toggled.connect(self.expires_date.setEnabled)
        self.key.textEdited.connect(self._new_key)
        row = QHBoxLayout()
        row.addWidget(self.expires_on)
        row.addWidget(self.expires_date)
        row.addStretch()
        form.addRow("", row)
        if profile.key_lifetime_note:
            note = QLabel(profile.key_lifetime_note)
            note.setWordWrap(True)
            form.addRow("", note)
        layout.addLayout(form)

        self.message = QLabel("" if profile.test_url else "This provider gives no way to test a key; it is checked when you use it.")
        self.message.setWordWrap(True)
        layout.addWidget(self.message)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        if key:
            remove = buttons.addButton("Remove key", QDialogButtonBox.ButtonRole.DestructiveRole)
            remove.clicked.connect(self._remove)
        buttons.accepted.connect(self._ok)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _new_key(self):
        """A new key from a provider whose keys expire: count its lifetime from today."""
        if self.profile.key_lifetime_days:
            day = datetime.date.today() + datetime.timedelta(days=self.profile.key_lifetime_days)
            self.expires_on.setChecked(True)
            self.expires_date.setDate(QDate(day.year, day.month, day.day))

    def expires(self):
        if not self.expires_on.isChecked():
            return None
        d = self.expires_date.date()
        return datetime.date(d.year(), d.month(), d.day())

    def value(self):
        return self.key.text().strip()

    def _remove(self):
        self.removed = True
        self.key.setText("")
        self.accept()

    def _ok(self):
        if not self.value():
            self.removed = True
            self.accept()
            return
        self.message.setText("Testing the key…")
        QGuiApplication.processEvents()
        self.result_state = KEYS.test(self.profile, self.value())
        if self.result_state in ("ok", "untested"):
            self.accept()
            return
        self.message.setText(f"<b>{STATES[self.result_state].capitalize()}.</b>")
        answer = QMessageBox.question(self, self.profile.title,
                                      f"The test says: {STATES[self.result_state]}.\n\nSave the key anyway?")
        if answer == QMessageBox.StandardButton.Yes:
            self.accept()


def edit_key(profile, parent=None):
    """Open the key dialog for one profile and store the result straight away (the panel's 'Set your key…')."""
    if not (KEYS.loaded or KEYS.load(prompt=True)):
        QMessageBox.warning(parent, "SemanticGIS", "Your keys are locked: the QGIS master password was not given.")
        return False
    dialog = KeyDialog(profile, KEYS.key(profile.id), KEYS.expires(profile.id), parent)
    if not dialog.exec():
        return False
    try:
        KEYS.save({profile.id: dialog.value()}, KEYS.encrypted())
    except RuntimeError as error:
        QMessageBox.warning(parent, "SemanticGIS", str(error))
        return False
    KEYS.set_expires(profile.id, None if dialog.removed else dialog.expires())
    KEYS.set_status(profile.id, None if dialog.removed else dialog.result_state)
    return True


class ExportDialog(QDialog):
    """The keys as .env lines, to copy into a project's .env file for scripts."""

    def __init__(self, lines, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Keys for scripts (.env)")
        self.setMinimumWidth(520)
        layout = QVBoxLayout(self)
        warning = QLabel("<b>This text holds your secret keys.</b> Paste it into the <code>.env</code> file of a project "
                         "for scripts and notebooks. Never share that file or commit it: list <code>.env</code> in the "
                         "project's <code>.gitignore</code>.")
        warning.setWordWrap(True)
        layout.addWidget(warning)
        self.text = QPlainTextEdit("\n".join(lines) + ("\n" if lines else ""))
        self.text.setReadOnly(True)
        self.text.setPlaceholderText("No keys yet.")
        layout.addWidget(self.text)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        copy = buttons.addButton("Copy", QDialogButtonBox.ButtonRole.ActionRole)
        copy.clicked.connect(lambda: QGuiApplication.clipboard().setText(self.text.toPlainText()))
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)


class SourceDialog(QDialog):
    """Add a source: its address and secret, then Check reads its catalogue; only a checked source can be added."""

    HELP = {
        "nextcloud": "The share's link (https://server/s/…) and its password. The link alone opens nothing.",
        "web": "The https:// address of the folder's catalog.json. A user name and password only if the server asks for one.",
        "local": "A folder on this computer: a SemanticGIS folder (with a catalog.json), or any folder, which you can make one. "
                 "Save a snapshot… (right-click a layer) saves copies of layers into SemanticGIS folders.",
    }

    def __init__(self, kind, taken, parent=None, leaves=None, datasets=()):
        super().__init__(parent)
        self.kind, self.taken, self.checked, self.leaves, self.datasets = kind, taken, None, leaves, datasets
        self.setWindowTitle(f"Add source: {sources_mod.TYPES[kind]}")
        self.setMinimumWidth(560)
        layout = QVBoxLayout(self)
        help_text = QLabel(self.HELP[kind])
        help_text.setWordWrap(True)
        layout.addWidget(help_text)
        form = QFormLayout()
        self.address = QLineEdit()
        self.address.setPlaceholderText({"nextcloud": "https://nc.example.org/s/…", "web": "https://…/catalog.json", "local": ""}[kind])
        if kind == "local":
            row = QHBoxLayout()
            row.addWidget(self.address)
            browse = QPushButton("Choose…")
            browse.clicked.connect(self._browse)
            row.addWidget(browse)
            form.addRow("Folder", row)
        else:
            form.addRow("Link" if kind == "nextcloud" else "Address", self.address)
        self.user = QLineEdit()
        self.password = QLineEdit()
        self.password.setEchoMode(QLineEdit.EchoMode.Password)
        if kind == "web":
            form.addRow("User name (if any)", self.user)
        if kind != "local":
            form.addRow("Password", self.password)
        self.name = QLineEdit()
        self.name.setPlaceholderText("from the source's catalogue")
        form.addRow("Name", self.name)
        layout.addLayout(form)
        check = QPushButton("Check")
        check.setToolTip("Read the source's catalogue and check it")
        check.clicked.connect(self.check)
        row = QHBoxLayout()
        row.addWidget(check)
        self.result = QLabel("Not checked yet.")
        self.result.setWordWrap(True)
        self.result.setTextFormat(Qt.TextFormat.PlainText)
        row.addWidget(self.result, 1)
        layout.addLayout(row)
        self.make = QPushButton("Make it a SemanticGIS folder")
        self.make.setToolTip("Write a catalog.json (the folder's name) and an empty datasets/catalog.json into the folder. "
                             "Files already in it are not changed.")
        self.make.clicked.connect(self._make)
        self.make.setVisible(False)
        self.describe = QPushButton("Describe this folder…")
        self.describe.setToolTip("List the data files in the folder and save each as a snapshot, described from its metadata")
        self.describe.clicked.connect(self._describe)
        self.describe.setVisible(False)
        row = QHBoxLayout()
        row.addWidget(self.make)
        row.addWidget(self.describe)
        row.addStretch()
        layout.addLayout(row)
        self.problems = QPlainTextEdit()
        self.problems.setReadOnly(True)
        self.problems.setPlaceholderText("Problems found in the catalogue are listed here.")
        self.problems.setMaximumHeight(140)
        layout.addWidget(self.problems)
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        self.add = self.buttons.addButton("Add", QDialogButtonBox.ButtonRole.AcceptRole)
        self.add.setEnabled(False)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)
        for field in (self.address, self.user, self.password):
            field.textChanged.connect(self._changed)

    def _browse(self):
        folder = QFileDialog.getExistingDirectory(self, "Folder with data", self.address.text())
        if folder:
            self.address.setText(folder)

    def _changed(self):
        self.checked = None
        if hasattr(self, "describe"):
            self.make.setVisible(False)
            self.describe.setVisible(False)
        self.add.setEnabled(False)
        self.result.setText("Not checked yet.")

    def source(self):
        """The source as entered (its id is made from the name once it is known)."""
        address = self.address.text().strip()
        return sources_mod.Source(id="", type=self.kind, name=self.name.text().strip(), address=address,
                                  user=bool(self.user.text().strip()))

    def check(self):
        source = self.source()
        problem = sources_mod.check_address(self.kind, source.address)
        if not problem and self.kind == "nextcloud" and not self.password.text():
            problem = "A Nextcloud share needs its password."
        if problem:
            self.result.setText(problem)
            return False
        source.id = "check"
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            sources_mod.configure(source, self.password.text(), self.user.text().strip())
            content = sources_mod.read_source(source)
        except (sources_mod.SourceError, OSError) as error:
            if self.kind == "local" and not sources_mod.is_semanticgis_folder(source.address):
                self.result.setText("This folder is not a SemanticGIS folder yet.")
                self.make.setVisible(True)
                self.describe.setVisible(self._has_files(source.address))
                self.problems.setPlainText("")
                return False
            from .dock import SemanticGisDock
            self.result.setText(str(error) + SemanticGisDock.vpn_hint(sources_mod.base_of(source)))
            self.problems.setPlainText("")
            return False
        finally:
            QApplication.restoreOverrideCursor()
        if not self.name.text().strip():
            self.name.setText(content.name if content.name != "" else "Source")
        content.name = content.name or self.name.text()
        if self.leaves:
            sources_mod.leaf_problems(content, self.leaves, self.datasets)
        self.checked = content
        self.result.setText(sources_mod.summary(content) + ("" if content.datasets else ": nothing to add"))
        self.problems.setPlainText("\n".join(content.problems))
        target = self.kind == "local" and sources_mod.is_semanticgis_folder(source.address)
        self.make.setVisible(self.kind == "local" and not target)
        self.describe.setVisible(self.kind == "local" and self._has_files(source.address))
        if target and not content.datasets:
            self.result.setText(f"{content.name}: a SemanticGIS folder, empty so far. Save a snapshot… saves layers into it.")
        self.add.setEnabled(bool(content.datasets) or target)
        return True

    @staticmethod
    def _has_files(folder):
        from .describe import find_files
        try:
            return bool(find_files(folder))
        except OSError:
            return False

    def _describe(self):
        from .describe import open_dialog
        folder = self.address.text().strip()
        if open_dialog(folder, parent=self) is not None:
            self.name.setText(sources_mod.init_folder(folder, self.name.text().strip() or os.path.basename(folder)).get("title", ""))
            self.check()

    def _make(self):
        folder = self.address.text().strip()
        name = self.name.text().strip() or os.path.basename(folder.rstrip("/\\")) or "My data"
        try:
            sources_mod.init_folder(folder, name)
        except OSError as error:
            self.result.setText(f"Could not write to the folder: {error}")
            return
        self.name.setText(name)
        self.check()

    def accept(self):
        if self.checked is None:
            return
        super().accept()

    def value(self):
        """(Source with a new id, secret, user name)."""
        source = self.source()
        source.name = source.name or self.checked.name or "Source"
        source.id = sources_mod.new_id(source.name, self.taken)
        return source, self.password.text(), self.user.text().strip()


class SettingsDialog(QDialog):
    def __init__(self, profiles, parent=None, leaves=None, datasets=()):
        super().__init__(parent)
        self.leaves, self.datasets = leaves, datasets    # the catalogue's leaf and dataset ids, to check a new source against
        self.setWindowTitle("SemanticGIS settings")
        self.setMinimumWidth(560)
        self.unlocked = KEYS.loaded or KEYS.load(prompt=True)
        self.profiles = {p.id: p for p in profiles.values() if p.id not in SHARE_PROFILES}
        # Pending changes, written on OK: key, expiry and test result per profile.
        self.keys = {i: KEYS.key(i) for i in {**self.profiles, **SHARE_PROFILES}}
        self.expiry = {i: KEYS.expires(i) for i in self.profiles}
        self.tested = {}
        self.sources = sources_mod.load_sources()
        for source in self.sources:
            for i in (source.secret_id, source.secret_id + ":user"):
                self.keys[i] = KEYS.key(i)

        layout = QVBoxLayout(self)
        tabs = QTabWidget()
        tabs.addTab(self._keys_tab(), "Keys")
        tabs.addTab(self._sources_tab(), "Sources")
        tabs.addTab(self._advanced_tab(), "Advanced")
        layout.addWidget(tabs)
        self.tabs = tabs
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.save)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    # -- tabs ----------------------------------------------------------------------------

    def _keys_tab(self):
        tab = QWidget()
        layout = QVBoxLayout(tab)
        intro = QLabel("Some providers need your own key. A key is added to each request to its provider as the request "
                       "is sent, and is never written into layers or saved projects.")
        intro.setWordWrap(True)
        layout.addWidget(intro)
        grid = QGridLayout()
        for column, title in enumerate(("<b>Provider</b>", "<b>Status</b>", "<b>Expires</b>")):
            grid.addWidget(QLabel(title), 0, column)
        self.rows = {}
        for row, profile in enumerate(sorted(self.profiles.values(), key=lambda p: p.title.lower()), start=1):
            name = QLabel(profile.title)
            name.setToolTip("\n".join(filter(None, [profile.how_to_get, profile.cost,
                                                    f"Sent as '{profile.param}' to {', '.join(profile.hosts)}"])))
            status, expires, button = QLabel(), QLabel(), QPushButton()
            button.setEnabled(self.unlocked)
            button.clicked.connect(lambda _=False, p=profile: self._edit(p))
            for column, widget in enumerate((name, status, expires, button)):
                grid.addWidget(widget, row, column)
            self.rows[profile.id] = (status, expires, button)
            self._show(profile.id)
        grid.setColumnStretch(1, 1)
        layout.addLayout(grid)

        self.encrypt = QCheckBox("Keep the keys encrypted (QGIS master password)")
        self.encrypt.setChecked(KEYS.encrypted())
        self.encrypt.setEnabled(self.unlocked)
        self.encrypt.setToolTip("Stores the keys in the QGIS authentication database instead of the QGIS settings file. "
                                "QGIS asks for the master password once per session when a key is needed.")
        layout.addWidget(self.encrypt)
        export = QPushButton("Export for scripts…")
        export.setToolTip("Show your keys as lines for a project's .env file, to copy and paste")
        export.setEnabled(self.unlocked)
        export.clicked.connect(lambda: ExportDialog(KEYS.env_lines(self.keys) + sources_mod.env_lines(self.sources, self.keys), self).exec())
        row = QHBoxLayout()
        row.addWidget(export)
        row.addStretch()
        layout.addLayout(row)
        if not self.unlocked:
            layout.addWidget(QLabel("<b>Your keys are locked:</b> the QGIS master password was not given."))
        layout.addStretch()
        return tab

    def _sources_tab(self):
        tab = QWidget()
        layout = QVBoxLayout(tab)
        intro = QLabel("<b>RUC data share</b> — copies of public data on Roskilde University's Nextcloud, for students "
                       "and staff on RUC courses. Your teacher gives you the link and the password.")
        intro.setWordWrap(True)
        layout.addWidget(intro)
        form = QFormLayout()
        self.share_fields = {}
        for profile_id, label in ((SHARE + "-link", "Link"), (SHARE, "Password")):
            field = QLineEdit(self.keys.get(profile_id, ""))
            if profile_id == SHARE:
                field.setEchoMode(QLineEdit.EchoMode.Password)
            else:
                field.setPlaceholderText("https://nc.ruc.dk/s/…")
            field.setEnabled(self.unlocked)
            form.addRow(label, field)
            self.share_fields[profile_id] = field
        layout.addLayout(form)

        mine = QLabel("<b>Your sources</b> — folders with data and a STAC catalogue: a group's Nextcloud share, a web "
                      "folder or a folder on this computer. Their datasets appear in the panel under their leaves and under "
                      "<i>Your sources</i>.")
        mine.setWordWrap(True)
        layout.addWidget(mine)
        self.source_list = QListWidget()
        layout.addWidget(self.source_list)
        row = QHBoxLayout()
        add = QToolButton()
        add.setText("Add source ")
        add.setMinimumWidth(120)
        add.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        menu = QMenu(add)
        for kind, title in sources_mod.TYPES.items():
            menu.addAction(title + "…", lambda k=kind: self._add_source(k))
        later = menu.addAction("GitLab project (later)")
        later.setEnabled(False)
        add.setMenu(menu)
        add.setEnabled(self.unlocked)
        remove = QPushButton("Remove")
        remove.clicked.connect(self._remove_source)
        row.addWidget(add)
        row.addWidget(remove)
        row.addStretch()
        layout.addLayout(row)
        self._show_sources()
        return tab

    def _show_sources(self):
        self.source_list.clear()
        for source in self.sources:
            item = QListWidgetItem(f"{source.name} — {sources_mod.TYPES[source.type]} — {sources_mod.display(source)}")
            item.setData(Qt.ItemDataRole.UserRole, source.id)
            self.source_list.addItem(item)

    def _add_source(self, kind):
        dialog = SourceDialog(kind, {s.id for s in self.sources}, self, self.leaves, self.datasets)
        if not dialog.exec():
            return
        source, secret, user = dialog.value()
        self.sources.append(source)
        self.keys[source.secret_id] = secret
        self.keys[source.secret_id + ":user"] = user
        self._show_sources()

    def _remove_source(self):
        item = self.source_list.currentItem()
        if item is None:
            return
        source_id = item.data(Qt.ItemDataRole.UserRole)
        for source in [s for s in self.sources if s.id == source_id]:
            self.sources.remove(source)
            self.keys[source.secret_id] = ""
            self.keys[source.secret_id + ":user"] = ""
        self._show_sources()

    def _advanced_tab(self):
        tab = QWidget()
        form = QFormLayout(tab)
        settings = QgsSettings()
        self.source = QLineEdit(settings.value(SETTINGS_PREFIX + "v2_catalogue_source", DEFAULT_BASE_URL))
        self.source.setToolTip("Base URL or local folder holding the v1 and v2 catalogue files")
        form.addRow("Catalogue source", self.source)
        self.site = QLineEdit(settings.value(SETTINGS_PREFIX + "v2_site_url", DEFAULT_SITE_URL))
        form.addRow("Documentation site", self.site)
        test = QPushButton("Test connections…")
        test.setToolTip("Check the secure connections to Datafordeleren, Dataforsyningen and semanticgis.org "
                        "and see what to do about SSL errors")
        test.clicked.connect(lambda: ConnectionDialog.show(self))
        form.addRow("", test)
        return tab

    # -- keys ----------------------------------------------------------------------------

    def _show(self, profile_id):
        status, expires, button = self.rows[profile_id]
        has = bool(self.keys.get(profile_id))
        state = self.tested.get(profile_id)
        if state:                                   # tested in this dialog, not yet saved
            mark, words = MARK.get(state, "🔑"), STATES[state] + " (just now)"
        else:
            mark, words = status_text(profile_id, has, self.expiry.get(profile_id))
        status.setText(f"{mark} {words}")
        day = self.expiry.get(profile_id) if has else None
        expires.setText(f"{day:%d %b %Y}" if day else "–")
        button.setText("Change…" if has else "Add…")

    def _edit(self, profile):
        dialog = KeyDialog(profile, self.keys.get(profile.id, ""), self.expiry.get(profile.id), self)
        if not dialog.exec():
            return
        self.keys[profile.id] = dialog.value()
        self.expiry[profile.id] = None if dialog.removed else dialog.expires()
        self.tested[profile.id] = None if dialog.removed else dialog.result_state
        self._show(profile.id)

    def save(self):
        settings = QgsSettings()
        settings.setValue(SETTINGS_PREFIX + "v2_catalogue_source", self.source.text().strip() or DEFAULT_BASE_URL)
        settings.setValue(SETTINGS_PREFIX + "v2_site_url", self.site.text().strip() or DEFAULT_SITE_URL)
        if self.unlocked:
            keys = {**self.keys, **{i: f.text() for i, f in self.share_fields.items()}}
            try:
                KEYS.save(keys, self.encrypt.isChecked())
            except RuntimeError as error:
                QMessageBox.warning(self, "SemanticGIS", str(error))
                return
            sources_mod.save_sources(self.sources)
            for profile_id in self.profiles:
                KEYS.set_expires(profile_id, self.expiry.get(profile_id) if keys.get(profile_id) else None)
                if profile_id in self.tested:
                    KEYS.set_status(profile_id, self.tested[profile_id])
                elif not keys.get(profile_id):
                    KEYS.set_status(profile_id, None)
        self.accept()
