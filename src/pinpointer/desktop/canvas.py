"""
QGraphicsView schematic canvas with:
- #F7F3E8 paper background + 20px screen-space subtle grid (§7.2)
- QGraphicsSvgItem rendered in 1:1 mm scene coordinates
- Tight auto-crop & zoom-to-fit (F / double-click)
- Cursor-anchored wheel zoom & drag pan
- Pin hotspots in exact mm coordinates + hollow maroon omission markers
- Ghost preview of suggested component + wire stub on row hover
"""
from __future__ import annotations

from typing import Any

from PySide6.QtCore import QByteArray, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QPainter, QPen, QPolygonF
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtSvgWidgets import QGraphicsSvgItem
from PySide6.QtWidgets import (
    QGraphicsEllipseItem,
    QGraphicsItemGroup,
    QGraphicsLineItem,
    QGraphicsRectItem,
    QGraphicsScene,
    QGraphicsSimpleTextItem,
    QGraphicsView,
)


class PinHotspotItem(QGraphicsEllipseItem):
    """Interactive hotspot at a pin's exact (x, y) mm coordinate."""

    def __init__(
        self,
        chip_ref: str,
        pin_info: dict[str, Any],
        has_omission: bool,
        on_hover,
        on_leave,
        on_click,
    ):
        r = 1.1  # mm radius (clean subtle pin ring)
        super().__init__(-r, -r, 2 * r, 2 * r)
        self.chip_ref = chip_ref
        self.pin_info = pin_info
        self.has_omission = has_omission
        self._on_hover = on_hover
        self._on_leave = on_leave
        self._on_click = on_click

        self.setPos(pin_info["x"], pin_info["y"])
        self.setAcceptHoverEvents(True)
        self.setCursor(Qt.CrossCursor)
        self.setZValue(20)

        self._label_item: QGraphicsSimpleTextItem | None = None
        self._update_style(active=False)

    def _update_style(self, active: bool) -> None:
        if active:
            self.setPen(QPen(QColor("#841F27"), 0.45))
            self.setBrush(QBrush(QColor(132, 31, 39, 45)))
        elif self.has_omission:
            # Subtle hollow maroon marker visible without hovering (§6.5)
            self.setPen(QPen(QColor("#841F27"), 0.25))
            self.setBrush(QBrush(Qt.NoBrush))
        else:
            self.setPen(QPen(Qt.NoPen))
            self.setBrush(QBrush(QColor(0, 0, 0, 0)))

    def set_active(self, active: bool) -> None:
        self._update_style(active)

    def hoverEnterEvent(self, event):
        self._update_style(active=True)
        self._on_hover(self.chip_ref, self.pin_info, event.screenPos())
        super().hoverEnterEvent(event)

    def hoverLeaveEvent(self, event):
        self._update_style(active=False)
        self._on_leave()
        super().hoverLeaveEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._on_click(self.chip_ref, self.pin_info, event.screenPos())
            event.accept()
            return
        super().mousePressEvent(event)


class GhostPreviewItem(QGraphicsItemGroup):
    """Translucent maroon symbol + dashed green wire drawn at a pin on row hover."""

    def __init__(self, x: float, y: float, label_dict: dict[str, Any], chip_center_x: float):
        super().__init__()
        self.setZValue(15)
        direction = -1.0 if x <= chip_center_x else 1.0  # extend away from chip

        wire_pen = QPen(QColor(36, 106, 59, 175), 0.35, Qt.DashLine)
        sym_pen = QPen(QColor(132, 31, 39, 180), 0.38)
        sym_fill = QBrush(QColor(255, 253, 246, 170))

        wx1, wy1 = x, y
        wx2, wy2 = x + direction * 7.62, y
        wire = QGraphicsLineItem(wx1, wy1, wx2, wy2)
        wire.setPen(wire_pen)
        self.addToGroup(wire)

        fam = label_dict.get("part_or_family", "")
        if fam == "capacitor":
            p1 = QGraphicsLineItem(wx2, wy2 - 2.0, wx2, wy2 + 2.0)
            p2 = QGraphicsLineItem(wx2 + direction * 1.4, wy2 - 2.0, wx2 + direction * 1.4, wy2 + 2.0)
            p1.setPen(sym_pen)
            p2.setPen(sym_pen)
            self.addToGroup(p1)
            self.addToGroup(p2)
        else:
            bx = wx2 if direction > 0 else wx2 - 5.08
            rect = QGraphicsRectItem(bx, wy2 - 1.27, 5.08, 2.54)
            rect.setPen(sym_pen)
            rect.setBrush(sym_fill)
            self.addToGroup(rect)


class SchematicCanvas(QGraphicsView):
    """Zoomable, pannable engineering-paper schematic canvas."""

    pin_hovered = Signal(str, dict, object)   # chip_ref, pin_info, global_qpoint
    pin_left = Signal()
    pin_clicked = Signal(str, dict, object)
    canvas_clicked = Signal()

    cursor_moved_mm = Signal(float, float)
    tool_clicked_mm = Signal(float, float)
    wire_completed = Signal(float, float, float, float)
    tool_cancelled = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._scene = QGraphicsScene(self)
        self.setScene(self._scene)
        self.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        self.setDragMode(QGraphicsView.ScrollHandDrag)
        self.setTransformationAnchor(QGraphicsView.AnchorUnderMouse)
        self.setResizeAnchor(QGraphicsView.AnchorViewCenter)
        self.setFrameShape(QGraphicsView.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.setMouseTracking(True)

        self._svg_item: QGraphicsSvgItem | None = None
        self._svg_renderer: QSvgRenderer | None = None
        self._crop_rect = QRectF(0, 0, 297, 210)
        self._ghost: GhostPreviewItem | None = None
        self._hotspots: list[PinHotspotItem] = []
        self._tool_mode: str = "select"
        self._wire_start: QPointF | None = None
        self._rubber_wire: QGraphicsItemGroup | None = None
        self._net_highlight: QGraphicsItemGroup | None = None
        self.show_grid = True
        self.show_omissions = True
        self.show_hotspots = True
        self.show_ghosts = True
        self.show_crosshair = False
        self._last_cursor_mm: QPointF | None = None

    @staticmethod
    def _snap_mm(val: float, grid: float = 1.27) -> float:
        return round(round(val / grid) * grid, 4)

    def set_tool_mode(self, mode: str) -> None:
        self._tool_mode = mode
        self._clear_rubber_wire()
        self._wire_start = None
        if mode == "select":
            self.setDragMode(QGraphicsView.ScrollHandDrag)
            self.viewport().unsetCursor()
        else:
            self.setDragMode(QGraphicsView.NoDrag)
            self.viewport().setCursor(Qt.CrossCursor)

    def _clear_rubber_wire(self) -> None:
        if self._rubber_wire is not None:
            self._scene.removeItem(self._rubber_wire)
            self._rubber_wire = None

    def _update_rubber_wire(self, cur: QPointF) -> None:
        self._clear_rubber_wire()
        if self._wire_start is None:
            return
        x1, y1 = self._wire_start.x(), self._wire_start.y()
        x2, y2 = self._snap_mm(cur.x()), self._snap_mm(cur.y())
        grp = QGraphicsItemGroup()
        grp.setZValue(25)
        pen = QPen(QColor("#246A3B"), 0.45, Qt.DashLine)
        if abs(x1 - x2) > 0.01 and abs(y1 - y2) > 0.01:
            l1 = QGraphicsLineItem(x1, y1, x2, y1)
            l2 = QGraphicsLineItem(x2, y1, x2, y2)
            l1.setPen(pen)
            l2.setPen(pen)
            grp.addToGroup(l1)
            grp.addToGroup(l2)
        else:
            l1 = QGraphicsLineItem(x1, y1, x2, y2)
            l1.setPen(pen)
            grp.addToGroup(l1)
        self._rubber_wire = grp
        self._scene.addItem(grp)

    def show_net_highlight(self, points: list[tuple[float, float]]) -> None:
        if self._net_highlight is not None:
            self._scene.removeItem(self._net_highlight)
            self._net_highlight = None
        if not points:
            return
        grp = QGraphicsItemGroup()
        grp.setZValue(18)
        pen = QPen(QColor("#E06C1F"), 0.55)
        brush = QBrush(QColor(224, 108, 31, 60))
        for px, py in points:
            dot = QGraphicsEllipseItem(px - 1.6, py - 1.6, 3.2, 3.2)
            dot.setPen(pen)
            dot.setBrush(brush)
            grp.addToGroup(dot)
        self._net_highlight = grp
        self._scene.addItem(grp)

    def set_grid_visible(self, visible: bool) -> None:
        self.show_grid = visible
        self.viewport().update()

    def set_omissions_visible(self, visible: bool) -> None:
        self.show_omissions = visible
        self._sync_hotspot_visibility()

    def set_hotspots_visible(self, visible: bool) -> None:
        self.show_hotspots = visible
        self._sync_hotspot_visibility()

    def _sync_hotspot_visibility(self) -> None:
        for hs in self._hotspots:
            hs.setVisible(self.show_hotspots and (self.show_omissions or not hs.has_omission))

    def set_ghosts_enabled(self, enabled: bool) -> None:
        self.show_ghosts = enabled
        if not enabled:
            self.clear_ghost()

    def set_crosshair_visible(self, visible: bool) -> None:
        self.show_crosshair = visible
        self.viewport().update()

    def drawBackground(self, painter: QPainter, rect: QRectF) -> None:
        # KiCad 10 Eeschema Light Mode: soft gray outer surround (#DCDCDC) + white schematic sheet
        painter.fillRect(rect, QColor("#DCDCDC"))

        if self._svg_item is not None:
            sheet_rect = self._svg_item.boundingRect()
            painter.fillRect(sheet_rect, QColor("#FFFFFF"))

            if self.show_grid and painter.worldTransform().m11() >= 1.5:
                # Batched KiCad dot grid inside the schematic sheet (skipped when zoomed far out)
                painter.save()
                dot_pen = QPen(QColor("#A8A69E"), 0)
                painter.setPen(dot_pen)
                step = 5.08
                x0 = max(sheet_rect.left(), rect.left())
                x1 = min(sheet_rect.right(), rect.right())
                y0 = max(sheet_rect.top(), rect.top())
                y1 = min(sheet_rect.bottom(), rect.bottom())
                sx = int(x0 // step) * step
                sy = int(y0 // step) * step
                pts: list[QPointF] = []
                x = sx
                while x <= x1:
                    y = sy
                    while y <= y1:
                        pts.append(QPointF(x, y))
                        y += step
                    x += step
                if pts:
                    painter.drawPoints(QPolygonF(pts))
                painter.restore()

    def drawForeground(self, painter: QPainter, rect: QRectF) -> None:
        if self.show_crosshair and self._last_cursor_mm is not None:
            painter.save()
            ch_pen = QPen(QColor(34, 31, 27, 90), 0, Qt.DashLine)
            painter.setPen(ch_pen)
            cx = self._last_cursor_mm.x()
            cy = self._last_cursor_mm.y()
            painter.drawLine(QPointF(cx, rect.top()), QPointF(cx, rect.bottom()))
            painter.drawLine(QPointF(rect.left(), cy), QPointF(rect.right(), cy))
            painter.restore()

    def mouseMoveEvent(self, event):
        pt = self.mapToScene(event.pos())
        self._last_cursor_mm = pt
        self.cursor_moved_mm.emit(pt.x(), pt.y())
        if self._tool_mode == "wire" and self._wire_start is not None:
            self._update_rubber_wire(pt)
        if self.show_crosshair:
            self.viewport().update()
        super().mouseMoveEvent(event)

    def load_schematic_view(
        self,
        svg_text: str,
        crop_bbox: tuple[float, float, float, float],
        chips: list[dict[str, Any]],
        omission_pins: set[tuple[str, str]],
        preserve_view: bool = False,
    ) -> None:
        saved_transform = self.transform() if preserve_view else None
        saved_center = self.mapToScene(self.viewport().rect().center()) if preserve_view else None

        self._scene.clear()
        self._hotspots.clear()
        self._ghost = None
        self._rubber_wire = None
        self._net_highlight = None
        self._wire_start = None

        self._svg_renderer = QSvgRenderer(QByteArray(svg_text.encode("utf-8")), self)
        self._svg_item = QGraphicsSvgItem()
        self._svg_item.setSharedRenderer(self._svg_renderer)
        self._svg_item.setZValue(0)
        self._scene.addItem(self._svg_item)

        self._crop_rect = QRectF(*crop_bbox)
        self._scene.setSceneRect(self._crop_rect.adjusted(-40, -40, 40, 40))

        for chip in chips:
            cref = chip["chip_ref"]
            for pin in chip["pins"]:
                if "x" not in pin or "y" not in pin:
                    continue
                has_om = (cref, pin["pin_key"]) in omission_pins
                hs = PinHotspotItem(
                    chip_ref=cref,
                    pin_info=pin,
                    has_omission=has_om,
                    on_hover=self.pin_hovered.emit,
                    on_leave=self.pin_left.emit,
                    on_click=self.pin_clicked.emit,
                )
                self._scene.addItem(hs)
                self._hotspots.append(hs)

        self._sync_hotspot_visibility()

        if preserve_view and saved_transform is not None and saved_center is not None:
            self.setTransform(saved_transform)
            self.centerOn(saved_center)
        else:
            self.fit_circuit()

    def fit_circuit(self) -> None:
        self.fitInView(self._crop_rect, Qt.KeepAspectRatio)

    def show_ghost(self, pin_info: dict[str, Any], item: dict[str, Any], chip_center_x: float) -> None:
        self.clear_ghost()
        if not self.show_ghosts:
            return
        self._ghost = GhostPreviewItem(pin_info["x"], pin_info["y"], item["label"], chip_center_x)
        self._scene.addItem(self._ghost)

    def clear_ghost(self) -> None:
        if self._ghost is not None:
            self._scene.removeItem(self._ghost)
            self._ghost = None

    def wheelEvent(self, event):
        factor = 1.15 if event.angleDelta().y() > 0 else 1 / 1.15
        self.scale(factor, factor)

    def mouseDoubleClickEvent(self, event):
        self.fit_circuit()
        super().mouseDoubleClickEvent(event)

    def mousePressEvent(self, event):
        if self._tool_mode != "select":
            if event.button() == Qt.RightButton:
                self._clear_rubber_wire()
                self._wire_start = None
                self.tool_cancelled.emit()
                event.accept()
                return
            if event.button() == Qt.LeftButton:
                pt = self.mapToScene(event.pos())
                sx, sy = self._snap_mm(pt.x()), self._snap_mm(pt.y())
                if self._tool_mode == "wire":
                    if self._wire_start is None:
                        self._wire_start = QPointF(sx, sy)
                        self._update_rubber_wire(self._wire_start)
                    else:
                        x1, y1 = self._wire_start.x(), self._wire_start.y()
                        self._clear_rubber_wire()
                        self._wire_start = None
                        self.wire_completed.emit(x1, y1, sx, sy)
                else:
                    self.tool_clicked_mm.emit(sx, sy)
                event.accept()
                return
        item = self.itemAt(event.pos())
        if not isinstance(item, PinHotspotItem):
            self.canvas_clicked.emit()
        super().mousePressEvent(event)
