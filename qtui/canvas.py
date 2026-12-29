"""
The Qt design canvas: a QWidget that draws the label and edits it under the
mouse.

The canvas is a proof of what the printer will produce, not an approximation of
it, which decides most of what follows. Images are drawn as the 1-bit dithered
bitmap the printer receives, with white transparent, because a thermal head
only adds black and cannot erase - anything drawn opaque would hide something
that still prints. Text is drawn at the width it will really print. Designer
affordances - element backgrounds, outlines, handles - are translucent for the
same reason.

The geometry of editing and the text raster live in zplcore, so this file is
only the Qt half: painting, events and cursors.
"""

import html
import math
import time
from typing import Optional

from PySide2.QtCore import QEvent, QLineF, QPointF, QRectF, QSize, Qt, Signal
from PySide2.QtGui import (QColor, QFont, QFontMetricsF, QImage, QPainter,
                           QPainterPath, QPen, QPixmap, QPolygonF)
from PySide2.QtWidgets import QMenu, QToolTip, QWidget

from zplcore import geometry, graphic_store, graphic_symbols, snap, textraster, view
from zplcore.model import DesignElement, Document

# What a palette button carries while it is dragged onto the canvas: the kind
# of element to add, by name ('text', 'frame', ...). Only ever passed between
# this app's own widgets.
PALETTE_MIME = 'application/x-linuxzpl-element'


def to_qimage(pil_image) -> Optional[QImage]:
    """A PIL RGBA image as a QImage.

    Copied because QImage does not take ownership of the buffer it is handed,
    and the Python bytes object would be freed as soon as this returns.
    """
    if pil_image is None:
        return None
    if pil_image.mode != 'RGBA':
        pil_image = pil_image.convert('RGBA')
    data = pil_image.tobytes('raw', 'RGBA')
    width, height = pil_image.size
    return QImage(data, width, height, 4 * width, QImage.Format_RGBA8888).copy()


class DesignCanvas(QWidget):
    """Canvas widget for designing ZPL layouts with drag and drop."""

    elementDoubleClicked = Signal(object)
    documentChanged = Signal()
    # 'cut', 'copy', 'duplicate', 'delete' or 'properties', chosen from the
    # right-click menu. The window owns the clipboard and the Properties
    # panel, so it carries the command out.
    editRequested = Signal(str)
    scaleChanged = Signal()
    # (pointer position in canvas pixels, zooming in) - a request rather than
    # a notification. Keeping the dot under the pointer needs its position
    # measured before the zoom moves everything, and the window owns the
    # scrollbars, so the window applies the whole thing.
    zoomAt = Signal(object, bool)
    # (kind, x, y in dots) - a palette button let go over the canvas. The
    # window adds the element, since it owns the + Image file chooser.
    elementDropped = Signal(str, int, int)
    # Every paint, which every change to the selection or the document ends
    # in - what the Properties panel follows the selection by.
    painted = Signal()
    # A mouse button went down, before the canvas acts on it: the Properties
    # panel records the edits it has made so far as their own undo entry.
    pressed = Signal()
    # Where the pointer is, as (x, y) in dots, or None once it has left: the
    # status bar's readout and the rulers' markers follow it.
    pointerMoved = Signal(object)

    # Cursor shown while hovering each resize handle
    HANDLE_CURSORS = {
        'tl': Qt.SizeFDiagCursor, 'tm': Qt.SizeVerCursor, 'tr': Qt.SizeBDiagCursor,
        'ml': Qt.SizeHorCursor,                           'mr': Qt.SizeHorCursor,
        'bl': Qt.SizeBDiagCursor, 'bm': Qt.SizeVerCursor, 'br': Qt.SizeFDiagCursor,
    }

    def __init__(self, document: Optional[Document] = None, parent=None):
        super().__init__(parent)
        self.document = document if document is not None else Document()

        # What the canvas is showing. `zoom` is display pixels per dot, or None
        # while a fit mode is deciding it; `fit` says which fit. The widget's
        # own size is a consequence of the scale, so the fit is measured
        # against the visible area the window reports, never against self -
        # measuring against self is a feedback loop.
        self.zoom = None
        self.fit = view.FIT_LABEL
        self._view_size = (600, 600)

        self.setMouseTracking(True)   # so handle cursors track a hover
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAcceptDrops(True)     # palette buttons dragged onto the label

        self.drag_start = None
        self._drag_changed = False               # a drag moved something
        self._nudge_changed = False              # an arrow key moved something
        self.active_handle: Optional[str] = None
        # The box the element had when a resize started. A resize is measured
        # from here rather than from the previous motion event, because the box
        # snaps back to what the text or the symbol will print and a delta
        # smaller than that snap would be thrown away every event.
        self.resize_origin: Optional[dict] = None
        # The selection's box when a move started. A move is measured from
        # the press too, so a snap to the grid rounds the whole drag rather
        # than rounding each motion event away to nothing.
        self.move_origin = None
        # The latest drag from the press, (dx, dy) in dots, so letting go of
        # Shift or Alt mid-drag can redo it at once, without waiting for the
        # pointer to move.
        self._drag_delta = None
        # What the dragged box has lined up with, as (x0, y0, x1, y1) segments
        # in dots, while Snap to Elements is on and a drag is live.
        self.guides = []
        # A rubber band being dragged over empty canvas: where it started and
        # where the pointer is now, both in dots, and whether it adds to the
        # selection rather than replacing it.
        self.band_origin = None
        self.band_now = None
        self.band_additive = False
        self.band_direct = False
        self.last_click_time = 0.0
        self.last_click_element = None
        self._cursor_shape = None
        # The window's grid (zplcore.grid.Grid), shared by reference so the View
        # menu and Grid Settings change what is drawn and snapped to here.
        self._grid = None

    # --- document ------------------------------------------------------------

    @property
    def grid(self):
        return self._grid

    @grid.setter
    def grid(self, grid):
        # The document is told too, so the palette's new elements snap to it.
        self._grid = grid
        self.document.snap_grid = grid

    def set_document(self, document: Document):
        """Show a different document - a load, or File > New."""
        self.document = document
        document.snap_grid = self._grid
        self.guides = []
        self.drag_start = None
        self.active_handle = None
        self.resize_origin = None
        self.move_origin = None
        self._drag_delta = None
        self.last_click_element = None
        self._nudge_changed = False
        self.band_origin = self.band_now = None
        self._sync_size()
        self.update()

    def commit(self):
        """Redraw and report a change, so the window can record one undo entry."""
        self.update()
        self.documentChanged.emit()

    # --- coordinates ---------------------------------------------------------

    def _scale(self) -> float:
        """Display pixels per dot: the zoom, or whichever fit is in force."""
        if self.zoom is not None:
            return self.zoom
        doc = self.document
        vw, vh = self._view_size
        if self.fit == view.FIT_WIDTH:
            return view.fit_width(vw, doc.label_width)
        return view.fit_scale(vw, vh, doc.label_width, doc.label_height)

    def _screen_to_label(self, x: float, y: float):
        return geometry.screen_to_label(x, y, self._scale())

    def set_view_size(self, width: int, height: int):
        """The visible area the canvas is being shown in, from the window."""
        size = (max(1, int(width)), max(1, int(height)))
        if size == self._view_size:
            return
        self._view_size = size
        if self.zoom is None:      # a fit follows the area it is fitting into
            self._sync_size()

    def set_zoom(self, zoom):
        """Show the label at a fixed scale, or None to go back to fitting."""
        self.zoom = None if zoom is None else view.clamp_zoom(zoom)
        self._sync_size()

    def set_fit(self, mode: str):
        """Fit the whole label, or its width, and follow the view from now on."""
        self.fit = mode
        self.set_zoom(None)

    def zoom_in(self):
        self.set_zoom(view.zoom_in(self._scale()))

    def zoom_out(self):
        self.set_zoom(view.zoom_out(self._scale()))

    def _sync_size(self):
        """Size the widget to the label at the current scale.

        The label is drawn from the widget's own origin, so the widget has to
        be exactly as big as the label is on screen: that is what gives the
        scroll area something to scroll and what lets the container centre the
        canvas when it is smaller than the view. Nothing here reads self.width().
        """
        doc = self.document
        scale = self._scale()
        self.setFixedSize(QSize(max(1, int(round(doc.label_width * scale))),
                                max(1, int(round(doc.label_height * scale)))))
        self.update()
        self.scaleChanged.emit()

    # --- painting ------------------------------------------------------------

    def paintEvent(self, event):
        # Every edit ends in a paint, so this is where a field following the
        # one before it catches up with whatever that one has become.
        self.document.follow_chains()
        painter = QPainter(self)
        painter.fillRect(self.rect(), Qt.white)

        scale = self._scale()
        painter.save()
        # Everything below draws in label coordinates - dots - so no drawing
        # code has to know about the display scale.
        painter.scale(scale, scale)

        doc = self.document
        pen = QPen(QColor(204, 204, 204))
        pen.setWidthF(1.0 / max(1e-6, scale))
        pen.setStyle(Qt.CustomDashLine)
        pen.setDashPattern([5, 5])
        painter.setPen(pen)
        painter.setBrush(Qt.NoBrush)
        painter.drawRect(QRectF(0, 0, doc.label_width, doc.label_height))

        # ^IL: a stored image this format loads at ^FO0,0, underneath its
        # fields - not one of doc.elements, so drawn here rather than through
        # _draw_element.
        self._draw_image_load(painter)
        # Over the background image and under every field, so the fields are
        # never behind a line and the lines still show across the image.
        self._draw_grid(painter, scale, event.rect())

        for element in doc.elements:
            selected = doc.is_selected(element)
            # An element that will not print is dimmed rather than hidden: the
            # canvas shows what the file contains, and it stays selectable.
            painter.setOpacity(1.0 if element.print_enabled else 0.35)
            self._draw_element(painter, element, selected)
        painter.setOpacity(1.0)

        self._draw_group_outlines(painter, scale)
        target = self.document.resize_target()
        if target is not None:
            self._draw_handles(painter, target)
        self._draw_guides(painter)
        self._draw_band(painter, scale)

        painter.restore()
        self.painted.emit()

    # Pale blue rather than grey: a grey hairline across the label reads as a
    # printed rule, and the canvas shows what prints. Translucent, so a
    # ^IL image beneath stays visible.
    GRID_MINOR = QColor(70, 130, 230, 45)
    GRID_MAJOR = QColor(70, 130, 230, 100)

    def _draw_grid(self, painter, scale: float, exposed):
        """The grid's lines across the label, those inside `exposed` only.

        `exposed` is the repainted area in widget pixels; a line outside it
        would be drawn and then thrown away. Cosmetic pens keep every line one
        pixel wide at any zoom.
        """
        grid = self.grid
        if grid is None or not grid.shown:
            return
        doc = self.document
        s = max(1e-6, scale)
        left = max(0.0, exposed.left() / s)
        right = min(float(doc.label_width), (exposed.right() + 1) / s)
        top = max(0.0, exposed.top() / s)
        bottom = min(float(doc.label_height), (exposed.bottom() + 1) / s)
        if left > right or top > bottom:
            return
        minor, major = [], []
        for x, is_major in grid.lines(left, right, scale, doc.dpi):
            (major if is_major else minor).append(QLineF(x, top, x, bottom))
        for y, is_major in grid.lines(top, bottom, scale, doc.dpi):
            (major if is_major else minor).append(QLineF(left, y, right, y))
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing, False)
        for colour, lines in ((self.GRID_MINOR, minor), (self.GRID_MAJOR, major)):
            if lines:
                pen = QPen(colour)
                pen.setCosmetic(True)
                pen.setWidth(1)
                painter.setPen(pen)
                painter.drawLines(lines)
        painter.restore()

    # Magenta, the colour drawing programs give a snap guide: nothing else on
    # the canvas uses it, so a guide never reads as an outline or a rule.
    GUIDE = QColor(230, 0, 140)

    def _draw_guides(self, painter):
        """What the dragged box has lined up with, while the drag lasts."""
        if not self.guides:
            return
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing, False)
        pen = QPen(self.GUIDE)
        pen.setCosmetic(True)
        pen.setWidth(1)
        painter.setPen(pen)
        painter.drawLines([QLineF(x0, y0, x1, y1) for x0, y0, x1, y1 in self.guides])
        painter.restore()

    def _draw_element(self, painter, element: DesignElement, selected: bool):
        if element.element_type == 'text':
            self._draw_text_element(painter, element, selected)
        elif element.element_type in ('frame', 'circle'):
            # A ^GC circle is a ^GB square rounded by half its side
            self._draw_frame_element(painter, element, selected)
        elif element.element_type == 'ellipse':
            self._draw_ellipse_element(painter, element, selected)
        elif element.element_type == 'diagonal':
            self._draw_diagonal_element(painter, element, selected)
        elif element.element_type == 'graphic_symbol':
            self._draw_graphic_symbol_element(painter, element, selected)
        elif element.element_type == 'barcode':
            self._draw_barcode_element(painter, element, selected)
        elif element.element_type == 'image':
            self._draw_image_element(painter, element, selected)
        elif element.element_type == 'stored_graphic':
            self._draw_stored_graphic_element(painter, element, selected)

    def _draw_image_load(self, painter):
        """The ^IL image this format loads at ^FO0,0, if it names one."""
        spec = self.document.image_load
        if not spec:
            return
        image = graphic_store.recall(spec)
        if image is not None:
            qimage = to_qimage(image)
            if qimage is not None and not qimage.isNull():
                painter.drawImage(QPointF(0, 0), qimage)
            return
        # Not available this session - a small marker beats leaving a ^IL the
        # file names completely invisible.
        doc = self.document
        rect = QRectF(0, 0, min(220, doc.label_width), min(24, doc.label_height))
        painter.fillRect(rect, QColor(230, 217, 102, 128))
        painter.setPen(QColor(89, 77, 13))
        font = QFont("sans-serif")
        font.setPixelSize(11)
        painter.setFont(font)
        painter.drawText(QPointF(4, 17), f"^IL {spec} (unavailable)")

    def _draw_band(self, painter, scale: float):
        """The rubber band, while one is being dragged."""
        if self.band_origin is None or self.band_now is None:
            return
        (x0, y0), (x1, y1) = self.band_origin, self.band_now
        pen = QPen(QColor(0, 128, 255))
        pen.setWidthF(1.0 / max(1e-6, scale))
        pen.setStyle(Qt.CustomDashLine)
        pen.setDashPattern([4, 4])
        painter.setPen(pen)
        painter.setBrush(QColor(0, 128, 255, 30))
        painter.drawRect(QRectF(min(x0, x1), min(y0, y1),
                                abs(x1 - x0), abs(y1 - y0)))
        painter.setBrush(Qt.NoBrush)

    def _draw_group_outlines(self, painter, scale: float):
        """A dashed box around each selected group, so a group can be told
        from a selection that merely holds several elements - and a group
        inside a group from its parent. Which boxes, and how far outside
        the members they sit, is the document's to say; drawn with a longer
        dash than the band so the two never read as one."""
        boxes = self.document.group_outlines()
        if not boxes:
            return
        pen = QPen(QColor(0, 128, 255))
        pen.setWidthF(1.0 / max(1e-6, scale))
        pen.setStyle(Qt.CustomDashLine)
        pen.setDashPattern([8, 4])
        painter.setPen(pen)
        painter.setBrush(Qt.NoBrush)
        for x, y, w, h in boxes:
            painter.drawRect(QRectF(x, y, w, h))

    def _draw_handles(self, painter, target):
        """The eight resize handles of what the document says can be resized:
        the one selected element, or a whole selected group. Drawn once,
        after every element, so nothing above the target covers them."""
        painter.setPen(QPen(QColor(0, 0, 255), 1))
        painter.setBrush(QColor(0, 128, 255))
        size = geometry.handle_size(self._scale())
        half = size / 2
        for _, (hx, hy) in geometry.handles(target).items():
            painter.drawRect(QRectF(hx - half, hy - half, size, size))
        painter.setBrush(Qt.NoBrush)

    # --- text ----------------------------------------------------------------

    def _draw_text_element(self, painter, element, selected: bool):
        reverse = element.reverse_print

        def draw_affordance():
            # Translucent background: a designer affordance must not hide
            # anything underneath it that will still print - true regardless
            # of reverse_print, so a reversed field is still visible and
            # selectable even where it has nothing (yet) to invert. Drawn
            # after the ink when reversed, or it would be inverted along
            # with the real content beneath it instead of just tinting it.
            painter.fillRect(QRectF(element.x, element.y, element.width, element.height),
                             QColor(242, 242, 255, 89))
            painter.setPen(QPen(QColor(0, 0, 255), 2) if selected
                           else QPen(QColor(128, 128, 255), 1))
            painter.setBrush(Qt.NoBrush)
            painter.drawRect(QRectF(element.x, element.y, element.width, element.height))

        if not reverse:
            draw_affordance()

        font_path = element.face(self.document.font_path)
        block = getattr(element, 'block', None)
        # ^FR: white glyphs drawn under a Difference composition invert
        # whatever is already on the canvas under them, rather than being
        # painted a flat colour of their own.
        ink = (255, 255, 255, 255) if reverse else (0, 0, 0, 255)

        # Everything below draws the text in its own upright frame; the frame
        # is what turns. The footprint stays axis-aligned, so the outline and
        # the handles are drawn outside the rotation.
        facing = geometry.text_layout(element)
        painter.save()
        painter.translate(element.x + facing['offset'][0],
                          element.y + facing['offset'][1])
        if facing['angle']:
            painter.rotate(facing['angle'])
        if reverse:
            painter.setCompositionMode(QPainter.CompositionMode_Difference)

        raster = None
        directed = element.by_character(self.document.font_path,
                                        self.document.dpi)
        if block is not None or directed:
            # A ^FB block, or a field laid out a character at a time - by ^FP,
            # in a bitmap font's cells or in font 0 - is rasterised at its
            # printed size, so nothing further is scaled here.
            shown = self.document.display_text(element)
            if not font_path:
                laid = None
            elif block is not None:
                laid = to_qimage(textraster.raster_block(
                    shown, font_path, element.font_height, element.font_width,
                    block, ink, element.char_gap))
            else:
                laid = to_qimage(textraster.raster_directed(
                    shown, font_path, element.font_height, element.font_width,
                    element.direction, element.char_gap, ink))
            if laid is not None:
                painter.drawImage(QPointF(0, -textraster.headroom(
                    element.font_height)), laid)
            elif block is not None:
                self._draw_text_block(painter, element, font_path, block, reverse)
            else:
                self._draw_text_directed(painter, element, font_path, reverse)
            if reverse:
                painter.setCompositionMode(QPainter.CompositionMode_SourceOver)
            painter.restore()
            if reverse:
                draw_affordance()
            return
        if font_path:
            raster = to_qimage(
                textraster.raster(self.document.display_text(element),
                                  font_path, element.font_height, ink))

        if raster is not None:
            # The printer scales the em square to font_width x font_height.
            # Stretching to fill element.width instead would make the text
            # always look like it fits, hiding any difference from what prints.
            h_scale = element.font_width / max(1, element.font_height)
            painter.save()
            painter.translate(textraster.MARGIN, 0)
            painter.scale(h_scale, 1.0)
            painter.setRenderHint(QPainter.SmoothPixmapTransform, True)
            painter.drawImage(QPointF(0, -textraster.headroom(
                element.font_height)), raster)
            painter.restore()
        else:
            self._draw_text_fallback(painter, element, font_path, reverse)

        if reverse:
            painter.setCompositionMode(QPainter.CompositionMode_SourceOver)
        painter.restore()

        if reverse:
            draw_affordance()


    def _draw_text_block(self, painter, element, font_path, block, reverse=False):
        """Wrap with a Qt face when the block cannot be rasterised.

        Which is the ordinary case for a new element: nothing has a font file
        until one is chosen, and without this a block would draw as a single
        unwrapped line, so switching wrapping on would appear to do nothing.
        The lines and where they sit still come from the shared rasteriser, so
        only the glyphs differ from what will print.
        """
        # In the cell the field prints in, which for a bitmap font is not the
        # ^A sizes but their whole-number magnification (TextElement.cell)
        cell = element.cell(self.document.font_path, self.document.dpi)
        family = element.font_family or self.document.font_family or "monospace"
        font = QFont(family)
        font.setPixelSize(max(1, cell.height))
        painter.setFont(font)
        painter.setPen(QColor(255, 255, 255) if reverse else QColor(0, 0, 0))
        metrics = QFontMetricsF(font)
        gap = cell.row_gap
        baseline = textraster.cell_baseline(cell)
        measure, _font = textraster.measurer(font_path, cell.height,
                                             cell.width, gap)
        step = textraster.pitch(cell.height, block)
        marked = textraster.wrap_marked(self.document.display_text(element), font_path,
                                        cell.height, cell.width, block, gap)
        # Inside the block's own box, as the raster is: a ^TB cuts off the
        # line that runs past its height
        painter.save()
        painter.setClipRect(QRectF(0, 0, block.width,
                                   block.depth(len(marked), step)),
                            Qt.IntersectClip)
        for row, (line, last) in enumerate(marked):
            for piece, x in textraster.placements(line, measure, block, last):
                if gap:
                    # A gap goes between the characters, so they are placed
                    # one at a time rather than stretched apart.
                    places, _size, _ends = textraster.layout(
                        piece, measure, 'H', gap, cell.height)
                    self._draw_cells(painter, metrics, places, measure, x,
                                     row * step, baseline)
                    continue
                drawn = metrics.horizontalAdvance(piece) or 1.0
                painter.save()
                painter.translate(x, row * step + baseline)
                painter.scale(max(1.0, measure(piece)) / drawn, 1.0)
                painter.drawText(QPointF(0, 0), piece)
                painter.restore()
        painter.restore()

    def _draw_text_directed(self, painter, element, font_path, reverse=False):
        """A field laid out a character at a time, in a Qt face, when it
        cannot be rasterised - a ^FP field, or any in a bitmap font.

        The characters still go where the shared layout puts them - down a
        column, right to left, apart by the gap, or in a bitmap font's cells
        - so only the glyphs differ from what will print, as with a block.
        """
        places, _size, _ends, measure, cell = element.character_layout(
            self.document.font_path, self.document.dpi,
            self.document.display_text(element))
        family = element.font_family or self.document.font_family or "monospace"
        font = QFont(family)
        font.setPixelSize(max(1, cell.height))
        painter.setFont(font)
        painter.setPen(QColor(255, 255, 255) if reverse else QColor(0, 0, 0))
        self._draw_cells(painter, QFontMetricsF(font), places, measure, 0, 0,
                         textraster.cell_baseline(cell))

    def _draw_cells(self, painter, metrics, places, measure, left, top,
                    baseline):
        """Draw each (character, x, y) of a layout, squeezed to its advance,
        on a baseline `baseline` dots down its row."""
        for piece, x, y in places:
            drawn = metrics.horizontalAdvance(piece) or 1.0
            painter.save()
            painter.translate(left + x, top + y + baseline)
            painter.scale(max(1.0, measure(piece)) / drawn, 1.0)
            painter.drawText(QPointF(0, 0), piece)
            painter.restore()

    def _draw_text_fallback(self, painter, element, font_path, reverse=False):
        """Draw with a Qt face when the font file cannot be rasterised, or
        there is none: font 0 where neither face it is drawn in is installed,
        or a font this app has no cell for."""
        family = element.font_family or self.document.font_family or "monospace"
        font = QFont(family)
        font.setPixelSize(max(1, element.font_height))
        painter.setFont(font)
        metrics = QFontMetricsF(font)
        shown = self.document.display_text(element)
        measured = metrics.horizontalAdvance(shown) or 1.0

        if font_path:
            h_scale = element.font_width / max(1, element.font_height)
        else:
            # No face means the fixed-width estimate - font 0 where neither
            # face it is drawn in is installed, or P-V: every character
            # occupies font_width dots, so the text spans the whole box. Stretch the proportional
            # screen face to match rather than leaving a gap. (A bitmap font
            # never reaches here: it is laid out in its cells by
            # _draw_text_directed.)
            #
            # printed_width(), not element.width: a 90/270-degree ^A
            # orientation has element.width/height already transposed to the
            # on-screen footprint (sync_text_width), so element.width is the
            # run along the text only when the field is upright. printed_width()
            # measures along the text itself, so font_width still stretches the
            # preview once the field is rotated.
            target_width = element.printed_width(font_path, shown)
            h_scale = target_width / measured

        painter.save()
        painter.setPen(QColor(255, 255, 255) if reverse else QColor(0, 0, 0))
        painter.translate(2, textraster.baseline_offset(element.font_height))
        painter.scale(h_scale, 1.0)
        painter.drawText(QPointF(0, 0), shown)
        painter.restore()

    # --- frame ---------------------------------------------------------------

    def _draw_frame_element(self, painter, element, selected: bool):
        # Always draw at the real thickness. Using the frame's own stroke as the
        # selection highlight would hide the thickness setting exactly when it
        # is being changed, since editing leaves the element selected.
        t = max(1, element.thickness)

        # Selection outline first, on the element bounds where the resize
        # handles are: offsetting it would leave a gap from the handles, and
        # drawing it last would eat into the frame's own edge.
        if selected:
            painter.setPen(QPen(QColor(0, 0, 255), 2))
            painter.setBrush(Qt.NoBrush)
            painter.drawRect(QRectF(element.x, element.y, element.width, element.height))

        reverse = element.reverse_print
        if reverse:
            # ^FR replaces the field's own print outright, so colour has
            # nothing left to choose between - white drawn under a
            # Difference composition inverts whatever the canvas already
            # has here, rather than picking a flat colour of its own.
            painter.setCompositionMode(QPainter.CompositionMode_Difference)
            ink = QColor(255, 255, 255)
        else:
            # ^GB's colour: white is what the printer leaves unburnt, so it
            # shows only over something already black - drawing it black
            # instead was the one case where the canvas showed the opposite
            # of what prints.
            white = getattr(element, 'colour', 'B') == 'W'
            ink = QColor(255, 255, 255) if white else QColor(0, 0, 0)
        radius = element.corner_radius() if hasattr(element, 'corner_radius') else 0

        if 2 * t >= min(element.width, element.height):
            # ^GB fills solid once the border meets in the middle
            box = QRectF(element.x, element.y, element.width, element.height)
            painter.setPen(Qt.NoPen)
            painter.setBrush(ink)
            if radius > 0:
                painter.drawRoundedRect(box, radius, radius)
            else:
                painter.fillRect(box, ink)
            painter.setBrush(Qt.NoBrush)
        else:
            # ^GB draws its border inside the w x h box, while a stroke is
            # centred on its path, so inset by half the thickness to put the
            # outer edge on the element bounds.
            pen = QPen(ink)
            pen.setWidthF(t)
            pen.setJoinStyle(Qt.MiterJoin)
            painter.setPen(pen)
            painter.setBrush(Qt.NoBrush)
            box = QRectF(element.x + t / 2, element.y + t / 2,
                         element.width - t, element.height - t)
            inner = max(0.0, radius - t / 2)
            if inner > 0:
                painter.drawRoundedRect(box, inner, inner)
            else:
                painter.drawRect(box)

        if reverse:
            painter.setCompositionMode(QPainter.CompositionMode_SourceOver)


    # --- ellipse -------------------------------------------------------------

    def _draw_ellipse_element(self, painter, element, selected: bool):
        """A ^GE ellipse, its ring cut by the hole zplcore.geometry gives it,
        so this and the GTK canvas cannot draw a different border."""
        # Selection outline first, on the box the handles are on, as a frame's
        # is - the corners of that box are empty, and the ellipse alone would
        # not say where the handles belong.
        if selected:
            painter.setPen(QPen(QColor(0, 0, 255), 2))
            painter.setBrush(Qt.NoBrush)
            painter.drawRect(QRectF(element.x, element.y, element.width, element.height))

        reverse = element.reverse_print
        if reverse:
            # ^FR inverts under the ring's own ink, ignoring its colour, as
            # it does under a frame's border.
            painter.setCompositionMode(QPainter.CompositionMode_Difference)
            ink = QColor(255, 255, 255)
        else:
            # ^GE's colour: white shows only over something already black.
            ink = QColor(255, 255, 255) if element.colour == 'W' else QColor(0, 0, 0)

        # A path's default fill rule is odd-even, so the hole added inside
        # the outer ellipse is left unfilled.
        ring = QPainterPath()
        ring.addEllipse(QRectF(element.x, element.y, element.width, element.height))
        hole = geometry.ellipse_hole(element)
        if hole is not None:
            hx, hy, hw, hh = hole
            ring.addEllipse(QRectF(element.x + hx, element.y + hy, hw, hh))
        painter.fillPath(ring, ink)

        if reverse:
            painter.setCompositionMode(QPainter.CompositionMode_SourceOver)


    # --- diagonal line -------------------------------------------------------

    def _draw_diagonal_element(self, painter, element, selected: bool):
        """A ^GD line, from the corners zplcore.geometry gives it, so this and
        the GTK canvas cannot lean it differently."""
        # Selection outline first, on the box the handles are on, as a frame's
        # is - most of that box is empty, and the line alone would not say
        # where the handles belong.
        if selected:
            painter.setPen(QPen(QColor(0, 0, 255), 2))
            painter.setBrush(Qt.NoBrush)
            painter.drawRect(QRectF(element.x, element.y, element.width, element.height))

        reverse = element.reverse_print
        if reverse:
            # ^FR inverts under the line's own ink, ignoring its colour, as
            # it does under a frame's border.
            painter.setCompositionMode(QPainter.CompositionMode_Difference)
            ink = QColor(255, 255, 255)
        else:
            # ^GD's colour: white shows only over something already black.
            ink = QColor(255, 255, 255) if element.colour == 'W' else QColor(0, 0, 0)

        painter.setPen(Qt.NoPen)
        painter.setBrush(ink)
        painter.drawPolygon(QPolygonF([QPointF(element.x + x, element.y + y)
                                       for x, y in geometry.diagonal_points(element)]))
        painter.setBrush(Qt.NoBrush)

        if reverse:
            painter.setCompositionMode(QPainter.CompositionMode_SourceOver)


    # --- graphic symbol ------------------------------------------------------

    def _draw_graphic_symbol_element(self, painter, element, selected: bool):
        """A ^GS field: the raster zplcore.graphic_symbols draws, which the
        GTK canvas and the preview blit too, turned the way the field faces."""
        reverse = element.reverse_print

        def draw_affordance():
            # The same translucent box a text field has, and for the same
            # reason: an empty cell - a letter that is not A to E - would
            # otherwise leave nothing on the canvas to select. Drawn after the
            # ink when reversed, so it tints rather than being inverted.
            painter.fillRect(QRectF(element.x, element.y, element.width, element.height),
                             QColor(242, 242, 255, 89))
            painter.setPen(QPen(QColor(0, 0, 255), 2) if selected
                           else QPen(QColor(128, 128, 255), 1))
            painter.setBrush(Qt.NoBrush)
            painter.drawRect(QRectF(element.x, element.y, element.width, element.height))

        if not reverse:
            draw_affordance()

        # ^FR: white ink under a Difference composition inverts what is
        # already under the symbols, as it does under text.
        ink = (255, 255, 255, 255) if reverse else (0, 0, 0, 255)
        image = to_qimage(graphic_symbols.raster(
            element.glyphs(), element.font_height, element.font_width, ink))
        if image is not None:
            facing = geometry.turn(element)
            painter.save()
            painter.translate(element.x + facing['offset'][0],
                              element.y + facing['offset'][1])
            if facing['angle']:
                painter.rotate(facing['angle'])
            if reverse:
                painter.setCompositionMode(QPainter.CompositionMode_Difference)
            painter.setRenderHint(QPainter.SmoothPixmapTransform, True)
            painter.drawImage(QPointF(0, 0), image)
            painter.restore()

        if reverse:
            draw_affordance()


    # --- barcode -------------------------------------------------------------

    def _draw_barcode_element(self, painter, element, selected: bool):
        """Draw a barcode the way it will print.

        The layout - which way it faces, where the interpretation line sits,
        what it says - comes from zplcore.geometry, so this and the GTK canvas
        cannot form different opinions about it.
        """
        layout = geometry.barcode_layout(element)
        run = layout['run']
        stack = layout['stack'] + element.text_height()

        painter.save()
        dx, dy = layout['offset']
        painter.translate(element.x + dx, element.y + dy)
        if layout['angle']:
            painter.rotate(layout['angle'])

        reverse = element.reverse_print
        if reverse:
            # ^FR: white bars drawn under a Difference composition invert
            # whatever the canvas already has under them, rather than a
            # background of their own - inverting blank white gives black
            # bars, same as an unreversed barcode, unless something already
            # printed (a filled ^GB, say) is under it.
            painter.setCompositionMode(QPainter.CompositionMode_Difference)
            fg = QColor(255, 255, 255)
        else:
            # White behind the symbol: a barcode the printer cannot read is
            # worse than one that covers something, so it is deliberately
            # opaque.
            painter.fillRect(QRectF(0, 0, run, stack), QColor(255, 255, 255))
            fg = QColor(0, 0, 0)

        painter.setPen(Qt.NoPen)
        painter.setBrush(fg)
        for rx, ry, rw, rh in layout['rects']:
            painter.drawRect(QRectF(rx, ry, rw, rh))
        painter.setBrush(Qt.NoBrush)

        scale = self._scale()
        if layout['error']:
            self._draw_barcode_placeholder(painter, layout, scale)
        if layout['text']:
            self._draw_barcode_text(painter, layout, reverse)
        if reverse:
            painter.setCompositionMode(QPainter.CompositionMode_SourceOver)
        painter.restore()

        # The selection border follows the footprint, which is axis-aligned at
        # every quarter turn, so it is drawn outside the rotation.
        pen = QPen(QColor(0, 179, 0) if selected else QColor(102, 102, 102))
        pen.setWidthF((2 if selected else 1) / max(1e-6, scale))
        painter.setPen(pen)
        painter.setBrush(Qt.NoBrush)
        painter.drawRect(QRectF(element.x, element.y, element.width, element.height))


    def _draw_barcode_placeholder(self, painter, layout, scale):
        """A symbol that could not be built: its area pale red and crossed
        corner to corner, as the GTK canvas draws it, rather than blank
        white that reads as nothing being there. Drawn plainly even on a
        reversed field - it is not ink, so there is nothing to invert."""
        painter.save()
        painter.setCompositionMode(QPainter.CompositionMode_SourceOver)
        x, y, w, h = layout['bars']
        painter.fillRect(QRectF(x, y, w, h), QColor(*geometry.PLACEHOLDER_FILL))
        pen = QPen(QColor(*geometry.PLACEHOLDER_LINE))
        pen.setWidthF(1 / max(1e-6, scale))
        painter.setPen(pen)
        painter.drawLine(QLineF(x, y, x + w, y + h))
        painter.drawLine(QLineF(x + w, y, x, y + h))
        painter.restore()

    def _draw_barcode_text(self, painter, layout, reverse=False):
        """The interpretation line, in dots - not at a constant screen size.

        It is what the printer puts under the bars, so it is measured and
        drawn like any other text on the label.
        """
        text, font_height = layout['text'], max(1, int(layout['font'][1]))
        font_path = layout['font_path'] or self.document.font_path
        ink = (255, 255, 255, 255) if reverse else (0, 0, 0, 255)
        raster = (to_qimage(textraster.raster(text, font_path, font_height, ink))
                  if font_path else None)
        if raster is not None:
            painter.drawImage(
                QPointF(geometry.barcode_text_x(layout, raster.width()),
                        layout['text_y'] - textraster.headroom(font_height)),
                raster)
            return

        font = QFont("sans-serif")
        font.setPixelSize(font_height)
        painter.setFont(font)
        painter.setPen(QColor(255, 255, 255) if reverse else QColor(0, 0, 0))
        metrics = QFontMetricsF(font)
        painter.drawText(
            QPointF(geometry.barcode_text_x(layout,
                                            metrics.horizontalAdvance(text)),
                    layout['text_y']
                    + textraster.baseline_offset(font_height)), text)

    def _draw_image_element(self, painter, element, selected: bool):
        # Re-dithering a large photo costs ~100ms, so while a resize handle is
        # being dragged reuse the last bitmap stretched to the new bounds; the
        # exact one is regenerated on release.
        image = None
        if self.active_handle is not None and self.document.is_selected(element):
            image = element.peek_print_render()
        if image is None:
            image = element.get_print_render(to_qimage)

        if image is not None and not image.isNull():
            painter.save()
            # Smoothing averages the dither dots down to the canvas the way the
            # eye does looking at a real printed label.
            painter.setRenderHint(QPainter.SmoothPixmapTransform, True)
            painter.drawImage(
                QRectF(element.x, element.y, element.width, element.height), image)
            painter.restore()
        else:
            painter.fillRect(QRectF(element.x, element.y, element.width, element.height),
                             QColor(217, 217, 217))
            painter.setPen(QColor(128, 128, 128))
            font = QFont("sans-serif")
            font.setPixelSize(14)
            painter.setFont(font)
            painter.drawText(QPointF(element.x + 5, element.y + element.height / 2),
                             "[No Image]")

        painter.setPen(QPen(QColor(0, 0, 255), 2) if selected
                       else QPen(QColor(77, 77, 77), 1))
        painter.setBrush(Qt.NoBrush)
        painter.drawRect(QRectF(element.x, element.y, element.width, element.height))


    def _draw_stored_graphic_element(self, painter, element, selected: bool):
        """Draw a ^XG/^IM reference: the real image if this session has it,
        otherwise a placeholder naming what it is waiting for."""
        image = element.resolve()
        qimage = to_qimage(image) if image is not None else None

        if qimage is not None and not qimage.isNull():
            painter.save()
            # Each dot magnified as the printer repeats it, not smoothed: the
            # box is the graphic times ^XG's whole magnifications
            painter.setRenderHint(QPainter.SmoothPixmapTransform, False)
            painter.drawImage(
                QRectF(element.x, element.y, element.width, element.height), qimage)
            painter.restore()
        else:
            painter.fillRect(QRectF(element.x, element.y, element.width, element.height),
                             QColor(237, 237, 204))
            painter.setPen(QColor(115, 102, 26))
            font = QFont("sans-serif")
            font.setPixelSize(12)
            painter.setFont(font)
            painter.drawText(QPointF(element.x + 5, element.y + element.height / 2 - 6),
                             f"^{element.command} {element.device_spec}")
            painter.drawText(QPointF(element.x + 5, element.y + element.height / 2 + 10),
                             "(not available this session)")

        pen = QPen(QColor(0, 0, 255), 2) if selected else QPen(QColor(153, 140, 51), 1)
        if not selected:
            pen.setStyle(Qt.CustomDashLine)
            pen.setDashPattern([4, 3])
        painter.setPen(pen)
        painter.setBrush(Qt.NoBrush)
        painter.drawRect(QRectF(element.x, element.y, element.width, element.height))


    # --- mouse ---------------------------------------------------------------

    def mousePressEvent(self, event):
        self.pressed.emit()
        self.finish_nudge()
        lx, ly = self._screen_to_label(event.x(), event.y())
        doc = self.document

        if event.button() == Qt.RightButton:
            return  # handled by contextMenuEvent
        if event.button() != Qt.LeftButton:
            return

        self.active_handle = None
        # Shift adds to the selection instead of replacing it; Ctrl picks
        # exactly the element under the pointer, one inside a group included,
        # rather than its whole group. The rules are the document's - the
        # canvas only says which keys were down.
        additive = bool(event.modifiers() & Qt.ShiftModifier)
        direct = bool(event.modifiers() & Qt.ControlModifier)

        # A handle of the resize target - the selected element, or a whole
        # selected group - wins over anything under the pointer
        target = doc.resize_target()
        if target is not None:
            handle = geometry.handle_at_point(lx, ly, target, self._scale())
            if handle:
                self.active_handle = handle
                self.resize_origin = geometry.resize_origin(target)
                self.drag_start = (lx, ly)
                return

        clicked_element = doc.element_at(lx, ly)

        # Nothing under the pointer: start a rubber band, which selects what it
        # is dragged over and clears the selection if it is dragged over nothing.
        if clicked_element is None:
            self.band_origin = self.band_now = (lx, ly)
            self.band_additive = additive
            self.band_direct = direct
            self.last_click_element = None
            if not additive:
                doc.clear_selection()
            self.update()
            return

        # Double click, tracked here rather than left to the toolkit so the
        # interval stays the 500ms the spec names, on the same element.
        now = time.time()
        if (not additive and not direct
                and self.last_click_element is clicked_element
                and clicked_element is not None
                and (now - self.last_click_time) < 0.5):
            self.elementDoubleClicked.emit(clicked_element)
            self.last_click_time = 0.0
            self.last_click_element = None
            return

        self.last_click_time = now
        self.last_click_element = clicked_element

        doc.select(clicked_element, additive, direct)
        # An additive click is a selection gesture, not the start of a drag:
        # picking up the group on the same click would move it by whatever the
        # pointer wandered before the button came back up.
        if clicked_element is not None and not additive:
            self.drag_start = (lx, ly)
            self.move_origin = geometry.selection_bounds(doc.selection)
        self.update()

    def mouseDoubleClickEvent(self, event):
        # Qt delivers the second click of a pair as a double-click event rather
        # than a press, so it is routed back through the press handler, which
        # owns the 500ms rule.
        self.mousePressEvent(event)

    def mouseMoveEvent(self, event):
        self._update_cursor(event)
        self.pointerMoved.emit(self._screen_to_label(event.x(), event.y()))

        doc = self.document
        if self.band_origin is not None:
            self.band_now = self._screen_to_label(event.x(), event.y())
            self.update()
            return

        if not self.drag_start or not doc.selection:
            return

        lx, ly = self._screen_to_label(event.x(), event.y())
        self._drag_to(lx - self.drag_start[0], ly - self.drag_start[1],
                      event.modifiers())

    def _drag_to(self, dx, dy, modifiers):
        """Apply a drag of (dx, dy) from the press, with the keys now held.

        Both a move and a resize are measured from the press: a resize because
        the box snaps back to its printed size after every event, a move because
        a snap to the grid rounds, and either, measured from the last event,
        would throw a slow drag's small steps away. Alt held means no snapping;
        Shift held keeps a move to one axis. Shift at the press means add to the
        selection, and an additive click starts no drag, so the two never meet.
        """
        doc = self.document
        self._drag_delta = (dx, dy)
        grid = None if modifiers & Qt.AltModifier else self._grid
        scale = self._scale()
        if self.active_handle:
            target = doc.resize_target()
            moving = (target.members if isinstance(target, geometry.GroupBox)
                      else [target])
            dx, dy = snap.resize_delta(doc, self.resize_origin, self.active_handle,
                                       dx, dy, grid, moving=moving, scale=scale)
            geometry.resize_by_handle(doc, target, self.active_handle, dx, dy,
                                      origin=self.resize_origin)
        else:
            # The whole selection moves together, clamped as one box.
            moving = doc.selection
            snap.drag_selection(doc, moving, self.move_origin, dx, dy, grid,
                                lock_axis=bool(modifiers & Qt.ShiftModifier), scale=scale)
        # Read from where the box came to rest, so a guide never claims a
        # match the printed size did not keep.
        self.guides = (snap.guides(doc, moving, self.active_handle)
                       if snap.snapping_elements(grid) else [])
        self._drag_changed = True
        self.update()

    def event(self, event):
        # Alt held mid-drag is the snap's bypass. Let through, the window's
        # menu bar takes a press and release of Alt as a request for the
        # keyboard, and keeps the focus - and the Alt release - from then on.
        # It decides on the ShortcutOverride, so the canvas keeps that one.
        if (event.type() == QEvent.ShortcutOverride and self.drag_start
                and event.key() == Qt.Key_Alt):
            event.accept()
            return True
        if event.type() == QEvent.ToolTip:
            # Only a placeholder explains itself; the rest of the canvas has
            # no tooltip. A paragraph, so Qt word-wraps it (tip_markup).
            reason = self.blank_reason_at(event.x(), event.y())
            if reason:
                QToolTip.showText(event.globalPos(),
                                  "<p>" + html.escape(reason, quote=False) + "</p>",
                                  self)
            else:
                QToolTip.hideText()
                event.ignore()
            return True
        return super().event(event)

    def blank_reason_at(self, x: float, y: float) -> Optional[str]:
        """Why the element under this point of the canvas draws a
        placeholder, or None - nothing there, or nothing wrong with it."""
        element = self.document.element_at(*self._screen_to_label(x, y))
        return element.blank_reason() if element is not None else None

    def _redrag(self, event):
        """Shift or Alt went down or up mid-drag: redo the drag with the keys
        held now. True if there was a drag to redo."""
        flag = {Qt.Key_Shift: Qt.ShiftModifier,
                Qt.Key_Alt: Qt.AltModifier}.get(event.key())
        if (flag is None or self._drag_delta is None or not self.drag_start
                or not self.document.selection):
            return False
        # The key's own state from whether it went down or up: what a key
        # event says of the modifier it is itself is not the same everywhere.
        held = int(event.modifiers()) & ~int(flag)
        if event.type() == QEvent.KeyPress:
            held |= int(flag)
        self._drag_to(*self._drag_delta, Qt.KeyboardModifiers(held))
        return True

    def wheelEvent(self, event):
        """Ctrl+wheel zooms about the pointer; a plain wheel scrolls."""
        if not event.modifiers() & Qt.ControlModifier:
            event.ignore()          # let the scroll area have it
            return
        step = event.angleDelta().y()
        if not step:
            return
        self.zoomAt.emit(event.pos(), step > 0)
        event.accept()

    def mouseReleaseEvent(self, event):
        if event.button() != Qt.LeftButton:
            return
        if self.band_origin is not None:
            self._finish_band()
            return
        self.drag_start = None
        self.active_handle = None
        self.resize_origin = None
        self.move_origin = None
        self._drag_delta = None
        if self.guides:
            self.guides = []
            self.update()
        if self._drag_changed:
            # A drag is one change, reported once it finishes, so it is one undo
            # entry rather than one per motion event.
            self._drag_changed = False
            self.update()
            self.documentChanged.emit()

    _ARROWS = {Qt.Key_Left: (-1, 0), Qt.Key_Right: (1, 0),
               Qt.Key_Up: (0, -1), Qt.Key_Down: (0, 1)}

    def keyPressEvent(self, event):
        """An arrow key nudges the selection: one dot, or ten with Shift.

        Ctrl and Alt are left alone, and so is an arrow with nothing selected,
        so the scroll area behind the canvas still gets it.
        """
        if self._redrag(event):
            event.accept()
            return
        signs = self._ARROWS.get(event.key())
        if (signs is None or not self.document.selection
                or event.modifiers() & (Qt.ControlModifier | Qt.AltModifier)):
            super().keyPressEvent(event)
            return
        big = bool(event.modifiers() & Qt.ShiftModifier)
        if geometry.nudge_selection(self.document, self.document.selection,
                                    *signs, big=big):
            self._nudge_changed = True
            self.update()
        event.accept()

    def keyReleaseEvent(self, event):
        if self._redrag(event):
            event.accept()
            return
        # A held key sends a release before each repeat; only the last one,
        # when the key really comes up, ends the press.
        if event.key() in self._ARROWS and not event.isAutoRepeat():
            self.finish_nudge()
        super().keyReleaseEvent(event)

    def focusOutEvent(self, event):
        self.finish_nudge()
        super().focusOutEvent(event)

    def finish_nudge(self):
        """Report the nudging done since the last report, as one change.

        Held down, an arrow repeats about thirty times a second; reported
        press by press it would push the whole undo history out in two
        seconds. So, like a drag, a press is one undo entry however long it
        is held - reported when the key comes up, or before anything else
        (a click, undo, losing the focus) could act on the moved elements.
        """
        if self._nudge_changed:
            self._nudge_changed = False
            self.documentChanged.emit()

    def _finish_band(self):
        """Select what the rubber band was dragged over, and put it away."""
        doc = self.document
        (x0, y0), (x1, y1) = self.band_origin, self.band_now
        self.band_origin = self.band_now = None
        caught = geometry.elements_in_box(doc.elements, x0, y0, x1, y1)
        if self.band_additive:
            doc.extend_selection(caught, self.band_direct)
        else:
            doc.select_many(caught, self.band_direct)
        # A band changes the selection, never the document, so it is not a
        # change to undo - only a redraw.
        self.update()

    def leaveEvent(self, event):
        if not self.active_handle:
            self._set_cursor(None)
        self.pointerMoved.emit(None)

    # --- dropping from the palette -------------------------------------------

    def drag_picture(self, kind: str) -> QPixmap:
        """The element a palette drag of `kind` would drop, drawn as this
        canvas draws it at the current zoom. A drop centres the element on
        the pointer, so the drag holds this at its centre."""
        element = self.document.drop_preview(kind, (0, 0))
        scale = self._scale()
        pad = 2             # room for an outline drawn astride the box's edge
        pixmap = QPixmap(math.ceil(element.width * scale) + 2 * pad,
                         math.ceil(element.height * scale) + 2 * pad)
        pixmap.fill(Qt.transparent)
        painter = QPainter(pixmap)
        painter.translate(pad, pad)
        painter.scale(scale, scale)
        painter.translate(-element.x, -element.y)
        self._draw_element(painter, element, False)
        painter.end()
        return pixmap

    def dragEnterEvent(self, event):
        if event.mimeData().hasFormat(PALETTE_MIME):
            event.acceptProposedAction()

    def dragMoveEvent(self, event):
        if event.mimeData().hasFormat(PALETTE_MIME):
            event.acceptProposedAction()

    def dropEvent(self, event):
        """A palette button let go over the canvas: say which, and where in dots."""
        if not event.mimeData().hasFormat(PALETTE_MIME):
            return
        event.acceptProposedAction()
        kind = bytes(event.mimeData().data(PALETTE_MIME)).decode()
        lx, ly = self._screen_to_label(event.pos().x(), event.pos().y())
        self.elementDropped.emit(kind, lx, ly)

    def _set_cursor(self, shape):
        if shape == self._cursor_shape:
            return
        self._cursor_shape = shape
        if shape is None:
            self.unsetCursor()
        else:
            self.setCursor(shape)

    def _update_cursor(self, event):
        """Show a directional resize cursor over the selected element's handles."""
        if self.active_handle:
            self._set_cursor(self.HANDLE_CURSORS.get(self.active_handle))
            return
        shape = None
        target = self.document.resize_target()
        if target is not None:
            lx, ly = self._screen_to_label(event.x(), event.y())
            handle = geometry.handle_at_point(lx, ly, target, self._scale())
            if handle:
                shape = self.HANDLE_CURSORS.get(handle)
        self._set_cursor(shape)

    # --- context menu --------------------------------------------------------

    def contextMenuEvent(self, event):
        lx, ly = self._screen_to_label(event.x(), event.y())
        doc = self.document
        element = doc.element_at(lx, ly)
        if element is None:
            return

        # select() rather than an assignment, so right-clicking one element of
        # a group does not throw the rest of the group away.
        doc.select(element)
        self.update()

        menu = QMenu(self)
        print_action = menu.addAction("Print This Element")
        print_action.setCheckable(True)
        print_action.setChecked(element.print_enabled)
        menu.addSeparator()

        # Commands the window carries out, as it does from its Edit menu
        requested = {menu.addAction(label): command for label, command in
                     (("Cut", 'cut'), ("Copy", 'copy'), ("Duplicate", 'duplicate'))}
        menu.addSeparator()
        requested[menu.addAction("Delete")] = 'delete'
        menu.addSeparator()

        group = menu.addAction("Group")
        ungroup = menu.addAction("Ungroup")
        remove = menu.addAction("Remove from Group")
        group.setEnabled(doc.can_group())
        ungroup.setEnabled(doc.can_ungroup())
        remove.setEnabled(doc.can_remove_from_group())
        menu.addSeparator()

        front = menu.addAction("Bring to Front")
        forward = menu.addAction("Bring Forward")
        backward = menu.addAction("Send Backward")
        back = menu.addAction("Send to Back")

        can_raise, can_lower = doc.can_raise(), doc.can_lower()
        front.setEnabled(can_raise)
        forward.setEnabled(can_raise)
        backward.setEnabled(can_lower)
        back.setEnabled(can_lower)
        menu.addSeparator()

        # The right click has already made this element the primary, which is
        # what Properties opens on - the member pointed at, in a group.
        requested[menu.addAction("Properties")] = 'properties'

        chosen = menu.exec_(event.globalPos())
        if chosen is None:
            return
        if chosen in requested:
            # The window records its own undo entry, if the command makes one
            self.editRequested.emit(requested[chosen])
            return
        if chosen is print_action:
            # Keeps the element in the design and in the saved file, but off the
            # printed label - how a user suppresses something that would
            # otherwise print through an image covering it.
            element.print_enabled = print_action.isChecked()
        elif chosen is group:
            doc.group_selected()
        elif chosen is ungroup:
            doc.ungroup_selected()
        elif chosen is remove:
            doc.remove_from_group()
        elif chosen is front:
            doc.bring_to_front()
        elif chosen is forward:
            doc.bring_forward()
        elif chosen is backward:
            doc.send_backward()
        elif chosen is back:
            doc.send_to_back()
        self.commit()
