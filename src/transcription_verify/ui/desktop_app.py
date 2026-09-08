#!/usr/bin/env python3
"""Transcription Verify — pure offline desktop app (PySide6 widgets only).

No QtWebEngine / HTML. Review typed Devanagari against the manuscript scan,
Accept / Hard-ink / Fix regions, save corrections. Portable .exe friendly.
"""

from __future__ import annotations

import json
import sys
import traceback
from pathlib import Path

from PySide6.QtCore import QObject, QRectF, QThread, Qt, Signal, Slot, QUrl
from PySide6.QtGui import (
    QAction,
    QColor,
    QDesktopServices,
    QFont,
    QImage,
    QKeySequence,
    QPainter,
    QPen,
    QPixmap,
    QShortcut,
    QTextCharFormat,
    QTextCursor,
)
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QCheckBox,
    QFileDialog,
    QFormLayout,
    QGraphicsPixmapItem,
    QGraphicsRectItem,
    QGraphicsScene,
    QGraphicsView,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QRadioButton,
    QSplitter,
    QStatusBar,
    QTextEdit,
    QToolBar,
    QVBoxLayout,
    QWidget,
    QProgressBar,
)

from transcription_verify.app_paths import (
    bundle_root,
    writable_root,
    resolve_sample_scan,
    resolve_sample_typed,
)
from transcription_verify.core.engine import (
    apply_session_to_verify_files,
    build_regions,
    flag_suspects,
    materialize_region_assets,
    render_isolated_region_image,
    run_verify,
    save_corrections_payload,
    write_verify_js,
)

ROOT = writable_root()
BUNDLE = bundle_root()


# ── helpers ──────────────────────────────────────────────────────────────────

def load_pixmap(path: Path | str | None) -> QPixmap:
    if not path:
        return QPixmap()
    p = Path(path)
    if not p.is_absolute():
        cand = ROOT / p
        if cand.exists():
            p = cand
        else:
            cand2 = BUNDLE / p
            if cand2.exists():
                p = cand2
    if not p.exists():
        return QPixmap()
    return QPixmap(str(p))


def crop_pixmap(src: QPixmap, bbox: list[int], canvas_w: int, canvas_h: int, pad: int = 0) -> QPixmap:
    """Crop using canvas (full-res) coords mapped onto whatever pixmap size we have."""
    if src.isNull() or not bbox or canvas_w <= 0 or canvas_h <= 0:
        return QPixmap()
    x0, y0, x1, y1 = [int(v) for v in bbox]
    sx = src.width() / canvas_w
    sy = src.height() / canvas_h
    rx = max(0, int((x0 - pad) * sx))
    ry = max(0, int((y0 - pad) * sy))
    rw = max(1, int((x1 - x0 + 2 * pad) * sx))
    rh = max(1, int((y1 - y0 + 2 * pad) * sy))
    return src.copy(rx, ry, min(rw, src.width() - rx), min(rh, src.height() - ry))


def make_aligned_rendered_pixmap(text: str, w: int = 240, h: int = 96) -> QPixmap:
    """Render region text in complete isolation on manuscript parchment — zero neighbor bleeding."""
    try:
        img = render_isolated_region_image(text, target_w=w, target_h=h)
        data = img.tobytes("raw", "RGB")
        qimg = QImage(data, img.width, img.height, img.width * 3, QImage.Format_RGB888)
        return QPixmap.fromImage(qimg)
    except Exception:
        pm = QPixmap(max(60, w), max(40, h))
        pm.fill(QColor("#f4ede1"))
        p = QPainter(pm)
        f = QFont("Noto Serif Devanagari")
        if not f.exactMatch():
            f = QFont("Sanskrit 2003")
        f.setPixelSize(max(18, int(h * 0.55)))
        p.setFont(f)
        p.setPen(QColor("#241a12"))
        p.drawText(pm.rect(), Qt.AlignCenter, text or "?")
        p.end()
        return pm


def make_expected_pixmap(text: str, w: int = 200, h: int = 96) -> QPixmap:
    pm = QPixmap(w, h)
    pm.fill(QColor("#ffffff"))
    painter = QPainter(pm)
    font = QFont("Noto Serif Devanagari")
    if not font.exactMatch():
        font = QFont("FreeSerif")
    font.setPixelSize(42)
    painter.setFont(font)
    painter.setPen(QColor("#1e1812"))
    painter.drawText(pm.rect(), Qt.AlignCenter, text or "?")
    painter.end()
    return pm


# ── scan view (landscape manuscript) ─────────────────────────────────────────

class ScanView(QGraphicsView):
    regionClicked = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        self.setDragMode(QGraphicsView.ScrollHandDrag)
        self.setTransformationAnchor(QGraphicsView.AnchorUnderMouse)
        self.setResizeAnchor(QGraphicsView.AnchorViewCenter)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.setMinimumHeight(280)
        self._scene = QGraphicsScene(self)
        self.setScene(self._scene)
        self._pix_item: QGraphicsPixmapItem | None = None
        self._boxes: dict[str, QGraphicsRectItem] = {}
        self._active: str | None = None
        # Scale: bbox coords are always in canvas (full-res) space
        self._canvas = (1, 1)
        self._img_size = (1, 1)

    def wheelEvent(self, event):
        factor = 1.12 if event.angleDelta().y() > 0 else 1 / 1.12
        self.scale(factor, factor)

    def _map_bbox(self, bbox: list[int]) -> QRectF:
        """Map full-res canvas bbox → pixmap/scene pixels (keeps tags aligned)."""
        x0, y0, x1, y1 = [float(v) for v in bbox]
        cw, ch = self._canvas
        iw, ih = self._img_size
        sx = iw / max(1.0, cw)
        sy = ih / max(1.0, ch)
        return QRectF(x0 * sx, y0 * sy, max(2.0, (x1 - x0) * sx), max(2.0, (y1 - y0) * sy))

    def set_image(self, pm: QPixmap, canvas_w: int, canvas_h: int) -> None:
        self._scene.clear()
        self._boxes.clear()
        self._pix_item = None
        self._active = None
        self._canvas = (max(1, int(canvas_w)), max(1, int(canvas_h)))
        if pm.isNull():
            self._img_size = (1, 1)
            return
        self._img_size = (pm.width(), pm.height())
        self._pix_item = self._scene.addPixmap(pm)
        self._scene.setSceneRect(QRectF(pm.rect()))
        self.fit_landscape()

    def fit_landscape(self) -> None:
        """Fit full page width — best for horizontal hastprat pages."""
        if not self._pix_item:
            return
        self.resetTransform()
        self.fitInView(self._scene.sceneRect(), Qt.KeepAspectRatio)

    def set_regions(self, regions: list[dict], active_id: str | None) -> None:
        for item in list(self._boxes.values()):
            self._scene.removeItem(item)
        self._boxes.clear()
        if not self._pix_item:
            return
        for r in regions:
            if r.get("accepted") and r.get("id") != active_id:
                continue
            bbox = r.get("bbox") or [0, 0, 1, 1]
            rect = self._map_bbox(bbox)
            box = QGraphicsRectItem(rect)
            hot = r.get("id") == active_id
            color = QColor("#ff5533") if hot else QColor("#e07a5f")
            pen = QPen(color, 4.0 if hot else 2.0)
            box.setPen(pen)
            box.setBrush(QColor(255, 80, 50, 55 if hot else 25))
            box.setZValue(10)
            self._scene.addItem(box)
            self._boxes[r["id"]] = box
        self._active = active_id

    def focus_bbox(self, bbox: list[int], margin: float = 80.0) -> None:
        if not self._pix_item or not bbox:
            return
        rect = self._map_bbox(bbox).adjusted(-margin, -margin, margin, margin)
        self.fitInView(rect, Qt.KeepAspectRatio)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            sp = self.mapToScene(event.position().toPoint())
            # Prefer active / top-most hit
            hits = [
                rid for rid, box in self._boxes.items()
                if box.sceneBoundingRect().contains(sp)
            ]
            if hits:
                # smallest box (most specific akshara) wins
                hits.sort(key=lambda rid: self._boxes[rid].rect().width() * self._boxes[rid].rect().height())
                self.regionClicked.emit(hits[0])
                return
        super().mousePressEvent(event)


# ── worker ───────────────────────────────────────────────────────────────────

class VerifyWorker(QObject):
    progress = Signal(str)
    finished = Signal(dict)
    failed = Signal(str)

    def __init__(self, scan_path: str, typed_path: str, mode: str = "thorough"):
        super().__init__()
        self.scan_path = scan_path
        self.typed_path = typed_path
        self.mode = mode

    @Slot()
    def run(self) -> None:
        try:
            result = run_verify(
                scan_path=self.scan_path,
                typed_path=self.typed_path,
                out_dir=ROOT / "verify_out",
                progress_cb=lambda m: self.progress.emit(m),
                mode=self.mode,
            )
            self.finished.emit(result)
        except Exception:
            self.failed.emit(traceback.format_exc())


# ── main window ──────────────────────────────────────────────────────────────

class TranscriptionVerifyApp(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("Transcription Verify — Portable Desktop")
        self.resize(1480, 920)

        self.scan_path = resolve_sample_scan()
        self.typed_path = resolve_sample_typed()
        if not self.scan_path.exists():
            self.scan_path = None
        if not self.typed_path.exists():
            self.typed_path = None

        self.data: dict | None = None
        self.verify_mode = "thorough"
        self.region_order: list[str] = []
        self.region_pos = -1
        self.active_id: str | None = None
        self.fixes: dict[str, str] = {}
        self.hard_ink_ids: set[str] = set()
        self.undo_stack: list[dict] = []
        self.initial_total = 0
        self._scan_pm = QPixmap()
        self._rend_pm = QPixmap()
        self._canvas_wh = (1, 1)
        self._ak_spans: dict[str, tuple[int, int]] = {}  # id -> (start, end) in typed doc
        self._typed_dirty = True
        self._thread: QThread | None = None
        self._worker: VerifyWorker | None = None

        self._build_ui()
        self._bind_keys()
        self._update_path_labels()
        self._try_load_last()

    # —— UI construction ——

    def _build_ui(self) -> None:
        tb = QToolBar("Main")
        tb.setMovable(False)
        self.addToolBar(tb)

        def act(label, slot):
            a = QAction(label, self)
            a.triggered.connect(slot)
            tb.addAction(a)
            return a

        act("Open scan…", self.pick_scan)
        act("Open typed…", self.pick_typed)
        tb.addSeparator()
        self.act_run = act("Run verify", self.start_verify)
        act("Reload results", self.load_results)
        self.act_save = act("Save corrections", self.save_corrections)
        act("Export suspects…", self.export_suspects)
        tb.addSeparator()
        act("Quit", self.close)

        central = QWidget()
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(8, 8, 8, 8)
        root.setSpacing(6)

        path_row = QHBoxLayout()
        self.lbl_scan = QLabel()
        self.lbl_typed = QLabel()
        for lab in (self.lbl_scan, self.lbl_typed):
            lab.setTextInteractionFlags(Qt.TextSelectableByMouse)
        path_row.addWidget(QLabel("Scan:"))
        path_row.addWidget(self.lbl_scan, 1)
        path_row.addWidget(QLabel("Typed:"))
        path_row.addWidget(self.lbl_typed, 1)
        root.addLayout(path_row)

        ctrl = QHBoxLayout()
        self.btn_run = QPushButton("Run verify")
        self.btn_run.clicked.connect(self.start_verify)
        ctrl.addWidget(self.btn_run)

        mode_box = QGroupBox("Mode")
        mode_l = QHBoxLayout(mode_box)
        self.rb_thorough = QRadioButton("Thorough (no misses)")
        self.rb_pace = QRadioButton("Pace (faster skim)")
        self.rb_thorough.setChecked(True)
        self.mode_group = QButtonGroup(self)
        self.mode_group.addButton(self.rb_thorough)
        self.mode_group.addButton(self.rb_pace)
        self.rb_thorough.toggled.connect(self._on_mode_toggle)
        mode_l.addWidget(self.rb_thorough)
        mode_l.addWidget(self.rb_pace)
        ctrl.addWidget(mode_box)

        self.lbl_progress = QLabel("0 / 0")
        self.lbl_badge = QLabel("Thorough — clear every akshara")
        self.lbl_badge.setStyleSheet("color:#d4a373; font-weight:600;")
        ctrl.addWidget(self.lbl_badge)
        ctrl.addWidget(self.lbl_progress)

        self.chk_overlay = QCheckBox("Show ink tags on scan")
        self.chk_overlay.setChecked(True)
        self.chk_overlay.toggled.connect(self._refresh_scan_display)
        ctrl.addWidget(self.chk_overlay)

        btn_fit = QPushButton("Fit page")
        btn_fit.setToolTip("Show full landscape hastprat")
        btn_fit.clicked.connect(lambda: self.scan_view.fit_landscape())
        ctrl.addWidget(btn_fit)

        ctrl.addStretch(1)

        for text, slot, tip in (
            ("Prev (P)", lambda: self.go_region(-1), "Previous region"),
            ("Next (N)", lambda: self.go_region(1), "Next region"),
            ("Accept (A)", self.accept_current, "Typed text OK"),
            ("Hard ink (O)", self.hard_ink_current, "OK hard handwriting"),
            ("Undo (U)", self.undo_last, "Undo last action"),
            ("Save", self.save_corrections, "Write typed + session"),
        ):
            b = QPushButton(text)
            b.setToolTip(tip)
            b.clicked.connect(slot)
            ctrl.addWidget(b)
        root.addLayout(ctrl)

        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.progress.setVisible(False)
        root.addWidget(self.progress)

        # Vertical: landscape scan on top, typed + tools below
        main_split = QSplitter(Qt.Vertical)
        root.addWidget(main_split, 1)

        # —— TOP: full-width landscape manuscript ——
        top = QWidget()
        top_l = QVBoxLayout(top)
        top_l.setContentsMargins(0, 0, 0, 0)
        top_l.setSpacing(2)
        top_l.addWidget(QLabel("Hastprat scan (landscape) — wheel zoom · drag pan · click a red tag"))
        self.scan_view = ScanView()
        self.scan_view.regionClicked.connect(self.select_region)
        top_l.addWidget(self.scan_view, 1)
        main_split.addWidget(top)

        # —— BOTTOM: typed text | queue | detail ——
        bottom = QSplitter(Qt.Horizontal)
        main_split.addWidget(bottom)

        typed_wrap = QWidget()
        tw = QVBoxLayout(typed_wrap)
        tw.setContentsMargins(0, 0, 0, 0)
        tw.addWidget(QLabel("Typed manuscript text (highlights = review tags)"))
        self.typed_view = QTextEdit()
        self.typed_view.setReadOnly(True)
        self.typed_view.setFont(QFont("Noto Serif Devanagari", 15))
        self.typed_view.setLineWrapMode(QTextEdit.WidgetWidth)
        tw.addWidget(self.typed_view, 1)
        bottom.addWidget(typed_wrap)

        mid = QWidget()
        mid_l = QVBoxLayout(mid)
        mid_l.setContentsMargins(0, 0, 0, 0)
        mid_l.addWidget(QLabel("Review queue"))
        self.region_list = QListWidget()
        self.region_list.currentItemChanged.connect(self._on_list_select)
        mid_l.addWidget(self.region_list, 1)
        bottom.addWidget(mid)

        right = QWidget()
        right_l = QVBoxLayout(right)
        right_l.setContentsMargins(0, 0, 0, 0)
        right_l.addWidget(QLabel("Aligned crop (same box as red tag)"))
        crops = QHBoxLayout()
        self.img_scan = QLabel("Scan")
        self.img_rend = QLabel("Rendered")
        self.img_exp = QLabel("Expected")
        for lab in (self.img_scan, self.img_rend, self.img_exp):
            lab.setMinimumSize(160, 100)
            lab.setAlignment(Qt.AlignCenter)
            lab.setStyleSheet("background:#2a231c; border:1px solid #3a3228; border-radius:4px;")
            crops.addWidget(lab)
        right_l.addLayout(crops)

        self.lbl_meta = QLabel("—")
        self.lbl_meta.setWordWrap(True)
        self.lbl_meta.setStyleSheet("color:#a89884;")
        right_l.addWidget(self.lbl_meta)

        self.lbl_text = QLabel("")
        self.lbl_text.setFont(QFont("Noto Serif Devanagari", 26))
        self.lbl_text.setWordWrap(True)
        right_l.addWidget(self.lbl_text)

        form = QFormLayout()
        self.edit_fix = QLineEdit()
        self.edit_fix.setFont(QFont("Noto Serif Devanagari", 16))
        form.addRow("Correct typed text", self.edit_fix)
        right_l.addLayout(form)

        fix_row = QHBoxLayout()
        btn_fix = QPushButton("Apply fix (F)")
        btn_fix.clicked.connect(self.apply_fix)
        fix_row.addWidget(btn_fix)
        btn_acc = QPushButton("Accept (A)")
        btn_acc.clicked.connect(self.accept_current)
        fix_row.addWidget(btn_acc)
        right_l.addLayout(fix_row)
        right_l.addStretch(1)
        hint = QLabel(
            "Keys: N/P · A accept · O hard ink · F fix · U undo · Ctrl+S save\n"
            "Scan crop is always cut from the same red-box coordinates."
        )
        hint.setStyleSheet("color:#a89884; font-size:11px;")
        hint.setWordWrap(True)
        right_l.addWidget(hint)
        bottom.addWidget(right)

        main_split.setStretchFactor(0, 3)
        main_split.setStretchFactor(1, 2)
        main_split.setSizes([520, 360])
        bottom.setStretchFactor(0, 4)
        bottom.setStretchFactor(1, 2)
        bottom.setStretchFactor(2, 3)

        self.status = QStatusBar()
        self.setStatusBar(self.status)
        self.status.showMessage("Open scan + typed text, then Run verify.")
        self.resize(1600, 980)

    def _bind_keys(self) -> None:
        QShortcut(QKeySequence("N"), self, activated=lambda: self.go_region(1))
        QShortcut(QKeySequence("P"), self, activated=lambda: self.go_region(-1))
        QShortcut(QKeySequence("A"), self, activated=self.accept_current)
        QShortcut(QKeySequence("O"), self, activated=self.hard_ink_current)
        QShortcut(QKeySequence("F"), self, activated=self.apply_fix)
        QShortcut(QKeySequence("U"), self, activated=self.undo_last)
        QShortcut(QKeySequence("Ctrl+S"), self, activated=self.save_corrections)

    # —— paths / load ——

    def _update_path_labels(self) -> None:
        self.lbl_scan.setText(str(self.scan_path) if self.scan_path else "(none)")
        self.lbl_typed.setText(str(self.typed_path) if self.typed_path else "(none)")

    def pick_scan(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "Open manuscript scan", str(ROOT),
            "Images (*.jpg *.jpeg *.png *.tif *.tiff *.bmp);;All files (*)",
        )
        if path:
            self.scan_path = Path(path)
            self._update_path_labels()

    def pick_typed(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "Open typed text", str(ROOT), "Text (*.txt);;All files (*)",
        )
        if path:
            self.typed_path = Path(path)
            self._update_path_labels()

    def _try_load_last(self) -> None:
        vjson = ROOT / "verify_out" / "verify_data.json"
        if vjson.exists():
            self.status.showMessage("Found previous results — loading…")
            self.load_results()

    def load_results(self) -> None:
        out = ROOT / "verify_out"
        apply_session_to_verify_files(out)
        vjson = out / "verify_data.json"
        if not vjson.exists():
            QMessageBox.information(self, "No results", "Run verify first.")
            return
        try:
            self.data = json.loads(vjson.read_text(encoding="utf-8"))
        except Exception as exc:
            QMessageBox.critical(self, "Load failed", str(exc))
            return
        thr = self.data.get("thresholds") or {}
        self.verify_mode = thr.get("mode") or "thorough"
        self.rb_thorough.blockSignals(True)
        self.rb_pace.blockSignals(True)
        self.rb_thorough.setChecked(self.verify_mode == "thorough")
        self.rb_pace.setChecked(self.verify_mode != "thorough")
        self.rb_thorough.blockSignals(False)
        self.rb_pace.blockSignals(False)
        self.fixes = {}
        self.hard_ink_ids = set()
        self.undo_stack = []
        self._load_images()
        self._rebuild_queue(reset_total=True)
        # after queue, ensure landscape fit once
        self.scan_view.fit_landscape()
        self.status.showMessage(
            f"Loaded · mode={self.verify_mode} · regions {len(self.region_order)} left"
        )

    def _load_images(self) -> None:
        if not self.data:
            return
        canvas = self.data.get("canvas") or {}
        cw = int(canvas.get("width") or 1)
        ch = int(canvas.get("height") or 1)
        # Always prefer full-resolution scan.jpg / rendered.jpg so tags stay aligned
        scan = ROOT / "verify_out" / "scan.jpg"
        if not scan.exists():
            scan = Path(self.data.get("scan_web") or "")
        rend = ROOT / "verify_out" / "rendered.jpg"
        if not rend.exists():
            rend = Path(self.data.get("rendered_web") or "")
        self._scan_pm = load_pixmap(scan)
        self._rend_pm = load_pixmap(rend)
        # If pixmap size != canvas, still map via canvas (crop_pixmap / ScanView scale)
        if not self._scan_pm.isNull():
            # Prefer real image size as canvas when JSON missing/wrong
            if cw <= 1 or ch <= 1:
                cw, ch = self._scan_pm.width(), self._scan_pm.height()
        self._canvas_wh = (cw, ch)
        self._refresh_scan_display()

    def _refresh_scan_display(self) -> None:
        """Show clean full-res scan (tags drawn by us). Never use baked overlay as base."""
        if self._scan_pm.isNull():
            return
        cw, ch = self._canvas_wh
        self.scan_view.set_image(self._scan_pm, cw, ch)
        if self.chk_overlay.isChecked() and self.data:
            self.scan_view.set_regions(self.data.get("regions") or [], self.active_id)
        else:
            self.scan_view.set_regions([], None)
        if self.active_id:
            r = self._by_region(self.active_id)
            if r:
                self.scan_view.focus_bbox(r.get("bbox") or [0, 0, 1, 1])

    # —— mode / regions ——

    def _on_mode_toggle(self, checked: bool) -> None:
        if not checked or not self.data:
            return
        mode = "thorough" if self.rb_thorough.isChecked() else "pace"
        if mode == self.verify_mode:
            return
        self.verify_mode = mode
        thr = self.data.setdefault("thresholds", {})
        thr["mode"] = mode
        thr["thorough"] = mode == "thorough"
        aks = self.data.get("aksharas") or []
        # preserve accepted from UI session
        flag_suspects(aks, mode=mode)
        regions = build_regions(aks, mode=mode)
        materialize_region_assets(regions, ROOT / "verify_out")
        self.data["regions"] = regions
        self.data["summary"] = self.data.get("summary") or {}
        self.data["summary"]["regions"] = len(regions)
        self.data["summary"]["verify_mode"] = mode
        self._rebuild_queue(reset_total=True)
        self.status.showMessage(f"Switched to {mode} · {len(self.region_order)} regions")

    def _remaining(self) -> list[dict]:
        if not self.data:
            return []
        return [r for r in (self.data.get("regions") or []) if not r.get("accepted")]

    def _rebuild_queue(self, reset_total: bool = False) -> None:
        remaining = self._remaining()
        remaining.sort(
            key=lambda r: (
                -float(r.get("mean_residual") or 0),
                float(r.get("mean_score") or 0),
                int(r.get("rank") or 0),
            )
        )
        self.region_order = [r["id"] for r in remaining]
        if reset_total or not self.initial_total:
            self.initial_total = len(self.data.get("regions") or []) if self.data else len(remaining)
        self.region_list.blockSignals(True)
        self.region_list.clear()
        for r in remaining:
            item = QListWidgetItem(
                f"{r.get('id')} · {r.get('text')} · r {r.get('mean_residual', '—')}"
            )
            item.setData(Qt.UserRole, r["id"])
            self.region_list.addItem(item)
        self.region_list.blockSignals(False)
        self._typed_dirty = True
        self._update_progress()
        if self.chk_overlay.isChecked():
            self.scan_view.set_regions(self.data.get("regions") or [] if self.data else [], self.active_id)
        self._render_typed(force=True)
        if self.region_order:
            if self.active_id not in self.region_order:
                self.select_region(self.region_order[0])
            else:
                self.select_region(self.active_id)
        else:
            self.active_id = None
            self.lbl_meta.setText("All regions cleared. Save corrections.")
            self.lbl_text.setText("")

    def _update_progress(self) -> None:
        left = len(self.region_order)
        done = max(0, self.initial_total - left)
        pct = int(round(100 * done / self.initial_total)) if self.initial_total else 100
        self.lbl_progress.setText(f"{done} / {self.initial_total} ({pct}%) · left {left}")
        thorough = self.verify_mode == "thorough"
        self.lbl_badge.setText(
            "Thorough — clear every akshara" if thorough else "Pace — capped skim (miss risk)"
        )
        self.lbl_badge.setStyleSheet(
            "color:#d4a373; font-weight:600;" if thorough else "color:#e9c46a; font-weight:600;"
        )

    def _render_typed(self, force: bool = False) -> None:
        """Build typed text once; on select only refresh active highlight (smoother)."""
        if not self.data:
            self.typed_view.clear()
            self._ak_spans = {}
            return

        if force or self._typed_dirty or not self._ak_spans:
            self._ak_spans = {}
            self.typed_view.clear()
            doc = self.typed_view.document()
            cursor = QTextCursor(doc)
            base = QTextCharFormat()
            base.setFont(QFont("Noto Serif Devanagari", 15))
            sus = QTextCharFormat(base)
            sus.setBackground(QColor(224, 122, 95, 90))
            acc = QTextCharFormat(base)
            acc.setForeground(QColor("#81b29a"))
            amap = {a["id"]: a for a in (self.data.get("aksharas") or [])}
            pos = 0
            for line in self.data.get("typed_lines") or []:
                for a in line.get("aksharas") or []:
                    full = amap.get(a["id"], a)
                    text = full.get("text") or ""
                    fmt = acc if full.get("accepted") else (sus if full.get("suspect") else base)
                    start = pos
                    cursor.insertText(text, fmt)
                    pos += len(text)
                    self._ak_spans[full["id"]] = (start, pos)
                cursor.insertBlock()
                pos += 1  # block separator counts as 1 in QTextDocument positions roughly
                # QTextDocument: newline is one character in plain position via cursor
            self._typed_dirty = False

        # Active highlight via ExtraSelections (no full rebuild)
        active_ids = set()
        r = self._by_region(self.active_id)
        if r:
            active_ids.update(r.get("akshara_ids") or [])
        extras = []
        fmt = QTextCharFormat()
        fmt.setBackground(QColor(212, 163, 115, 160))
        for aid in active_ids:
            span = self._ak_spans.get(aid)
            if not span:
                continue
            start, end = span
            cur = QTextCursor(self.typed_view.document())
            cur.setPosition(start)
            cur.setPosition(end, QTextCursor.KeepAnchor)
            sel = QTextEdit.ExtraSelection()
            sel.cursor = cur
            sel.format = fmt
            extras.append(sel)
        self.typed_view.setExtraSelections(extras)
        if extras:
            self.typed_view.setTextCursor(extras[0].cursor)
            self.typed_view.ensureCursorVisible()

    def _by_region(self, rid: str | None) -> dict | None:
        if not rid or not self.data:
            return None
        for r in self.data.get("regions") or []:
            if r.get("id") == rid:
                return r
        return None

    def _by_ak(self, aid: str) -> dict | None:
        if not self.data:
            return None
        for a in self.data.get("aksharas") or []:
            if a.get("id") == aid:
                return a
        return None

    def _on_list_select(self, cur: QListWidgetItem | None, _prev) -> None:
        if cur:
            self.select_region(cur.data(Qt.UserRole))

    def select_region(self, rid: str | None) -> None:
        if not rid:
            return
        r = self._by_region(rid)
        if not r:
            return
        self.active_id = rid
        if rid in self.region_order:
            self.region_pos = self.region_order.index(rid)
        if self.chk_overlay.isChecked():
            self.scan_view.set_regions(self.data.get("regions") or [], rid)
        self.scan_view.focus_bbox(r.get("bbox") or [0, 0, 1, 1])
        self._show_detail(r)
        self._render_typed(force=False)
        for i in range(self.region_list.count()):
            it = self.region_list.item(i)
            if it.data(Qt.UserRole) == rid:
                self.region_list.blockSignals(True)
                self.region_list.setCurrentItem(it)
                self.region_list.blockSignals(False)
                break
        self._update_progress()

    def _show_detail(self, r: dict) -> None:
        cw, ch = self._canvas_wh
        bbox = r.get("bbox") or [0, 0, 1, 1]
        # Crop scan strictly matching the red region tag (pad=0 prevents neighbor bleeding)
        scan_c = crop_pixmap(self._scan_pm, bbox, cw, ch, pad=0)
        box_w = max(1, bbox[2] - bbox[0])
        box_h = max(1, bbox[3] - bbox[1])
        text = r.get("text") or "?"
        # Dedicated clean render of only this region's text — zero neighbor bleeding
        rend_c = make_aligned_rendered_pixmap(text, w=box_w, h=box_h)
        exp = make_expected_pixmap(text, w=max(160, 28 * max(1, len(text))))

        def set_lab(lab: QLabel, pm: QPixmap, title: str):
            if pm.isNull():
                lab.setText(title)
                lab.setPixmap(QPixmap())
            else:
                lab.setPixmap(pm.scaled(220, 120, Qt.KeepAspectRatio, Qt.SmoothTransformation))
                lab.setToolTip(f"{title} · bbox {bbox}")

        set_lab(self.img_scan, scan_c, "Scan (aligned)")
        set_lab(self.img_rend, rend_c, "Rendered typed")
        set_lab(self.img_exp, exp, "Expected")

        self.lbl_meta.setText(
            f"{r.get('id')} · line {r.get('line')} · {r.get('n')} akshara(s) · "
            f"mean {r.get('mean_score')} · residual {r.get('mean_residual', '—')}\n"
            f"bbox {bbox} · context …{r.get('context') or ''}…"
        )
        self.lbl_text.setText(r.get("text") or "")
        self.edit_fix.setText(r.get("text") or "")

    def go_region(self, delta: int) -> None:
        if not self.region_order:
            self.status.showMessage("No regions left.")
            return
        if self.region_pos < 0:
            self.region_pos = 0
        else:
            self.region_pos = (self.region_pos + delta) % len(self.region_order)
        self.select_region(self.region_order[self.region_pos])

    # —— review actions ——

    def _snapshot(self, r: dict) -> dict:
        aks = []
        for aid in r.get("akshara_ids") or []:
            a = self._by_ak(aid)
            if a:
                aks.append(
                    {
                        "id": a["id"],
                        "text": a.get("text"),
                        "suspect": a.get("suspect"),
                        "accepted": a.get("accepted"),
                        "hard_ink": a.get("hard_ink"),
                    }
                )
        return {
            "region": {
                "id": r["id"],
                "accepted": r.get("accepted"),
                "hard_ink": r.get("hard_ink"),
                "text": r.get("text"),
            },
            "aks": aks,
            "fixes": {a["id"]: self.fixes.get(a["id"]) for a in aks},
            "hard": [a["id"] for a in aks if a["id"] in self.hard_ink_ids],
        }

    def _clear_region(self, hard: bool = False) -> None:
        r = self._by_region(self.active_id)
        if not r:
            return
        self.undo_stack.append(self._snapshot(r))
        if len(self.undo_stack) > 80:
            self.undo_stack.pop(0)
        r["accepted"] = True
        r["hard_ink"] = hard
        self._typed_dirty = True
        for aid in r.get("akshara_ids") or []:
            a = self._by_ak(aid)
            if a:
                a["accepted"] = True
                a["suspect"] = False
                a["hard_ink"] = hard
            if hard:
                self.hard_ink_ids.add(aid)
            # typed_lines
            for line in (self.data or {}).get("typed_lines") or []:
                for hit in line.get("aksharas") or []:
                    if hit.get("id") == aid:
                        hit["accepted"] = True
                        hit["suspect"] = False
        self._rebuild_queue()
        if self.region_order:
            # stay near same position
            pos = min(self.region_pos, len(self.region_order) - 1)
            self.select_region(self.region_order[max(0, pos)])
        else:
            self.status.showMessage("All regions done — Save corrections.")

    def accept_current(self) -> None:
        self._clear_region(hard=False)

    def hard_ink_current(self) -> None:
        self._clear_region(hard=True)

    def apply_fix(self) -> None:
        r = self._by_region(self.active_id)
        if not r:
            return
        new_text = self.edit_fix.text()
        ids = r.get("akshara_ids") or []
        if not ids:
            return
        self.undo_stack.append(self._snapshot(r))
        # single-akshara (pace) or replace whole span text on first + clear rest
        if len(ids) == 1:
            a = self._by_ak(ids[0])
            if a:
                a["text"] = new_text
                a["accepted"] = True
                a["suspect"] = False
            self.fixes[ids[0]] = new_text
        else:
            first = self._by_ak(ids[0])
            if first:
                first["text"] = new_text
                first["accepted"] = True
                first["suspect"] = False
            self.fixes[ids[0]] = new_text
            for aid in ids[1:]:
                a = self._by_ak(aid)
                if a:
                    a["text"] = ""
                    a["accepted"] = True
                    a["suspect"] = False
                self.fixes[aid] = ""
        r["text"] = new_text
        r["accepted"] = True
        self._typed_dirty = True
        for line in (self.data or {}).get("typed_lines") or []:
            for hit in line.get("aksharas") or []:
                if hit.get("id") == ids[0]:
                    hit["text"] = new_text
                    hit["accepted"] = True
                    hit["suspect"] = False
                elif hit.get("id") in ids:
                    hit["text"] = ""
                    hit["accepted"] = True
                    hit["suspect"] = False
        self._rebuild_queue()
        if self.region_order:
            pos = min(self.region_pos, len(self.region_order) - 1)
            self.select_region(self.region_order[max(0, pos)])

    def undo_last(self) -> None:
        if not self.undo_stack or not self.data:
            return
        snap = self.undo_stack.pop()
        rr = snap["region"]
        r = self._by_region(rr["id"])
        if r:
            r["accepted"] = rr.get("accepted")
            r["hard_ink"] = rr.get("hard_ink")
            r["text"] = rr.get("text")
        for s in snap["aks"]:
            a = self._by_ak(s["id"])
            if not a:
                continue
            a["text"] = s["text"]
            a["suspect"] = s["suspect"]
            a["accepted"] = s["accepted"]
            a["hard_ink"] = s.get("hard_ink")
            if s["id"] in snap.get("hard") or []:
                self.hard_ink_ids.add(s["id"])
            else:
                self.hard_ink_ids.discard(s["id"])
            fv = snap.get("fixes", {}).get(s["id"])
            if fv is None:
                self.fixes.pop(s["id"], None)
            else:
                self.fixes[s["id"]] = fv
            for line in self.data.get("typed_lines") or []:
                for hit in line.get("aksharas") or []:
                    if hit.get("id") == s["id"]:
                        hit["text"] = s["text"]
                        hit["suspect"] = s["suspect"]
                        hit["accepted"] = s["accepted"]
        # rebuild open queue from flags
        mode = self.verify_mode
        flag_suspects(self.data.get("aksharas") or [], mode=mode)
        # keep accepted regions accepted; rebuild only open suspects
        regions = build_regions(self.data.get("aksharas") or [], mode=mode)
        # merge acceptance from previous region list where possible
        old = {x["id"]: x for x in (self.data.get("regions") or [])}
        for nr in regions:
            if nr["id"] in old and old[nr["id"]].get("accepted"):
                nr["accepted"] = True
        self.data["regions"] = regions
        self._typed_dirty = True
        self._rebuild_queue()
        if rr.get("id"):
            self.select_region(rr["id"])

    # —— verify / save ——

    def start_verify(self) -> None:
        if self._thread and self._thread.isRunning():
            QMessageBox.information(self, "Busy", "Verify is already running.")
            return
        if not self.scan_path or not Path(self.scan_path).exists():
            QMessageBox.warning(self, "Missing scan", "Choose a valid scan image first.")
            return
        if not self.typed_path or not Path(self.typed_path).exists():
            QMessageBox.warning(self, "Missing typed text", "Choose a valid typed text file first.")
            return
        mode = "thorough" if self.rb_thorough.isChecked() else "pace"
        self.verify_mode = mode
        self.btn_run.setEnabled(False)
        self.act_run.setEnabled(False)
        self.progress.setVisible(True)
        self.status.showMessage(f"Starting verify ({mode})…")

        self._thread = QThread()
        self._worker = VerifyWorker(str(self.scan_path), str(self.typed_path), mode=mode)
        self._worker.moveToThread(self._thread)
        self._thread.started.connect(self._worker.run)
        self._worker.progress.connect(self.status.showMessage)
        self._worker.finished.connect(self._on_finished)
        self._worker.failed.connect(self._on_failed)
        self._worker.finished.connect(self._thread.quit)
        self._worker.failed.connect(self._thread.quit)
        self._thread.finished.connect(self._cleanup_thread)
        self._thread.start()

    @Slot(dict)
    def _on_finished(self, result: dict) -> None:
        self.progress.setVisible(False)
        self.btn_run.setEnabled(True)
        self.act_run.setEnabled(True)
        s = result.get("summary") or {}
        self.status.showMessage(
            f"{self.verify_mode.title()} · regions {s.get('regions', '?')} · "
            f"aksharas {s.get('aksharas', '?')} · mean {s.get('mean_score', '?')}"
        )
        self.load_results()

    @Slot(str)
    def _on_failed(self, err: str) -> None:
        self.progress.setVisible(False)
        self.btn_run.setEnabled(True)
        self.act_run.setEnabled(True)
        self.status.showMessage("Verify failed")
        QMessageBox.critical(self, "Verify failed", err[-2500:])

    def _cleanup_thread(self) -> None:
        if self._worker:
            self._worker.deleteLater()
            self._worker = None
        if self._thread:
            self._thread.deleteLater()
            self._thread = None

    def _export_session(self) -> dict | None:
        if not self.data:
            return None
        accepted = []
        for a in self.data.get("aksharas") or []:
            if a.get("accepted") and not a.get("hard_ink") and a["id"] not in self.hard_ink_ids:
                accepted.append(a["id"])
        return {
            "typed_path": self.data.get("typed_path") or (str(self.typed_path) if self.typed_path else None),
            "scan_path": self.data.get("scan") or (str(self.scan_path) if self.scan_path else None),
            "accepted_ids": accepted,
            "hard_ink_ids": sorted(self.hard_ink_ids),
            "fixes": self.fixes,
            "typed_lines": self.data.get("typed_lines"),
            "regions_left": len(self.region_order),
            "verify_mode": self.verify_mode,
            "progress": {
                "done": max(0, self.initial_total - len(self.region_order)),
                "total": self.initial_total,
            },
        }

    def save_corrections(self) -> None:
        payload = self._export_session()
        if not payload:
            QMessageBox.information(self, "Nothing to save", "Load or run verify first.")
            return
        try:
            typed = Path(payload.get("typed_path") or self.typed_path or "")
            scan = Path(payload.get("scan_path") or self.scan_path or "")
            result = save_corrections_payload(
                payload, out_dir=ROOT / "verify_out", typed_path=typed, scan_path=scan
            )
            # persist current data json too
            if self.data:
                (ROOT / "verify_out" / "verify_data.json").write_text(
                    json.dumps(self.data, ensure_ascii=False, indent=2), encoding="utf-8"
                )
                write_verify_js(self.data, ROOT / "verify_out")
            left = int(payload.get("regions_left") or 0)
            body = (
                f"Accepted: {result.get('accepted', 0)}\n"
                f"Hard ink: {result.get('hard_ink', 0)}\n"
                f"Fixes: {result.get('fixes', 0)}\n"
                f"Regions left: {left}\n"
                f"Glyph bank: {result.get('glyph_bank_size', 0)} "
                f"(+{result.get('glyph_bank_added', 0)})\n"
                f"Typed: {typed}"
            )
            self.status.showMessage(f"Saved · left {left}")
            if left > 0:
                QMessageBox.warning(
                    self,
                    "Saved — regions still left",
                    f"{left} region(s) not reviewed — possible misses.\n\n{body}",
                )
            else:
                QMessageBox.information(self, "Corrections saved", body)
            self.load_results()
        except Exception as exc:
            QMessageBox.critical(self, "Save failed", str(exc))

    def export_suspects(self) -> None:
        src_tsv = ROOT / "verify_out" / "suspects.tsv"
        src_json = ROOT / "verify_out" / "regions.json"
        if not src_tsv.exists() and not src_json.exists():
            QMessageBox.information(self, "Nothing to export", "Run verify first.")
            return
        dest, _ = QFileDialog.getSaveFileName(
            self, "Export suspects / regions", str(ROOT / "suspects_export.tsv"),
            "TSV (*.tsv);;JSON (*.json)",
        )
        if not dest:
            return
        dest_p = Path(dest)
        if dest_p.suffix.lower() == ".json" and src_json.exists():
            dest_p.write_bytes(src_json.read_bytes())
        elif src_tsv.exists():
            dest_p.write_bytes(src_tsv.read_bytes())
        else:
            dest_p.write_bytes(src_json.read_bytes())
        self.status.showMessage(f"Exported → {dest}")


def main() -> int:
    # No WebEngine — no AA_ShareOpenGLContexts required
    app = QApplication(sys.argv)
    app.setApplicationName("Transcription Verify")
    app.setStyle("Fusion")
    win = TranscriptionVerifyApp()
    win.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
