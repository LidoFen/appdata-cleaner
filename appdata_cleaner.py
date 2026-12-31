# AppData Cleaner GUI
# Requires: PySide6, humanize

import ctypes
import os
import subprocess
import sys
import threading
import time
from dataclasses import dataclass

from datetime import datetime

from humanize import naturalsize, naturaltime
from PySide6.QtCore import (
    QAbstractTableModel,
    QModelIndex,
    QRectF,
    QSettings,
    QSortFilterProxyModel,
    Qt,
    QThread,
    QTimer,
    QUrl,
    Signal,
)
from PySide6.QtGui import QColor, QDesktopServices, QIcon, QKeySequence, QPainter, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QFileIconProvider,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QStackedWidget,
    QStyledItemDelegate,
    QTableView,
    QVBoxLayout,
    QWidget,
)

import cleaner
import theme
import updater
from scanner import Scanner, default_bases
from version import VERSION


def human(n: int) -> str:
    return naturalsize(n, binary=True)


def plural(n: int, word: str) -> str:
    return f"{n:,} {word}{'' if n == 1 else 's'}"


# ----------------------------------------------------------------- workers
class ScanWorker(QThread):
    # batch of (path, size_human, size_bytes, kind, newest_mtime, files, caution)
    items_found = Signal(list)
    progress = Signal(int)  # items found so far
    current_path = Signal(str)  # folder being read
    finished = Signal(int)  # total count

    BATCH_SECONDS = 0.15

    def __init__(self, base_paths, max_depth):
        super().__init__()
        self.scanner = Scanner(base_paths, max_depth)
        self.stats = self.scanner.stats
        self.stopped = False
        self._batch = []
        self._last_flush = 0.0

    def stop(self):
        self.stopped = True
        self.scanner.stop()

    def run(self):
        self._batch = []
        self._last_flush = time.perf_counter()
        self.scanner.scan(self._on_item, self._on_progress)
        self._flush()
        self.finished.emit(self.stats.items)

    def _on_item(self, item):
        self._batch.append((item.path, human(item.size), int(item.size), item.kind,
                            float(getattr(item, "newest_mtime", 0.0)), int(item.files), item.caution))
        if time.perf_counter() - self._last_flush >= self.BATCH_SECONDS:
            self._flush()

    def _on_progress(self, path, stats):
        self.current_path.emit(path)
        self._flush()

    def _flush(self):
        self._last_flush = time.perf_counter()
        if self._batch:
            batch, self._batch = self._batch, []
            self.items_found.emit(batch)
            self.progress.emit(self.stats.items)


class DeleteWorker(QThread):
    progress = Signal(int)  # items handled so far
    current_path = Signal(str)  # item being deleted
    finished = Signal(list)  # [cleaner.Result] for every item that was tried

    def __init__(self, paths, permanent):
        super().__init__()
        self.paths = paths
        self.permanent = permanent
        self._stop = threading.Event()

    @property
    def stopped(self):
        return self._stop.is_set()

    def stop(self):
        self._stop.set()

    def run(self):
        results = []
        for idx, p in enumerate(self.paths, 1):
            if self.stopped:
                break
            self.current_path.emit(p)
            results.append(cleaner.clean(p, self.permanent, self._stop.is_set))
            self.progress.emit(idx)
        self.finished.emit(results)


class UpdateCheckWorker(QThread):
    done = Signal(object, str)  # updater.Update or None, error text

    def run(self):
        try:
            self.done.emit(updater.check(VERSION), "")
        except Exception as e:  # offline, GitHub down, unexpected answer
            self.done.emit(None, str(e) or type(e).__name__)


class UpdateDownloadWorker(QThread):
    progress = Signal(int)  # percent
    done = Signal(str, str)  # path of the setup, error text (both empty if cancelled)

    def __init__(self, update):
        super().__init__()
        self.update = update
        self._stop = threading.Event()

    def stop(self):
        self._stop.set()

    def run(self):
        last = -1

        def progress(percent):
            nonlocal last
            if percent != last:
                last = percent
                self.progress.emit(percent)

        try:
            self.done.emit(updater.download(self.update, progress, self._stop.is_set), "")
        except updater.Cancelled:
            self.done.emit("", "")
        except Exception as e:
            self.done.emit("", str(e) or type(e).__name__)


# ------------------------------------------------------------------- model
@dataclass
class Row:
    path: str
    name: str
    location: str
    size: int
    kind: str  # "dir" or "file"
    mtime: float = 0.0  # newest change inside, epoch seconds (0 = unknown)
    files: int = 1
    caution: bool = False  # holds app data although it looks like a log
    checked: bool = False


CAUTION_LABEL = "⚠ app data"
CAUTION_TIP = ("Caution: despite its name this is not a log. An app keeps recently saved data in it,\n"
               "so deleting it can lose settings or sign you out.")


SORT_ROLE = Qt.UserRole + 1
PATH_ROLE = Qt.UserRole + 2
RATIO_ROLE = Qt.UserRole + 3

COL_CHECK, COL_NAME, COL_LOCATION, COL_CHANGED, COL_FILES, COL_SIZE = range(6)


class ResultsModel(QAbstractTableModel):
    """The junk found by a scan; keeps running totals so nothing is re-summed."""

    totalsChanged = Signal()
    HEADERS = ("", "Name", "Location", "Last changed", "Files", "Size")

    def __init__(self, parent=None):
        super().__init__(parent)
        self.rows: list[Row] = []
        self.bases: list[str] = []
        self.total_bytes = 0
        self.checked_bytes = 0
        self.checked_count = 0
        self.dir_count = 0
        self.max_size = 1
        icons = QFileIconProvider()
        self._icons = {"dir": icons.icon(QFileIconProvider.Folder),
                       "file": icons.icon(QFileIconProvider.File)}

    # -- Qt API -------------------------------------------------------------
    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.HEADERS)

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if orientation == Qt.Horizontal:
            if role == Qt.DisplayRole:
                return self.HEADERS[section]
            if role == Qt.TextAlignmentRole and section in (COL_FILES, COL_SIZE):
                return int(Qt.AlignRight | Qt.AlignVCenter)
        return None

    def flags(self, index):
        f = Qt.ItemIsEnabled | Qt.ItemIsSelectable
        if index.column() == COL_CHECK:
            f |= Qt.ItemIsUserCheckable
        return f

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        row = self.rows[index.row()]
        col = index.column()
        if role == Qt.DisplayRole:
            if col == COL_NAME:
                return f"{CAUTION_LABEL}  ·  {row.name}" if row.caution else row.name
            if col == COL_LOCATION:
                return row.location
            if col == COL_CHANGED:
                return naturaltime(datetime.fromtimestamp(row.mtime)) if row.mtime else "—"
            if col == COL_FILES:
                return f"{row.files:,}"
            if col == COL_SIZE:
                return human(row.size)
        elif role == Qt.CheckStateRole and col == COL_CHECK:
            return Qt.Checked if row.checked else Qt.Unchecked
        elif role == Qt.DecorationRole and col == COL_NAME:
            return self._icons[row.kind]
        elif role == Qt.ToolTipRole:
            if col in (COL_NAME, COL_LOCATION):
                return f"{row.path}\n\n{CAUTION_TIP}" if row.caution else row.path
            if col == COL_CHANGED and row.mtime:
                return datetime.fromtimestamp(row.mtime).strftime("%Y-%m-%d %H:%M")
            if col == COL_SIZE:
                return f"{row.size:,} bytes on disk"
        elif role == Qt.TextAlignmentRole and col in (COL_FILES, COL_SIZE):
            return int(Qt.AlignRight | Qt.AlignVCenter)
        elif role == SORT_ROLE:
            if col == COL_CHECK:
                return int(row.checked)
            if col == COL_NAME:
                return row.name.lower()
            if col == COL_LOCATION:
                return row.location.lower()
            if col == COL_CHANGED:
                return row.mtime
            if col == COL_FILES:
                return row.files
            return row.size
        elif role == PATH_ROLE:
            return row.path
        elif role == RATIO_ROLE:
            return row.size / self.max_size
        return None

    def setData(self, index, value, role=Qt.EditRole):
        if role != Qt.CheckStateRole or index.column() != COL_CHECK:
            return False
        checked = Qt.CheckState(value) == Qt.Checked
        self.set_checked([index.row()], checked)
        return True

    # -- our API --------------------------------------------------------------
    def clear(self):
        self.beginResetModel()
        self.rows = []
        self.total_bytes = self.checked_bytes = self.checked_count = self.dir_count = 0
        self.max_size = 1
        self.endResetModel()
        self.totalsChanged.emit()

    def location_of(self, path: str) -> str:
        """Parent folder, shown from the AppData folder down (e.g. Local › Google › Chrome)."""
        parent = os.path.dirname(path)
        for base in self.bases:
            if parent == base or parent.startswith(base.rstrip("\\/") + os.sep):
                rel = os.path.relpath(parent, os.path.dirname(base))
                return rel.replace(os.sep, "  ›  ")
        return parent

    def add(self, batch):
        if not batch:
            return
        first = len(self.rows)
        self.beginInsertRows(QModelIndex(), first, first + len(batch) - 1)
        for path, _, size, kind, mtime, files, caution in batch:
            self.rows.append(Row(path, os.path.basename(path), self.location_of(path),
                                 size, kind, mtime, files, caution))
            self.total_bytes += size
            self.dir_count += kind == "dir"
        self.endInsertRows()
        new_max = max(self.max_size, max(b[2] for b in batch))
        if new_max != self.max_size:
            self.max_size = new_max
            self._changed(COL_SIZE)
        self.totalsChanged.emit()

    def set_checked(self, rows, checked: bool):
        changed = False
        for r in rows:
            row = self.rows[r]
            if row.checked != checked:
                row.checked = checked
                sign = 1 if checked else -1
                self.checked_bytes += sign * row.size
                self.checked_count += sign
                changed = True
        if changed:
            self._changed(COL_CHECK)
            self.totalsChanged.emit()

    def checked_paths(self):
        return [r.path for r in self.rows if r.checked]

    def apply_results(self, results):
        """Update the list after a delete: drop what is gone, resize what is left."""
        if not results:
            return
        gone = {r.path for r in results if r.left is None}
        left = {r.path: r for r in results if r.left is not None}
        self.beginResetModel()
        for row in self.rows:
            result = left.get(row.path)
            if result:
                row.size, row.files = result.left.size, result.left.files
                row.mtime = result.left.newest_mtime
                if result.expected:
                    row.checked = False  # emptied as far as possible
        self.rows = [r for r in self.rows if r.path not in gone]
        self.total_bytes = sum(r.size for r in self.rows)
        self.checked_bytes = sum(r.size for r in self.rows if r.checked)
        self.checked_count = sum(r.checked for r in self.rows)
        self.dir_count = sum(r.kind == "dir" for r in self.rows)
        self.max_size = max((r.size for r in self.rows), default=1) or 1
        self.endResetModel()
        self.totalsChanged.emit()

    def _changed(self, col):
        if self.rows:
            self.dataChanged.emit(self.index(0, col), self.index(len(self.rows) - 1, col))


class FilterProxy(QSortFilterProxyModel):
    """Text filter on the full path, plus All / Folders / Files and age filters."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.kind = None  # None, "dir" or "file"
        self.needle = ""
        self.changed_before = None  # epoch seconds: hide anything changed since
        self.setSortRole(SORT_ROLE)

    def _refilter(self, apply):
        if hasattr(self, "beginFilterChange"):  # Qt 6.9+
            self.beginFilterChange()
            apply()
            self.endFilterChange()
        else:
            apply()
            self.invalidateFilter()

    def set_text(self, text):
        self._refilter(lambda: setattr(self, "needle", text.strip().lower()))

    def set_kind(self, kind):
        self._refilter(lambda: setattr(self, "kind", kind))

    def set_min_age(self, days):
        """Only show items where nothing changed for this many days (0 = any)."""
        limit = time.time() - days * 86400 if days else None
        self._refilter(lambda: setattr(self, "changed_before", limit))

    def filterAcceptsRow(self, source_row, source_parent):
        row = self.sourceModel().rows[source_row]
        if self.kind and row.kind != self.kind:
            return False
        if self.changed_before is not None and not 0 < row.mtime <= self.changed_before:
            return False  # too recent, or age unknown
        return not self.needle or self.needle in row.path.lower()


class SizeDelegate(QStyledItemDelegate):
    """Size text with a thin bar showing how big it is next to the largest item."""

    def __init__(self, accent: QColor, track: QColor, parent=None):
        super().__init__(parent)
        self.accent, self.track = accent, track

    def paint(self, painter, option, index):
        super().paint(painter, option, index)
        ratio = index.data(RATIO_ROLE) or 0.0
        r = option.rect.adjusted(10, 0, -10, 0)
        bar = QRectF(r.left(), r.bottom() - 7, r.width(), 3)
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        painter.setBrush(self.track)
        painter.drawRoundedRect(bar, 1.5, 1.5)
        if ratio > 0:
            painter.setBrush(self.accent)
            painter.drawRoundedRect(QRectF(bar.left(), bar.top(), max(3.0, bar.width() * ratio), 3), 1.5, 1.5)
        painter.restore()


# ------------------------------------------------------------------ window
def _label(text="", name=None):
    w = QLabel(text)
    if name:
        w.setObjectName(name)
    return w


class StatCard(QFrame):
    def __init__(self, caption, accent=False):
        super().__init__()
        self.setObjectName("card")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 12, 16, 12)
        lay.setSpacing(2)
        lay.addWidget(_label(caption.upper(), "cardCaption"))
        self.value = _label("—", "cardValueAccent" if accent else "cardValue")
        self.detail = _label("", "muted")
        lay.addWidget(self.value)
        lay.addWidget(self.detail)

    def set(self, value, detail=""):
        self.value.setText(value)
        self.detail.setText(detail)


class MainWindow(QMainWindow):
    DEPTHS = [0, 1, 2, 3, 4, 5, 6, 8, 10]
    AGES = [("Any age", 0), ("Unchanged 7+ days", 7), ("Unchanged 30+ days", 30),
            ("Unchanged 90+ days", 90), ("Unchanged 1+ year", 365)]

    def __init__(self):
        super().__init__()
        self.setWindowTitle("AppData Cleaner")
        self.resize(1080, 720)
        self.setMinimumSize(760, 520)
        self.settings = QSettings("AppDataCleaner", "AppDataCleaner")
        self.scan_worker = None
        self.delete_worker = None
        self.last_scan = None  # (seconds, dirs, errors, stopped)
        self.update_worker = None  # checking or downloading
        self.available = None  # updater.Update that can be installed
        self.update_setup = ""  # downloaded and verified, ready to run

        self.model = ResultsModel(self)
        self.proxy = FilterProxy(self)
        self.proxy.setSourceModel(self.model)

        root = QWidget()
        page = QVBoxLayout(root)
        page.setContentsMargins(24, 20, 24, 16)
        page.setSpacing(16)
        page.addLayout(self._build_header())
        page.addLayout(self._build_cards())
        page.addLayout(self._build_toolbar())
        page.addWidget(self._build_results(), 1)
        page.addLayout(self._build_footer())
        self.setCentralWidget(root)

        self._build_shortcuts()
        self.model.totalsChanged.connect(self.update_totals)
        self.apply_theme()
        app = QApplication.instance()
        if hasattr(app.styleHints(), "colorSchemeChanged"):
            app.styleHints().colorSchemeChanged.connect(lambda *_: QTimer.singleShot(0, self.apply_theme))

        geometry = self.settings.value("geometry")
        if geometry is not None:
            self.restoreGeometry(geometry)
        self.update_totals()
        self._set_busy(False)

    # -- building -------------------------------------------------------------
    def _build_header(self):
        titles = QVBoxLayout()
        titles.setSpacing(2)
        name_row = QHBoxLayout()
        name_row.setSpacing(8)
        name_row.addWidget(_label("AppData Cleaner", "title"))
        self.version_label = _label(f"v{VERSION}", "muted")
        name_row.addWidget(self.version_label, 0, Qt.AlignBottom)
        name_row.addStretch()
        titles.addLayout(name_row)
        titles.addWidget(_label("Finds cache, temp, log and crash-dump folders and files "
                                "in Roaming, Local and LocalLow.", "subtitle"))

        self.depth_combo = QComboBox()
        for d in self.DEPTHS:
            self.depth_combo.addItem("All levels" if d == 0 else f"{d} level{'s' if d > 1 else ''} deep", d)
        saved = int(self.settings.value("depth", 0))
        self.depth_combo.setCurrentIndex(self.DEPTHS.index(saved) if saved in self.DEPTHS else 0)
        self.depth_combo.setToolTip("How deep inside each AppData folder to look")
        self.depth_combo.setMinimumWidth(150)

        self.scan_btn = QPushButton("Scan")
        self.scan_btn.setObjectName("primary")
        self.scan_btn.setToolTip("Scan (F5)")
        self.scan_btn.setMinimumWidth(110)
        self.scan_btn.clicked.connect(self.toggle_scan)

        row = QHBoxLayout()
        row.addLayout(titles, 1)
        row.addWidget(_label("Search depth", "muted"))
        row.addWidget(self.depth_combo)
        row.addSpacing(8)
        row.addWidget(self.scan_btn)
        return row

    def _build_cards(self):
        self.found_card = StatCard("Junk found", accent=True)
        self.selected_card = StatCard("Selected")
        self.scan_card = StatCard("Last scan")
        row = QHBoxLayout()
        row.setSpacing(12)
        for c in (self.found_card, self.selected_card, self.scan_card):
            row.addWidget(c, 1)
        return row

    def _build_toolbar(self):
        self.filter_edit = QLineEdit()
        self.filter_edit.setPlaceholderText("Filter by name or path   (Ctrl+F)")
        self.filter_edit.setClearButtonEnabled(True)
        self.filter_edit.setMaximumWidth(420)
        self.filter_edit.textChanged.connect(self._on_filter)

        self.kind_group = QButtonGroup(self)
        kinds = QHBoxLayout()
        kinds.setSpacing(0)
        for i, (text, kind) in enumerate((("All", None), ("Folders", "dir"), ("Files", "file"))):
            b = QPushButton(text)
            b.setObjectName("segment")
            b.setCheckable(True)
            b.setProperty("first", i == 0)
            b.setProperty("last", i == 2)
            b.setProperty("kind", kind)
            b.setChecked(i == 0)
            self.kind_group.addButton(b, i)
            kinds.addWidget(b)
        self.kind_group.idClicked.connect(self._on_kind)

        self.age_combo = QComboBox()
        for text, days in self.AGES:
            self.age_combo.addItem(text, days)
        self.age_combo.setToolTip("Only show items where nothing inside changed for this long")
        self.age_combo.currentIndexChanged.connect(
            lambda _i: self.proxy.set_min_age(self.age_combo.currentData()))

        self.select_all_btn = QPushButton("Select all")
        self.select_all_btn.setObjectName("flat")
        self.select_all_btn.setToolTip("Tick every item shown")
        self.select_all_btn.clicked.connect(self.select_all)
        self.deselect_all_btn = QPushButton("Select none")
        self.deselect_all_btn.setObjectName("flat")
        self.deselect_all_btn.clicked.connect(self.deselect_all)

        row = QHBoxLayout()
        row.setSpacing(10)
        row.addWidget(self.filter_edit, 1)
        row.addLayout(kinds)
        row.addWidget(self.age_combo)
        row.addStretch()
        row.addWidget(self.select_all_btn)
        row.addWidget(self.deselect_all_btn)
        return row

    def _build_results(self):
        self.table = QTableView()
        self.table.setModel(self.proxy)
        self.table.setSortingEnabled(True)
        self.table.sortByColumn(COL_SIZE, Qt.DescendingOrder)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.table.setShowGrid(False)
        self.table.setWordWrap(False)
        self.table.setTextElideMode(Qt.ElideMiddle)
        self.table.setMouseTracking(True)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(38)
        h = self.table.horizontalHeader()
        h.setHighlightSections(False)
        h.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        h.setSectionResizeMode(COL_CHECK, QHeaderView.Fixed)
        h.setSectionResizeMode(COL_NAME, QHeaderView.Interactive)
        h.setSectionResizeMode(COL_LOCATION, QHeaderView.Stretch)
        h.setSectionResizeMode(COL_CHANGED, QHeaderView.Interactive)
        h.setSectionResizeMode(COL_FILES, QHeaderView.Interactive)
        h.setSectionResizeMode(COL_SIZE, QHeaderView.Fixed)
        self.table.setColumnWidth(COL_CHECK, 40)
        self.table.setColumnWidth(COL_NAME, 220)
        self.table.setColumnWidth(COL_CHANGED, 130)
        self.table.setColumnWidth(COL_FILES, 80)
        self.table.setColumnWidth(COL_SIZE, 130)
        self.table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._context_menu)
        self.table.doubleClicked.connect(lambda idx: self.open_location(idx))

        table_card = QFrame()
        table_card.setObjectName("tableCard")
        lay = QVBoxLayout(table_card)
        lay.setContentsMargins(1, 1, 1, 1)
        lay.addWidget(self.table)

        empty = QWidget()
        el = QVBoxLayout(empty)
        el.addStretch()
        self.empty_glyph = _label("🧹", "emptyGlyph")
        self.empty_title = _label("", "emptyTitle")
        self.empty_text = _label("", "muted")
        for w in (self.empty_glyph, self.empty_title, self.empty_text):
            w.setAlignment(Qt.AlignCenter)
            el.addWidget(w)
        el.addStretch()
        empty_card = QFrame()
        empty_card.setObjectName("tableCard")
        QVBoxLayout(empty_card).addWidget(empty)

        self.stack = QStackedWidget()
        self.stack.addWidget(empty_card)
        self.stack.addWidget(table_card)
        return self.stack

    def _build_footer(self):
        self.progress_bar = QProgressBar()
        self.progress_bar.setTextVisible(False)
        self.progress_bar.setFixedWidth(160)
        self.status_label = _label("Ready", "status")
        self.status_label.setMinimumWidth(100)

        self.update_btn = QPushButton("Check for updates")
        self.update_btn.setObjectName("flat")
        self.update_btn.clicked.connect(self._on_update_button)

        self.permanent_box = QCheckBox("Delete permanently")
        self.permanent_box.setToolTip("Skip the Recycle Bin. Use this when items are too large "
                                      "or their paths too long for the Recycle Bin.")
        self.permanent_box.toggled.connect(self._update_delete_button)

        self.delete_btn = QPushButton("Move to Recycle Bin")
        self.delete_btn.setObjectName("danger")
        self.delete_btn.setToolTip("Delete the ticked items (Del)")
        self.delete_btn.clicked.connect(self.start_delete)

        row = QHBoxLayout()
        row.setSpacing(12)
        row.addWidget(self.progress_bar)
        row.addWidget(self.status_label, 1)
        row.addWidget(self.update_btn)
        row.addWidget(self.permanent_box)
        row.addWidget(self.delete_btn)
        return row

    def _build_shortcuts(self):
        QShortcut(QKeySequence(Qt.Key_F5), self, self.start_scan)
        QShortcut(QKeySequence(Qt.Key_Escape), self, self.stop)
        QShortcut(QKeySequence.Find, self, lambda: (self.filter_edit.setFocus(), self.filter_edit.selectAll()))
        QShortcut(QKeySequence.Delete, self.table, self.start_delete, context=Qt.WidgetShortcut)
        QShortcut(QKeySequence(Qt.Key_Space), self.table, self.toggle_selected_rows, context=Qt.WidgetShortcut)

    def apply_theme(self):
        forced = os.environ.get("APPDATA_CLEANER_THEME", "").lower()
        dark = {"dark": True, "light": False}.get(forced)
        tokens = theme.apply(QApplication.instance(), dark)
        self.table.setItemDelegateForColumn(
            COL_SIZE, SizeDelegate(QColor(tokens.accent), QColor(tokens.surface_alt), self.table))
        theme.set_dark_title_bar(self, tokens.dark)

    # -- state --------------------------------------------------------------
    def _scanning(self):
        return bool(self.scan_worker and self.scan_worker.isRunning())

    def _deleting(self):
        return bool(self.delete_worker and self.delete_worker.isRunning())

    def _set_busy(self, busy):
        scanning = self._scanning()
        deleting = self._deleting()
        self.scan_btn.setText("Stop" if scanning or deleting else "Scan")
        self.scan_btn.setToolTip("Stop the scan (Esc)" if scanning
                                 else "Stop deleting (Esc)" if deleting else "Scan (F5)")
        self.scan_btn.setEnabled(True)
        self.permanent_box.setEnabled(not deleting)
        self.depth_combo.setEnabled(not busy)
        has_rows = self.model.rowCount() > 0
        self.select_all_btn.setEnabled(not busy and has_rows)
        self.deselect_all_btn.setEnabled(not busy and has_rows)
        self.progress_bar.setVisible(busy)
        self._update_delete_button()

    def _update_delete_button(self, *_):
        busy = self._scanning() or self._deleting()
        self.delete_btn.setText("Delete permanently" if self.permanent_box.isChecked() else "Move to Recycle Bin")
        self.delete_btn.setEnabled(not busy and self.model.checked_count > 0)

    def _show_empty(self, title, text, glyph="🧹"):
        self.empty_glyph.setText(glyph)
        self.empty_title.setText(title)
        self.empty_text.setText(text)
        self.stack.setCurrentIndex(0)

    def _refresh_view(self):
        if self.model.rowCount():
            self.stack.setCurrentIndex(1)
        elif self._scanning():
            self._show_empty("Scanning…", "Results appear here as soon as they are found.", "🔎")
        elif self.last_scan is None:
            self._show_empty("Nothing scanned yet", "Press Scan (F5) to look for junk in your AppData folders.")
        else:
            self._show_empty("Nothing to clean", "No cache, temp, log or crash-dump items were found.", "✨")

    def update_totals(self):
        m = self.model
        n = m.rowCount()
        files = n - m.dir_count
        self.found_card.set(human(m.total_bytes) if n else "—",
                            f"{n:,} items · {plural(m.dir_count, 'folder')}, {plural(files, 'file')}" if n else "No results yet")
        pct = f" · {m.checked_bytes / m.total_bytes:.0%} of found" if m.total_bytes and m.checked_count else ""
        self.selected_card.set(human(m.checked_bytes) if m.checked_count else "—",
                               f"{m.checked_count:,} items{pct}" if m.checked_count else "Tick items to clean them")
        if self.last_scan:
            secs, dirs, errors, stopped = self.last_scan
            detail = f"{dirs:,} folders checked"
            if errors:
                detail += f" · {errors:,} unreadable"
            self.scan_card.set(f"{secs:.1f} s" + (" (stopped)" if stopped else ""), detail)
        elif not self._scanning():
            self.scan_card.set("—", "Not scanned yet")
        self._update_delete_button()
        self._refresh_view()

    # -- scanning -------------------------------------------------------------
    def toggle_scan(self):
        if self._scanning() or self._deleting():
            self.stop()
        else:
            self.start_scan()

    def stop(self):
        """Stop whatever is running: the scan or the delete."""
        self.stop_scan()
        if self._deleting():
            self.delete_worker.stop()
            self.scan_btn.setEnabled(False)
            self.status_label.setText("Stopping…")

    def start_scan(self):
        if self._scanning() or self._deleting():
            return
        bases = default_bases()
        max_depth = self.depth_combo.currentData()
        self.settings.setValue("depth", max_depth)
        self.model.bases = bases
        self.model.clear()
        self.progress_bar.setRange(0, 0)  # busy indicator
        self.status_label.setText("Starting scan…")
        self.scan_card.set("…", "Scanning")
        self._scan_started = time.perf_counter()

        self.scan_worker = ScanWorker(bases, max_depth)
        self.scan_worker.items_found.connect(self.model.add)
        self.scan_worker.current_path.connect(self._show_current_path)
        self.scan_worker.finished.connect(self.scan_finished)
        self.scan_worker.start()
        self._set_busy(True)
        self._refresh_view()

    def stop_scan(self):
        if self._scanning():
            self.scan_worker.stop()
            self.status_label.setText("Stopping…")

    def _show_current_path(self, path):
        dirs = self.scan_worker.stats.dirs_scanned if self.scan_worker else 0
        elapsed = time.perf_counter() - self._scan_started
        self.scan_card.set(f"{elapsed:.0f} s", f"{dirs:,} folders checked")
        metrics = self.status_label.fontMetrics()
        text = metrics.elidedText(f"Scanning {path}", Qt.ElideMiddle, max(200, self.status_label.width()))
        self.status_label.setText(text)
        self.status_label.setToolTip(path)

    def scan_finished(self, total_count):
        w = self.scan_worker
        stats = w.stats
        self.scan_worker.wait()
        self.last_scan = (stats.seconds, stats.dirs_scanned, stats.errors, w.stopped)
        msg = f"{'Scan stopped' if w.stopped else 'Scan completed'} in {stats.seconds:.1f} s. Found {total_count} items"
        if stats.errors:
            msg += f" ({stats.errors} could not be read)"
        self.status_label.setText(msg)
        self.status_label.setToolTip("")
        self._set_busy(False)
        self.update_totals()

    # -- selection ------------------------------------------------------------
    def _visible_rows(self):
        return [self.proxy.mapToSource(self.proxy.index(r, 0)).row() for r in range(self.proxy.rowCount())]

    def select_all(self):
        self.model.set_checked(self._visible_rows(), True)

    def deselect_all(self):
        self.model.set_checked(range(self.model.rowCount()), False)

    def _selected_source_rows(self):
        return sorted({self.proxy.mapToSource(i).row() for i in self.table.selectionModel().selectedRows()})

    def toggle_selected_rows(self):
        rows = self._selected_source_rows()
        if rows:
            check = not all(self.model.rows[r].checked for r in rows)
            self.model.set_checked(rows, check)

    def _on_filter(self, text):
        self.proxy.set_text(text)

    def _on_kind(self, button_id):
        self.proxy.set_kind(self.kind_group.button(button_id).property("kind"))

    # -- context menu ---------------------------------------------------------
    def _context_menu(self, pos):
        index = self.table.indexAt(pos)
        if not index.isValid():
            return
        rows = self._selected_source_rows() or [self.proxy.mapToSource(index).row()]
        path = self.proxy.data(index, PATH_ROLE)
        menu = QMenu(self)
        menu.addAction("Show in File Explorer", lambda: self.open_location(index))
        menu.addAction("Copy path", lambda: QApplication.clipboard().setText(
            "\n".join(self.model.rows[r].path for r in rows)))
        menu.addSeparator()
        menu.addAction("Tick" + (f" {len(rows)} items" if len(rows) > 1 else ""),
                       lambda: self.model.set_checked(rows, True))
        menu.addAction("Untick" + (f" {len(rows)} items" if len(rows) > 1 else ""),
                       lambda: self.model.set_checked(rows, False))
        menu.setToolTip(path)
        menu.exec(self.table.viewport().mapToGlobal(pos))

    def open_location(self, index):
        path = self.proxy.data(index, PATH_ROLE)
        if not path:
            return
        if sys.platform == "win32":
            subprocess.Popen(f'explorer /select,"{path}"')
        else:
            QDesktopServices.openUrl(QUrl.fromLocalFile(os.path.dirname(path)))

    # -- deleting -------------------------------------------------------------
    def start_delete(self):
        if self._scanning() or self._deleting():
            return
        paths = self.model.checked_paths()
        if not paths:
            return
        permanent = self.permanent_box.isChecked()
        size = human(self.model.checked_bytes)
        notes = []
        visible = set(self._visible_rows())
        hidden = sum(r.checked and i not in visible for i, r in enumerate(self.model.rows))
        if hidden:
            notes.append(f"{plural(hidden, 'ticked item')} not shown by the current filter will be deleted too.")
        risky = sum(r.checked and r.caution for r in self.model.rows)
        if risky:
            notes.append(f"{plural(risky, 'ticked item')} marked “{CAUTION_LABEL}”: deleting "
                         "can lose app settings or sign you out.")
        box = QMessageBox(self)
        box.setWindowTitle("Delete permanently" if permanent else "Move to Recycle Bin")
        if permanent:
            box.setIcon(QMessageBox.Warning)
            box.setText(f"Permanently delete {len(paths):,} items ({size})?")
            notes.insert(0, "They will not go to the Recycle Bin. This cannot be undone.")
        else:
            box.setIcon(QMessageBox.Question)
            box.setText(f"Move {len(paths):,} items ({size}) to the Recycle Bin?")
            notes.insert(0, "You can restore them from the Recycle Bin until you empty it. "
                            "Anything Windows cannot recycle is left where it is.")
        box.setInformativeText("\n\n".join(notes))
        box.setStandardButtons(QMessageBox.Yes | QMessageBox.Cancel)
        box.setDefaultButton(QMessageBox.Cancel)
        box.button(QMessageBox.Yes).setText("Delete" if permanent else "Move to Recycle Bin")
        if box.exec() != QMessageBox.Yes:
            return

        self.progress_bar.setRange(0, len(paths))
        self.progress_bar.setValue(0)
        self.status_label.setText(f"Deleting {len(paths):,} items…")
        self.delete_worker = DeleteWorker(paths, permanent)
        self.delete_worker.progress.connect(self.progress_bar.setValue)
        self.delete_worker.current_path.connect(self._show_deleting)
        self.delete_worker.finished.connect(self.deletion_finished)
        self.delete_worker.start()
        self._set_busy(True)

    def _show_deleting(self, path):
        if not self.delete_worker.stopped:
            text = self.status_label.fontMetrics().elidedText(
                f"Deleting {path}", Qt.ElideMiddle, max(200, self.status_label.width()))
            self.status_label.setText(text)

    def deletion_finished(self, results):
        worker = self.delete_worker
        worker.wait()
        before = {r.path: r.size for r in self.model.rows}
        # what is really gone, including the removed part of a half-deleted folder
        freed = sum(max(0, before.get(r.path, 0) - (r.left.size if r.left else 0)) for r in results)
        gone = sum(r.left is None for r in results)
        busy_temp = [r for r in results if r.left and r.expected]
        failed = [r for r in results if r.left and not r.expected and r.reason != cleaner.STOPPED]
        self.model.apply_results(results)
        self._set_busy(False)

        msg = "Stopped. " if worker.stopped else ""
        if not gone and not freed:
            msg += "Nothing was deleted."
        elif worker.permanent:
            msg += f"Freed {human(freed)}. Deleted {plural(gone, 'item')}."
        else:
            msg += (f"Moved {human(freed)} to the Recycle Bin ({plural(gone, 'item')}). "
                    "Empty it to free the space.")
        if busy_temp:
            msg += f" Temp files in use were kept ({human(sum(r.left.size for r in busy_temp))})."
        if failed:
            msg += f" {len(failed):,} could not be fully deleted."
        self.status_label.setText(msg)
        self.status_label.setToolTip(msg)
        self.update_totals()
        if failed:
            box = QMessageBox(self)
            box.setIcon(QMessageBox.Warning)
            box.setWindowTitle("Some items were not deleted")
            box.setText(f"{plural(len(failed), 'item')} could not be fully deleted and "
                        f"{'stays' if len(failed) == 1 else 'stay'} ticked in the list.")
            tips = ["Files may be in use by a running app. Close it and try again."]
            if not worker.permanent:
                tips.append("Tick “Delete permanently” for items the Recycle Bin refuses.")
            if sys.platform == "win32" and not is_admin():
                tips.append("Protected files may need the app to be run as administrator.")
            box.setInformativeText(" ".join(tips))
            box.setDetailedText("\n".join(f"{r.path}\n    {r.reason}" for r in failed))
            box.exec()

    # -- updates --------------------------------------------------------------
    def _updating(self):
        return bool(self.update_worker and self.update_worker.isRunning())

    def _set_update_button(self, text, enabled=True, highlight=False):
        self.update_btn.setText(text)
        self.update_btn.setEnabled(enabled)
        name = "update" if highlight else "flat"
        if self.update_btn.objectName() != name:
            self.update_btn.setObjectName(name)
            self.update_btn.style().unpolish(self.update_btn)
            self.update_btn.style().polish(self.update_btn)

    def _on_update_button(self):
        if self.update_setup:
            self.install_update()
        elif self.available:
            self.offer_update()
        else:
            self.check_for_updates(asked=True)

    def check_for_updates(self, asked=False):
        """Ask GitHub for a newer version. Only says so if there is none when `asked`."""
        if self._updating():
            return
        self._set_update_button("Checking…", enabled=False)
        self.update_worker = UpdateCheckWorker()
        self._update_asked = asked
        self.update_worker.done.connect(self._update_checked)
        self.update_worker.start()

    def _update_checked(self, update, error):
        self.update_worker.wait()
        asked = self._update_asked
        self.available = update
        self.update_btn.setToolTip(error)
        if update:
            self._set_update_button(f"Update to v{update.version}", highlight=True)
            if asked:
                self.offer_update()
        elif not asked:
            self._set_update_button("Check for updates")
        else:
            self._set_update_button("Couldn’t check. Try again" if error else "Up to date")

    def clean_up_update(self):
        if not self._updating() and not self.update_setup:
            updater.clean_up()

    def offer_update(self):
        installed = updater.is_installed()
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Information)
        box.setWindowTitle("Update available")
        box.setText(f"AppData Cleaner v{self.available.version} is available. You have v{VERSION}.")
        box.setInformativeText(
            f"The app downloads it ({human(self.available.size)}), closes, and opens again updated." if installed else
            "This copy was not installed with the setup, so it cannot update itself. "
            "Download the new version from GitHub instead.")
        box.setStandardButtons(QMessageBox.Yes | QMessageBox.Cancel)
        box.setDefaultButton(QMessageBox.Yes)
        box.button(QMessageBox.Yes).setText("Update now" if installed else "Open download page")
        box.button(QMessageBox.Cancel).setText("Later")
        if box.exec() != QMessageBox.Yes:
            return
        if installed:
            self.download_update()
        else:
            QDesktopServices.openUrl(QUrl(updater.RELEASES_URL))

    def download_update(self):
        if self._updating():
            return
        self._set_update_button("Downloading… 0%", enabled=False)
        self.update_worker = UpdateDownloadWorker(self.available)
        self.update_worker.progress.connect(self._update_progress)
        self.update_worker.done.connect(self._update_downloaded)
        self.update_worker.start()

    def _update_progress(self, percent):
        self._set_update_button(f"Downloading… {percent}%", enabled=False)

    def _update_downloaded(self, setup, error):
        self.update_worker.wait()
        self.update_setup = setup
        if not setup:
            self._update_failed(error)
        elif self._scanning() or self._deleting() or QApplication.activeModalWidget():
            self._set_update_button("Restart to update", highlight=True)  # when the user is ready
        else:
            self.install_update()

    def _update_failed(self, error):
        self._set_update_button(f"Update to v{self.available.version}", highlight=True)
        self.update_btn.setToolTip(error)
        self.status_label.setText(f"The update could not be installed: {error}")

    def install_update(self):
        if self._deleting():
            self.status_label.setText("Wait for the delete to finish, or stop it, before updating.")
            return
        try:
            updater.launch(self.update_setup)
        except OSError as e:
            self.update_setup = ""
            self._update_failed(str(e))
            return
        self.close()  # the setup is waiting for this, and starts the new version

    # -- window -------------------------------------------------------------
    def closeEvent(self, event):
        self.settings.setValue("geometry", self.saveGeometry())
        if self._scanning():
            self.scan_worker.stop()
            self.scan_worker.wait(3000)
        if self._deleting():
            self.delete_worker.stop()
            self.delete_worker.wait()
        if self._updating():
            if isinstance(self.update_worker, UpdateDownloadWorker):
                self.update_worker.stop()
            # a stalled connection must not keep the app open
            if not self.update_worker.wait(3000):
                self.update_worker.terminate()
                self.update_worker.wait(1000)
        super().closeEvent(event)


# ------------------------------------------------------------------ startup

def is_admin():
    try:
        return ctypes.windll.shell32.IsUserAnAdmin()
    except Exception:
        return False


def app_icon() -> QIcon:
    """icon.ico next to this file, or inside the PyInstaller bundle."""
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    icon = QIcon()
    for name in ("icon.ico", "icon.png"):
        path = os.path.join(base, name)
        if os.path.exists(path):
            icon.addFile(path)
    return icon


def make_app() -> QApplication:
    app = QApplication.instance() or QApplication(sys.argv)
    app.setApplicationName("AppData Cleaner")
    app.setWindowIcon(app_icon())  # title bar, taskbar and every dialog
    return app


APP_ID = "LidoFen.AppDataCleaner"


def set_window_app_id(window) -> bool:
    """Give the window its own taskbar button and icon.

    The process-wide SetCurrentProcessExplicitAppUserModelID is ignored when
    Python comes from the Microsoft Store (a packaged app): Windows then groups
    the window under "Python 3.12 (Windowed)" with Python's icon. Setting the
    ID on the window itself (PKEY_AppUserModel_ID) works for any Python.
    Must run before the window is first shown.
    """
    if sys.platform != "win32":
        return False
    try:
        from ctypes import wintypes

        class GUID(ctypes.Structure):
            _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD),
                        ("Data3", wintypes.WORD), ("Data4", ctypes.c_ubyte * 8)]

        def guid(d1, d2, d3, *d4):
            return GUID(d1, d2, d3, (ctypes.c_ubyte * 8)(*d4))

        class PROPERTYKEY(ctypes.Structure):
            _fields_ = [("fmtid", GUID), ("pid", wintypes.DWORD)]

        class PROPVARIANT(ctypes.Structure):
            _fields_ = [("vt", wintypes.USHORT), ("r1", wintypes.WORD), ("r2", wintypes.WORD),
                        ("r3", wintypes.WORD), ("pwszVal", ctypes.c_wchar_p), ("pad", ctypes.c_void_p)]

        iid_property_store = guid(0x886D8EEB, 0x8CF2, 0x4446, 0x8D, 0x02, 0xCD, 0xBA, 0x1D, 0xBD, 0xCF, 0x99)
        pkey_app_id = PROPERTYKEY(guid(0x9F4C2855, 0x9F79, 0x4B39,
                                       0xA8, 0xD0, 0xE1, 0xD4, 0x2D, 0xE1, 0xD5, 0xF3), 5)
        store = ctypes.c_void_p()
        shell32 = ctypes.windll.shell32
        shell32.SHGetPropertyStoreForWindow.argtypes = [wintypes.HWND, ctypes.POINTER(GUID),
                                                       ctypes.POINTER(ctypes.c_void_p)]
        hr = shell32.SHGetPropertyStoreForWindow(int(window.winId()), ctypes.byref(iid_property_store),
                                                 ctypes.byref(store))
        if hr != 0 or not store:
            return False
        vtable = ctypes.cast(ctypes.cast(store, ctypes.POINTER(ctypes.c_void_p))[0],
                             ctypes.POINTER(ctypes.c_void_p))
        HRESULT = ctypes.c_long
        set_value = ctypes.WINFUNCTYPE(HRESULT, ctypes.c_void_p, ctypes.POINTER(PROPERTYKEY),
                                       ctypes.POINTER(PROPVARIANT))(vtable[6])
        commit = ctypes.WINFUNCTYPE(HRESULT, ctypes.c_void_p)(vtable[7])
        release = ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(vtable[2])
        value = PROPVARIANT(vt=31, pwszVal=APP_ID)  # VT_LPWSTR
        try:
            hr = set_value(store, ctypes.byref(pkey_app_id), ctypes.byref(value))
            if hr == 0:
                hr = commit(store)
        finally:
            release(store)
        return hr == 0
    except Exception:
        return False


def main():
    if sys.platform == "win32":
        try:  # own taskbar entry and icon instead of python.exe's
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)
        except Exception:
            pass
    app = make_app()
    window = MainWindow()
    set_window_app_id(window)  # before show(): the taskbar button is made then
    window.show()
    if getattr(sys, "frozen", False):  # not when run from source
        window.check_for_updates()
        QTimer.singleShot(20_000, window.clean_up_update)  # the setup that opened us has ended by then
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
