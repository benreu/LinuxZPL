"""
The GTK design canvas: a Gtk.DrawingArea that draws the label and edits it
under the mouse.

The canvas is a proof of what the printer will produce, not an approximation of
it. Images are drawn as the 1-bit dithered bitmap the printer receives, with
white transparent, because a thermal head only adds black and cannot erase -
anything drawn opaque would hide something that still prints. Text is drawn at
the width it will really print. Designer affordances are translucent for the
same reason.

The document, the geometry of editing and the text raster live in zplcore, so
this file is only the GTK half: Cairo painting, events and cursors.
"""

import io as _io
import math
import time
from typing import List, Optional, Tuple

import cairo
import gi

gi.require_version('Gtk', '3.0')
from gi.repository import Gdk, GdkPixbuf, GObject, Gtk

from zplcore import geometry, graphic_store, graphic_symbols, snap, textraster, view
from zplcore.model import (BarcodeElement, DesignElement, Document,
                           FrameElement, ImageElement, StoredGraphicElement,
                           TextElement)

# What a palette button carries while it is dragged onto the canvas: the kind
# of element to add, by name ('text', 'frame', ...). Only ever passed between
# this app's own widgets.
PALETTE_TARGET = 'application/x-linuxzpl-element'


def palette_targets() -> list:
    return [Gtk.TargetEntry.new(PALETTE_TARGET, Gtk.TargetFlags.SAME_APP, 0)]


def to_pixbuf(pil_image) -> Optional[GdkPixbuf.Pixbuf]:
    """A PIL RGBA image as a GdkPixbuf, via PNG."""
    if pil_image is None:
        return None
    try:
        if pil_image.mode != 'RGBA':
            pil_image = pil_image.convert('RGBA')
        buf = _io.BytesIO()
        pil_image.save(buf, format='PNG')
        buf.seek(0)
        loader = GdkPixbuf.PixbufLoader.new_with_type('png')
        loader.write(buf.read())
        loader.close()
        return loader.get_pixbuf()
    except Exception:
        return None


def _rounded_path(context, x, y, width, height, radius):
    """A rectangle path, with ^GB's rounded corners when it asks for them."""
    radius = max(0.0, min(radius, min(width, height) / 2))
    if radius <= 0:
        context.rectangle(x, y, width, height)
        return
    context.new_sub_path()
    context.arc(x + width - radius, y + radius, radius, -math.pi / 2, 0)
    context.arc(x + width - radius, y + height - radius, radius, 0, math.pi / 2)
    context.arc(x + radius, y + height - radius, radius, math.pi / 2, math.pi)
    context.arc(x + radius, y + radius, radius, math.pi, 3 * math.pi / 2)
    context.close_path()


def _ellipse_path(context, x, y, width, height):
    """An ellipse path filling the box, as a sub-path of its own so a second
    one can cut a hole in it."""
    context.save()
    context.translate(x + width / 2, y + height / 2)
    context.scale(width / 2, height / 2)
    context.new_sub_path()
    context.arc(0, 0, 1, 0, 2 * math.pi)
    context.close_path()
    context.restore()



class DesignCanvas(Gtk.DrawingArea):
    """Canvas widget for designing ZPL layouts with drag and drop.

    Holds a zplcore Document and forwards the document operations to it, so the
    window can go on treating the canvas as the design while the behaviour
    itself is shared with the Qt frontend.
    """

    __gsignals__ = {
        'element-double-clicked': (GObject.SignalFlags.RUN_FIRST, None, (object,)),
        'scale-changed': (GObject.SignalFlags.RUN_FIRST, None, ()),
        # (pointer x, pointer y, in) - a request rather than a notification.
        # Keeping the dot under the pointer needs its position measured before
        # the zoom moves everything, and the window owns the scrollbars, so the
        # window applies the whole thing.
        'zoom-at': (GObject.SignalFlags.RUN_FIRST, None, (float, float, bool)),
        # 'cut', 'copy', 'duplicate', 'delete' or 'properties', chosen from
        # the right-click menu. The window owns the clipboard and the
        # Properties panel, so it carries the command out.
        'edit-requested': (GObject.SignalFlags.RUN_FIRST, None, (str,)),
        # (kind, x, y in dots) - a palette button let go over the canvas. The
        # window adds the element, since it owns the + Image file chooser.
        'element-dropped': (GObject.SignalFlags.RUN_FIRST, None, (str, int, int)),
        # Where the pointer is, as (x, y) in dots, or None once it has left:
        # the status bar's readout and the rulers' markers follow it.
        'pointer-moved': (GObject.SignalFlags.RUN_FIRST, None, (object,)),
        # A mouse button went down, before the canvas acts on it: the
        # Properties panel records the edits it has made so far as their own
        # undo entry.
        'pressed': (GObject.SignalFlags.RUN_FIRST, None, ()),
    }

    # Cursor shown while hovering each resize handle
    HANDLE_CURSORS = {
        'tl': 'nw-resize', 'tm': 'n-resize', 'tr': 'ne-resize',
        'ml': 'w-resize',                    'mr': 'e-resize',
        'bl': 'sw-resize', 'bm': 's-resize', 'br': 'se-resize',
    }

    def __init__(self, on_change_callback=None, label_width: int = 812,
                 label_height: int = 1218, document: Optional[Document] = None):
        super().__init__()

        self.document = document if document is not None else Document(
            label_width, label_height)

        # What the canvas is showing. `zoom` is display pixels per dot, or None
        # while a fit mode is deciding it; `fit` says which fit. The widget's
        # own size is a consequence of the scale, so the fit is measured
        # against the visible area the window reports, never against self -
        # measuring against self is a feedback loop.
        self.zoom = None
        self.fit = view.FIT_LABEL
        self._view_size = (600, 600)
        self.set_halign(Gtk.Align.CENTER)
        self.set_valign(Gtk.Align.CENTER)
        self.on_change_callback = on_change_callback
        self.drag_start: Optional[Tuple[int, int]] = None
        self._drag_changed = False                # a drag moved something
        self._nudge_changed = False               # an arrow key moved something
        self.last_click_time = 0
        self.last_click_element = None
        self.active_handle: Optional[str] = None  # which handle is being dragged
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
        self.band_origin: Optional[Tuple[int, int]] = None
        self.band_now: Optional[Tuple[int, int]] = None
        self.band_additive = False
        self.band_direct = False
        self._cursor_name: Optional[str] = None   # cursor currently set
        self._cursor_cache = {}
        # The window's grid (zplcore.grid.Grid), shared by reference so the View
        # menu and Grid Settings change what is drawn and snapped to here.
        self._grid = None

        self.connect("draw", self.on_draw)
        self.connect("scroll-event", self.on_scroll)
        self.connect("button-press-event", self.on_button_press)
        self.connect("button-release-event", self.on_button_release)
        self.connect("motion-notify-event", self.on_motion)
        self.connect("leave-notify-event", self.on_leave)
        self.connect("key-press-event", self.on_key_press)
        self.connect("key-release-event", self.on_key_release)
        self.connect("focus-out-event", lambda *_: self.finish_nudge())
        # Only a placeholder explains itself; the rest of the canvas has no
        # tooltip (_on_query_tooltip).
        self.set_has_tooltip(True)
        self.connect("query-tooltip", self._on_query_tooltip)
        # Arrow keys nudge only while the canvas has the focus, so they go on
        # moving the cursor in an entry; a click on the canvas gives it.
        self.set_can_focus(True)
        self.drag_dest_set(Gtk.DestDefaults.ALL, palette_targets(), Gdk.DragAction.COPY)
        self.connect("drag-data-received", self.on_drag_data_received)

        self.set_events(Gdk.EventMask.BUTTON_PRESS_MASK |
                        Gdk.EventMask.BUTTON_RELEASE_MASK |
                        Gdk.EventMask.POINTER_MOTION_MASK |
                        Gdk.EventMask.SCROLL_MASK |
                        Gdk.EventMask.SMOOTH_SCROLL_MASK |
                        Gdk.EventMask.LEAVE_NOTIFY_MASK |
                        Gdk.EventMask.KEY_PRESS_MASK |
                        Gdk.EventMask.KEY_RELEASE_MASK)

    # --- the document, forwarded ---------------------------------------------
    #
    # The window still says design_canvas.elements and design_canvas.to_zpl();
    # these keep that working while the document itself lives in the core.

    @property
    def elements(self) -> List[DesignElement]:
        return self.document.elements

    @property
    def selected_element(self) -> Optional[DesignElement]:
        return self.document.selected_element

    @selected_element.setter
    def selected_element(self, element):
        self.document.selected_element = element

    @property
    def label_width(self) -> int:
        return self.document.label_width

    @label_width.setter
    def label_width(self, value):
        self.document.label_width = value

    @property
    def label_height(self) -> int:
        return self.document.label_height

    @label_height.setter
    def label_height(self, value):
        self.document.label_height = value

    @property
    def dpi(self) -> int:
        return self.document.dpi

    @dpi.setter
    def dpi(self, value):
        self.document.dpi = value

    @property
    def font_path(self):
        return self.document.font_path

    @property
    def font_family(self):
        return self.document.font_family

    @property
    def printer_font_name(self):
        return self.document.printer_font_name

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
        self.sync_size()

    def _changed(self):
        """Redraw and report one change, so the window records one undo entry."""
        self.queue_draw()
        if self.on_change_callback:
            self.on_change_callback()

    def _added(self, element):
        self.queue_draw()
        if self.on_change_callback:
            self.on_change_callback()
        return element

    def add_text_element(self, text: str = "New Text", at=None):
        return self._added(self.document.add_text_element(text, at=at))

    def add_time_element(self, text: str = "%m/%d/%y", at=None):
        return self._added(self.document.add_time_element(text, at=at))

    def add_serial_element(self, text: str = "1", at=None):
        return self._added(self.document.add_serial_element(text, at=at))

    def add_numbered_element(self, number: int = 1, prompt=None, at=None):
        return self._added(self.document.add_numbered_element(number, prompt, at=at))

    def add_frame_element(self, at=None):
        return self._added(self.document.add_frame_element(at=at))

    def add_circle_element(self, at=None):
        return self._added(self.document.add_circle_element(at=at))

    def add_ellipse_element(self, at=None):
        return self._added(self.document.add_ellipse_element(at=at))

    def add_diagonal_element(self, at=None):
        return self._added(self.document.add_diagonal_element(at=at))

    def add_graphic_symbol_element(self, code: str = 'A', at=None):
        return self._added(self.document.add_graphic_symbol_element(code, at=at))

    def add_barcode_element(self, at=None):
        return self._added(self.document.add_barcode_element(at=at))

    def add_image_element(self, image_path: str, at=None, **page_and_crop):
        return self._added(self.document.add_image_element(image_path, at=at,
                                                           **page_and_crop))

    def add_stored_graphic_element(self, command: str = 'XG',
                                   device_spec: str = 'R:UNKNOWN.GRF', at=None):
        return self._added(self.document.add_stored_graphic_element(command, device_spec, at=at))

    def remove_selected(self):
        if self.document.remove_selected():
            self._changed()

    def bring_forward(self):
        if self.document.bring_forward():
            self._changed()

    def send_backward(self):
        if self.document.send_backward():
            self._changed()

    def bring_to_front(self):
        if self.document.bring_to_front():
            self._changed()

    def send_to_back(self):
        if self.document.send_to_back():
            self._changed()

    def align_selected(self, edge: str):
        if self.document.align_selected(edge):
            self._changed()

    def group_selected(self):
        if self.document.group_selected():
            self._changed()

    def ungroup_selected(self):
        if self.document.ungroup_selected():
            self._changed()

    def remove_from_group(self):
        if self.document.remove_from_group():
            self._changed()

    def duplicate_selected(self) -> int:
        count = self.document.duplicate_selected()
        if count:
            self._changed()
        return count

    def snapshot(self):
        return self.document.snapshot()

    def restore(self, snap):
        self.document.restore(snap)
        self.queue_draw()

    def clear(self):
        self.document.clear()
        self.queue_draw()

    def rescale(self, factor: float) -> None:
        self.document.rescale(factor)
        self.queue_draw()

    def sync_text_width(self, element) -> None:
        self.document.sync_text_width(element)

    def set_font(self, font_path: str, font_family: str, printer_font_name: str):
        self.document.set_font(font_path, font_family, printer_font_name)
        self.queue_draw()

    def set_element_font(self, element, font_path: str, font_family: str,
                         printer_font_name: str):
        self.document.set_element_font(element, font_path, font_family,
                                       printer_font_name)
        self.queue_draw()

    def to_zpl(self, *, explicit_flips: bool = False) -> str:
        return self.document.to_zpl(explicit_flips=explicit_flips)

    def set_label_size(self, width: int, height: int):
        self.document.set_label_size(width, height)
        self.sync_size()

    # --- coordinates ---------------------------------------------------------

    def _scale(self) -> float:
        """Display pixels per dot: the zoom, or whichever fit is in force."""
        if self.zoom is not None:
            return self.zoom
        vw, vh = self._view_size
        if self.fit == view.FIT_WIDTH:
            return view.fit_width(vw, self.label_width)
        return view.fit_scale(vw, vh, self.label_width, self.label_height)

    def _screen_to_label(self, x: float, y: float) -> Tuple[int, int]:
        return geometry.screen_to_label(x, y, self._scale())

    def set_view_size(self, width: int, height: int):
        """The visible area the canvas is being shown in, from the window."""
        size = (max(1, int(width)), max(1, int(height)))
        if size == self._view_size:
            return
        self._view_size = size
        if self.zoom is None:      # a fit follows the area it is fitting into
            self.sync_size()

    def set_zoom(self, zoom):
        """Show the label at a fixed scale, or None to go back to fitting."""
        self.zoom = None if zoom is None else view.clamp_zoom(zoom)
        self.sync_size()

    def set_fit(self, mode: str):
        """Fit the whole label, or its width, and follow the view from now on."""
        self.fit = mode
        self.set_zoom(None)

    def zoom_in(self):
        self.set_zoom(view.zoom_in(self._scale()))

    def zoom_out(self):
        self.set_zoom(view.zoom_out(self._scale()))

    def sync_size(self):
        """Size the widget to the label at the current scale.

        The label is drawn from the widget's own origin, so the widget has to
        be exactly as big as the label is on screen: that is what gives the
        scrolled window something to scroll and what lets it centre the canvas
        when it is smaller than the view. Without it the canvas was whatever
        height the viewport happened to be and the bottom of a tall label was
        drawn outside the widget, clipped and unreachable.
        """
        self.queue_resize()
        self.queue_draw()
        self.emit('scale-changed')

    # The size is asked for rather than set, so it is re-read on every
    # allocation. A set_size_request that shrinks does not reach the viewport
    # on its own - growing raises the minimum it must honour, shrinking asks
    # nothing of it - and zooming back out would leave the canvas at the size
    # it had when it was biggest.
    def do_get_preferred_width(self):
        width = max(1, int(round(self.label_width * self._scale())))
        return width, width

    def do_get_preferred_height(self):
        height = max(1, int(round(self.label_height * self._scale())))
        return height, height

    # --- text ----------------------------------------------------------------

    def _render_text_pil(self, context, element, font_path: str,
                        ink=(0, 0, 0, 255)) -> bool:
        """Draw the element's text with the shared raster. True on success.

        Rasterised by zplcore.textraster, with the same library that measures
        the string for printed_width(), so the glyphs and the box that claims
        to contain them cannot disagree. `ink` is white instead of black for a
        ^FR field.
        """
        block = getattr(element, 'block', None)
        above = textraster.headroom(element.font_height)
        if block is not None or element.by_character(self.document.font_path,
                                                     self.document.dpi):
            # A ^FB block, or a field laid out a character at a time, is
            # rasterised at its printed size, so nothing further is scaled
            # here.
            shown = self.document.display_text(element)
            if block is not None:
                drawn = textraster.raster_block(
                    shown, font_path, element.font_height, element.font_width,
                    block, ink, element.char_gap)
            else:
                drawn = textraster.raster_directed(
                    shown, font_path, element.font_height, element.font_width,
                    element.direction, element.char_gap, ink)
            pixbuf = to_pixbuf(drawn)
            if not pixbuf:
                return False
            context.save()
            Gdk.cairo_set_source_pixbuf(context, pixbuf, 0, -above)
            context.paint()
            context.restore()
            return True

        pixbuf = to_pixbuf(
            textraster.raster(self.document.display_text(element),
                              font_path, element.font_height, ink))
        if not pixbuf:
            return False

        # The printer scales the em square to font_width x font_height.
        # Stretching to fill element.width instead would make the text always
        # look like it fits, hiding any difference from what actually prints.
        h_scale = element.font_width / max(1, element.font_height)
        context.save()
        context.translate(textraster.MARGIN, 0)
        context.scale(h_scale, 1.0)
        Gdk.cairo_set_source_pixbuf(context, pixbuf, 0, -above)
        context.paint()
        context.restore()
        return True

    def on_draw(self, widget, context):
        """Draw the canvas and elements."""
        # Every edit ends in a paint, so this is where a field following the
        # one before it catches up with whatever that one has become.
        self.document.follow_chains()
        # Draw white background
        context.set_source_rgb(1, 1, 1)
        context.paint()

        # Determine scale to map label coordinates -> display coordinates
        scale_factor = self._scale()

        # Apply uniform scaling so all drawing uses label-space coordinates
        context.save()
        context.scale(scale_factor, scale_factor)

        # Draw label boundary (light gray dashed line) in label coordinates
        context.set_source_rgb(0.8, 0.8, 0.8)
        context.set_line_width(1.0 / max(1e-6, scale_factor))
        context.set_dash([5, 5], 0)
        context.rectangle(0, 0, self.label_width, self.label_height)
        context.stroke()
        context.set_dash([], 0)

        # ^IL: a stored image this format loads at ^FO0,0, underneath its
        # fields - not one of self.elements, so drawn here rather than through
        # _draw_element.
        self._draw_image_load(context)
        # Over the background image and under every field, so the fields are
        # never behind a line and the lines still show across the image.
        self._draw_grid(context, scale_factor)

        # Draw elements in label coordinates (context is scaled)
        for element in self.elements:
            selected = self.document.is_selected(element)
            if element.print_enabled:
                self._draw_element(context, element, selected)
            else:
                # Dim it so the canvas shows what the file contains, while
                # keeping the element selectable and draggable.
                context.push_group()
                self._draw_element(context, element, selected)
                context.pop_group_to_source()
                context.paint_with_alpha(0.35)

        self._draw_group_outlines(context, scale_factor)
        target = self.document.resize_target()
        if target is not None:
            self._draw_handles(context, target)
        self._draw_guides(context, scale_factor)
        self._draw_band(context, scale_factor)

        context.restore()
    
    # Pale blue rather than grey: a grey hairline across the label reads as a
    # printed rule, and the canvas shows what prints. Translucent, so a ^IL
    # image beneath stays visible.
    GRID_MINOR = (70 / 255, 130 / 255, 230 / 255, 45 / 255)
    GRID_MAJOR = (70 / 255, 130 / 255, 230 / 255, 100 / 255)

    def _draw_grid(self, context, scale: float):
        """The grid's lines across the label, those inside the clip only.

        The clip is the area being repainted, already in dots because the
        context is scaled; a line outside it would be drawn and thrown away.
        Unantialiased at one pixel wide, so every line is crisp at any zoom.
        """
        grid = self.grid
        if grid is None or not grid.shown:
            return
        x0, y0, x1, y1 = context.clip_extents()
        left, right = max(0.0, x0), min(float(self.label_width), x1)
        top, bottom = max(0.0, y0), min(float(self.label_height), y1)
        if left > right or top > bottom:
            return
        dpi = self.document.dpi
        minor, major = [], []
        for x, is_major in grid.lines(left, right, scale, dpi):
            (major if is_major else minor).append((x, top, x, bottom))
        for y, is_major in grid.lines(top, bottom, scale, dpi):
            (major if is_major else minor).append((left, y, right, y))
        for colour, lines in ((self.GRID_MINOR, minor), (self.GRID_MAJOR, major)):
            if lines:
                context.set_source_rgba(*colour)
                self._hairlines(context, scale, lines)

    @staticmethod
    def _hairlines(context, scale: float, lines):
        """Stroke one-pixel lines, given in dots, on the pixel each one's
        position falls in - where Qt draws an unantialiased cosmetic line, so
        the two frontends light the same pixels at every zoom. 609 dots at 0.75
        is 456.75 pixels, which is row 456 in both.

        Drawn in the widget's own pixels: a line one pixel wide centred on a
        pixel boundary, unantialiased, lands on whichever side cairo rounds to.
        """
        scale = max(1e-6, scale)
        context.save()
        context.scale(1 / scale, 1 / scale)
        context.set_antialias(cairo.Antialias.NONE)
        context.set_line_width(1)
        for ax, ay, bx, by in lines:
            if ax == bx:
                px = math.floor(ax * scale + 1e-9) + 0.5
                context.move_to(px, ay * scale)
                context.line_to(px, by * scale)
            else:
                py = math.floor(ay * scale + 1e-9) + 0.5
                context.move_to(ax * scale, py)
                context.line_to(bx * scale, py)
        context.stroke()
        context.restore()

    # Magenta, the colour drawing programs give a snap guide: nothing else on
    # the canvas uses it, so a guide never reads as an outline or a rule.
    GUIDE = (230 / 255, 0, 140 / 255)

    def _draw_guides(self, context, scale: float):
        """What the dragged box has lined up with, while the drag lasts."""
        if self.guides:
            context.set_source_rgb(*self.GUIDE)
            self._hairlines(context, scale, self.guides)

    def _draw_element(self, context, element: DesignElement, selected: bool):
        """Draw a single element."""
        if element.element_type == 'text':
            self._draw_text_element(context, element, selected)
        elif element.element_type in ('frame', 'circle'):
            # A ^GC circle is a ^GB square rounded by half its side
            self._draw_frame_element(context, element, selected)
        elif element.element_type == 'ellipse':
            self._draw_ellipse_element(context, element, selected)
        elif element.element_type == 'diagonal':
            self._draw_diagonal_element(context, element, selected)
        elif element.element_type == 'graphic_symbol':
            self._draw_graphic_symbol_element(context, element, selected)
        elif element.element_type == 'barcode':
            self._draw_barcode_element(context, element, selected)
        elif element.element_type == 'image':
            self._draw_image_element(context, element, selected)
        elif element.element_type == 'stored_graphic':
            self._draw_stored_graphic_element(context, element, selected)

    def _draw_image_load(self, context):
        """The ^IL image this format loads at ^FO0,0, if it names one."""
        spec = self.document.image_load
        if not spec:
            return
        image = graphic_store.recall(spec)
        if image is not None:
            pixbuf = to_pixbuf(image)
            if pixbuf:
                context.save()
                Gdk.cairo_set_source_pixbuf(context, pixbuf, 0, 0)
                context.paint()
                context.restore()
            return
        # Not available this session - a small marker beats leaving a ^IL the
        # file names completely invisible.
        context.save()
        context.set_source_rgba(0.9, 0.85, 0.4, 0.5)
        context.rectangle(0, 0, min(220, self.label_width), min(24, self.label_height))
        context.fill()
        context.set_source_rgb(0.35, 0.3, 0.05)
        context.select_font_face("sans")
        context.set_font_size(11)
        context.move_to(4, 17)
        context.show_text(f"^IL {spec} (unavailable)")
        context.restore()
    
    def _draw_text_element(self, context, element, selected: bool):
        """Draw a text element."""
        reverse = element.reverse_print

        def draw_affordance():
            # Translucent background: it is a designer affordance, and must
            # not hide anything underneath that will still print - true
            # regardless of reverse_print, so a reversed field is still
            # visible and selectable even where it has nothing (yet) to
            # invert. Drawn after the ink when reversed, or it would be
            # inverted along with the real content beneath it instead of
            # just tinting it.
            context.set_source_rgba(0.95, 0.95, 1, 0.35)
            context.rectangle(element.x, element.y, element.width, element.height)
            context.fill()

            if selected:
                context.set_source_rgb(0, 0, 1)
                context.set_line_width(2)
            else:
                context.set_source_rgb(0.5, 0.5, 1)
                context.set_line_width(1)
            context.rectangle(element.x, element.y, element.width, element.height)
            context.stroke()

        if not reverse:
            draw_affordance()

        # Draw text using PIL when there is a face to draw with - a font file,
        # or the one font 0 is drawn in - otherwise Cairo toy font
        # ^FR: white ink under an OPERATOR_DIFFERENCE invert whatever is
        # already on the canvas under the glyphs, rather than being painted
        # a flat colour of its own.
        ink = (255, 255, 255, 255) if reverse else (0, 0, 0, 255)
        context.set_source_rgb(*(c / 255 for c in ink[:3]))
        font_path = element.face(self.font_path)
        block = getattr(element, 'block', None)

        # Everything below draws the text in its own upright frame; the frame
        # is what turns. The footprint stays axis-aligned, so the outline and
        # the handles above are drawn outside the rotation.
        facing = geometry.text_layout(element)
        context.save()
        context.translate(element.x + facing['offset'][0],
                          element.y + facing['offset'][1])
        if facing['angle']:
            context.rotate(math.radians(facing['angle']))
        if reverse:
            context.set_operator(cairo.OPERATOR_DIFFERENCE)

        pil_rendered = False
        if font_path:
            pil_rendered = self._render_text_pil(context, element, font_path, ink)

        if not pil_rendered and block is not None:
            self._draw_text_block(context, element, font_path, block)
        elif not pil_rendered and element.by_character(self.document.font_path,
                                                      self.document.dpi):
            self._draw_text_directed(context, element, font_path)
        elif not pil_rendered:
            context.select_font_face(element.font_family or self.font_family or "monospace")
            context.set_font_size(element.font_height)
            shown = self.document.display_text(element)[:20]
            extents = context.text_extents(shown)
            if font_path:
                horizontal_scale = element.font_width / max(1, element.font_height)
            else:
                # No face means the fixed-width estimate - font 0 where neither
                # face it is drawn in is installed, or P-V: every character
                # occupies font_width dots, so the text spans the whole box. Stretch
                # the proportional screen face to match rather than leaving a
                # gap. (A bitmap font never reaches here: it is laid out in
                # its cells by _draw_text_directed.)
                #
                # printed_width(), not element.width: a 90/270-degree ^A
                # orientation has element.width/height already transposed to
                # the on-screen footprint (sync_text_width), so element.width
                # is the run along the text only when the field is upright.
                # printed_width() measures along the text itself, so font_width
                # still stretches the preview once the field is rotated.
                measured = extents.width if extents.width > 0 else 1.0
                target_width = element.printed_width(
                    font_path, self.document.display_text(element))
                horizontal_scale = target_width / measured
            context.save()
            context.translate(
                2, textraster.baseline_offset(element.font_height))
            context.scale(horizontal_scale, 1.0)
            context.move_to(0, 0)      # draw from here, not from a stale point
            context.show_text(shown)
            context.restore()

        if reverse:
            context.set_operator(cairo.OPERATOR_OVER)
        context.restore()

        if reverse:
            draw_affordance()


    def _draw_text_block(self, context, element, font_path, block):
        """Wrap with the Cairo toy font when the block cannot be rasterised.

        Which is the ordinary case for a new element: nothing has a font file
        until one is chosen, and without this a block would draw as a single
        truncated line, so switching wrapping on would appear to do nothing.
        The lines and where they sit still come from the shared rasteriser, so
        only the glyphs differ from what will print.
        """
        # In the cell the field prints in, which for a bitmap font is not the
        # ^A sizes but their whole-number magnification (TextElement.cell)
        cell = element.cell(self.document.font_path, self.document.dpi)
        context.select_font_face(element.font_family or self.font_family or "monospace")
        context.set_font_size(cell.height)
        gap = cell.row_gap
        baseline = textraster.cell_baseline(cell)
        measure, _font = textraster.measurer(font_path, cell.height,
                                             cell.width, gap)
        step = textraster.pitch(cell.height, block)
        marked = textraster.wrap_marked(self.document.display_text(element), font_path,
                                        cell.height, cell.width, block, gap)
        # Inside the block's own box, as the raster is: a ^TB cuts off the
        # line that runs past its height
        context.save()
        context.rectangle(0, 0, block.width, block.depth(len(marked), step))
        context.clip()
        for row, (line, last) in enumerate(marked):
            for piece, x in textraster.placements(line, measure, block, last):
                if gap:
                    # A gap goes between the characters, so they are placed
                    # one at a time rather than stretched apart.
                    places, _size, _ends = textraster.layout(
                        piece, measure, 'H', gap, cell.height)
                    self._draw_cells(context, places, measure, x,
                                     row * step, baseline)
                    continue
                drawn = context.text_extents(piece).width or 1.0
                context.save()
                context.translate(x, row * step + baseline)
                context.scale(max(1.0, measure(piece)) / drawn, 1.0)
                # show_text() draws from the current point, and the current
                # point is part of the path, which save/restore does not carry.
                # Without this every line after the first carried on from the
                # end of the one before, so a block drew as one long line off
                # the side of the label while the print wrapped.
                context.move_to(0, 0)
                context.show_text(piece)
                context.restore()
        context.restore()

    def _draw_text_directed(self, context, element, font_path):
        """A field laid out a character at a time, in the Cairo toy font,
        when it cannot be rasterised - a ^FP field, or any in a bitmap font.

        The characters still go where the shared layout puts them - down a
        column, right to left, apart by the gap, or in a bitmap font's cells
        - so only the glyphs differ from what will print, as with a block.
        """
        places, _size, _ends, measure, cell = element.character_layout(
            self.document.font_path, self.document.dpi,
            self.document.display_text(element))
        context.select_font_face(element.font_family or self.font_family or "monospace")
        context.set_font_size(cell.height)
        self._draw_cells(context, places, measure, 0, 0,
                         textraster.cell_baseline(cell))

    def _draw_cells(self, context, places, measure, left, top, baseline):
        """Draw each (character, x, y) of a layout, squeezed to its advance,
        on a baseline `baseline` dots down its row."""
        for piece, x, y in places:
            drawn = context.text_extents(piece).x_advance or 1.0
            context.save()
            context.translate(left + x, top + y + baseline)
            context.scale(max(1.0, measure(piece)) / drawn, 1.0)
            # From the current point, which save/restore does not carry
            context.move_to(0, 0)
            context.show_text(piece)
            context.restore()

    def _draw_frame_element(self, context, element, selected: bool):
        """Draw a frame element."""
        # Always draw at the real thickness. Using the frame's own stroke as the
        # selection highlight would hide the thickness setting exactly when it
        # is being changed, since editing leaves the element selected.
        t = max(1, element.thickness)

        # Selection outline first, on the element bounds where the resize handles
        # are: offsetting it by the stroke width would leave a gap from the
        # handles, and drawing it last would eat into the frame's own edge.
        if selected:
            context.set_source_rgb(0, 0, 1)
            context.set_line_width(2)
            context.rectangle(element.x, element.y, element.width, element.height)
            context.stroke()

        reverse = element.reverse_print
        if reverse:
            # ^FR replaces the field's own print outright, so colour has
            # nothing left to choose between - white drawn under
            # OPERATOR_DIFFERENCE inverts whatever the canvas already has
            # here, rather than picking a flat colour of its own.
            context.set_operator(cairo.OPERATOR_DIFFERENCE)
            context.set_source_rgb(1, 1, 1)
        else:
            # ^GB's colour: white is what the printer leaves unburnt, so it
            # shows only over something already black - drawing it black
            # instead was the one case where the canvas showed the opposite
            # of what prints.
            white = getattr(element, 'colour', 'B') == 'W'
            context.set_source_rgb(1, 1, 1) if white else context.set_source_rgb(0, 0, 0)
        radius = element.corner_radius() if hasattr(element, 'corner_radius') else 0

        if 2 * t >= min(element.width, element.height):
            # ^GB fills solid once the border meets in the middle
            _rounded_path(context, element.x, element.y,
                          element.width, element.height, radius)
            context.fill()
        else:
            # ^GB draws its border inside the w x h box, while cairo centres a
            # stroke on its path, so inset by half the thickness to put the
            # outer edge on the element bounds.
            context.set_line_width(t)
            _rounded_path(context, element.x + t / 2, element.y + t / 2,
                          element.width - t, element.height - t,
                          max(0.0, radius - t / 2))
            context.stroke()

        if reverse:
            context.set_operator(cairo.OPERATOR_OVER)

    def _draw_ellipse_element(self, context, element, selected: bool):
        """A ^GE ellipse, its ring cut by the hole zplcore.geometry gives it,
        so this and the Qt canvas cannot draw a different border."""
        # Selection outline first, on the box the handles are on, as a frame's
        # is - the corners of that box are empty, and the ellipse alone would
        # not say where the handles belong.
        if selected:
            context.set_source_rgb(0, 0, 1)
            context.set_line_width(2)
            context.rectangle(element.x, element.y, element.width, element.height)
            context.stroke()

        context.save()
        if element.reverse_print:
            # ^FR inverts under the ring's own ink, ignoring its colour, as
            # it does under a frame's border.
            context.set_operator(cairo.OPERATOR_DIFFERENCE)
            context.set_source_rgb(1, 1, 1)
        elif element.colour == 'W':
            # ^GE's colour: white shows only over something already black.
            context.set_source_rgb(1, 1, 1)
        else:
            context.set_source_rgb(0, 0, 0)

        _ellipse_path(context, element.x, element.y, element.width, element.height)
        hole = geometry.ellipse_hole(element)
        if hole is not None:
            hx, hy, hw, hh = hole
            _ellipse_path(context, element.x + hx, element.y + hy, hw, hh)
            # The hole is a second sub-path inside the first, so even-odd
            # leaves it unfilled whichever way either one winds.
            context.set_fill_rule(cairo.FILL_RULE_EVEN_ODD)
        context.fill()
        context.restore()

    def _draw_diagonal_element(self, context, element, selected: bool):
        """A ^GD line, from the corners zplcore.geometry gives it, so this and
        the Qt canvas cannot lean it differently."""
        # Selection outline first, on the box the handles are on, as a frame's
        # is - most of that box is empty, and the line alone would not say
        # where the handles belong.
        if selected:
            context.set_source_rgb(0, 0, 1)
            context.set_line_width(2)
            context.rectangle(element.x, element.y, element.width, element.height)
            context.stroke()

        reverse = element.reverse_print
        if reverse:
            # ^FR inverts under the line's own ink, ignoring its colour, as
            # it does under a frame's border.
            context.set_operator(cairo.OPERATOR_DIFFERENCE)
            context.set_source_rgb(1, 1, 1)
        elif element.colour == 'W':
            # ^GD's colour: white shows only over something already black.
            context.set_source_rgb(1, 1, 1)
        else:
            context.set_source_rgb(0, 0, 0)

        corners = geometry.diagonal_points(element)
        context.move_to(element.x + corners[0][0], element.y + corners[0][1])
        for x, y in corners[1:]:
            context.line_to(element.x + x, element.y + y)
        context.close_path()
        context.fill()

        if reverse:
            context.set_operator(cairo.OPERATOR_OVER)

    def _draw_graphic_symbol_element(self, context, element, selected: bool):
        """A ^GS field: the raster zplcore.graphic_symbols draws, which the
        Qt canvas and the preview blit too, turned the way the field faces."""
        reverse = element.reverse_print

        def draw_affordance():
            # The same translucent box a text field has, and for the same
            # reason: an empty cell - a letter that is not A to E - would
            # otherwise leave nothing on the canvas to select. Drawn after the
            # ink when reversed, so it tints rather than being inverted.
            context.set_source_rgba(0.95, 0.95, 1, 0.35)
            context.rectangle(element.x, element.y, element.width, element.height)
            context.fill()
            if selected:
                context.set_source_rgb(0, 0, 1)
                context.set_line_width(2)
            else:
                context.set_source_rgb(0.5, 0.5, 1)
                context.set_line_width(1)
            context.rectangle(element.x, element.y, element.width, element.height)
            context.stroke()

        if not reverse:
            draw_affordance()

        # ^FR: white ink under OPERATOR_DIFFERENCE inverts what is already
        # under the symbols, as it does under text.
        ink = (255, 255, 255, 255) if reverse else (0, 0, 0, 255)
        pixbuf = to_pixbuf(graphic_symbols.raster(
            element.glyphs(), element.font_height, element.font_width, ink))
        if pixbuf is not None:
            facing = geometry.turn(element)
            context.save()
            context.translate(element.x + facing['offset'][0],
                              element.y + facing['offset'][1])
            if facing['angle']:
                context.rotate(math.radians(facing['angle']))
            if reverse:
                context.set_operator(cairo.OPERATOR_DIFFERENCE)
            Gdk.cairo_set_source_pixbuf(context, pixbuf, 0, 0)
            context.paint()
            context.restore()

        if reverse:
            draw_affordance()

    
    def _draw_band(self, context, scale: float):
        """The rubber band, while one is being dragged."""
        if self.band_origin is None or self.band_now is None:
            return
        (x0, y0), (x1, y1) = self.band_origin, self.band_now
        x, y = min(x0, x1), min(y0, y1)
        width, height = abs(x1 - x0), abs(y1 - y0)
        context.set_source_rgba(0, 0.5, 1, 0.12)
        context.rectangle(x, y, width, height)
        context.fill()
        context.set_source_rgb(0, 0.5, 1)
        context.set_line_width(1 / max(1e-6, scale))
        context.set_dash([4, 4], 0)
        context.rectangle(x, y, width, height)
        context.stroke()
        context.set_dash([], 0)

    def _draw_group_outlines(self, context, scale: float):
        """A dashed box around each selected group, so a group can be told
        from a selection that merely holds several elements - and a group
        inside a group from its parent. Which boxes, and how far outside
        the members they sit, is the document's to say; drawn with a longer
        dash than the band so the two never read as one."""
        boxes = self.document.group_outlines()
        if not boxes:
            return
        context.set_source_rgb(0, 0.5, 1)
        context.set_line_width(1 / max(1e-6, scale))
        context.set_dash([8, 4], 0)
        for x, y, w, h in boxes:
            context.rectangle(x, y, w, h)
            context.stroke()
        context.set_dash([], 0)

    def _draw_handles(self, context, target):
        """The eight resize handles of what the document says can be resized:
        the one selected element, or a whole selected group. Drawn once,
        after every element, so nothing above the target covers them."""
        scale = self._scale()
        size = geometry.handle_size(scale)
        half = size / 2
        for _name, (hx, hy) in geometry.handles(target).items():
            context.set_source_rgb(0, 0.5, 1)
            context.rectangle(hx - half, hy - half, size, size)
            context.fill()
            context.set_source_rgb(0, 0, 1)
            context.set_line_width(1 / max(1e-6, scale))
            context.rectangle(hx - half, hy - half, size, size)
            context.stroke()

    def _draw_barcode_element(self, context, element, selected: bool):
        """Draw a barcode the way it will print.

        The layout - which way it faces, where the interpretation line sits,
        what it says - comes from zplcore.geometry, so this and the Qt canvas
        cannot form different opinions about it.
        """
        layout = geometry.barcode_layout(element)
        run = layout['run']
        stack = layout['stack'] + element.text_height()

        context.save()
        dx, dy = layout['offset']
        context.translate(element.x + dx, element.y + dy)
        if layout['angle']:
            context.rotate(math.radians(layout['angle']))

        reverse = element.reverse_print
        if reverse:
            # ^FR: white bars drawn under OPERATOR_DIFFERENCE invert
            # whatever the canvas already has under them, rather than a
            # background of their own - inverting blank white gives black
            # bars, same as an unreversed barcode, unless something already
            # printed (a filled ^GB, say) is under it.
            context.set_operator(cairo.OPERATOR_DIFFERENCE)
            fg = (1, 1, 1)
        else:
            # White behind the symbol: a barcode the printer cannot read is
            # worse than one that covers something, so it is deliberately
            # opaque.
            context.set_source_rgb(1, 1, 1)
            context.rectangle(0, 0, run, stack)
            context.fill()
            fg = (0, 0, 0)

        context.set_source_rgb(*fg)
        for rx, ry, rw, rh in layout['rects']:
            context.rectangle(rx, ry, rw, rh)
            context.fill()

        scale = self._scale()
        if layout['error']:
            self._draw_barcode_placeholder(context, layout, scale)
        if layout['text']:
            self._draw_barcode_text(context, layout, reverse)
        if reverse:
            context.set_operator(cairo.OPERATOR_OVER)
        context.restore()

        # The selection border follows the footprint, which is axis-aligned at
        # every quarter turn, so it is drawn outside the rotation.
        if selected:
            context.set_source_rgb(0, 0.7, 0)
            context.set_line_width(2 / scale)
        else:
            context.set_source_rgb(0.4, 0.4, 0.4)
            context.set_line_width(1 / scale)
        context.rectangle(element.x, element.y, element.width, element.height)
        context.stroke()


    def _draw_barcode_placeholder(self, context, layout, scale):
        """A symbol that could not be built: its area pale red and crossed
        corner to corner, as the Qt canvas draws it, rather than blank
        white that reads as nothing being there. Drawn plainly even on a
        reversed field - it is not ink, so there is nothing to invert."""
        context.save()
        context.set_operator(cairo.OPERATOR_OVER)
        x, y, w, h = layout['bars']
        context.set_source_rgb(*(c / 255 for c in geometry.PLACEHOLDER_FILL))
        context.rectangle(x, y, w, h)
        context.fill()
        context.set_source_rgb(*(c / 255 for c in geometry.PLACEHOLDER_LINE))
        context.set_line_width(1 / max(1e-6, scale))
        context.move_to(x, y)
        context.line_to(x + w, y + h)
        context.move_to(x + w, y)
        context.line_to(x, y + h)
        context.stroke()
        context.restore()

    def _draw_barcode_text(self, context, layout, reverse=False):
        """The interpretation line, in dots - not at a constant screen size.

        It is what the printer puts under the bars, so it is measured and
        drawn like any other text on the label.
        """
        text, font_height = layout['text'], max(1, int(layout['font'][1]))
        font_path = layout['font_path'] or self.document.font_path
        ink = (255, 255, 255, 255) if reverse else (0, 0, 0, 255)
        pixbuf = (to_pixbuf(textraster.raster(text, font_path, font_height, ink))
                  if font_path else None)
        if pixbuf:
            context.save()
            context.translate(geometry.barcode_text_x(layout,
                                                      pixbuf.get_width()),
                              layout['text_y']
                              - textraster.headroom(font_height))
            Gdk.cairo_set_source_pixbuf(context, pixbuf, 0, 0)
            context.paint()
            context.restore()
            return

        context.set_source_rgb(*((1, 1, 1) if reverse else (0, 0, 0)))
        context.select_font_face("sans-serif", 0, 0)
        context.set_font_size(font_height)
        extents = context.text_extents(text)
        context.move_to(geometry.barcode_text_x(layout, extents.width),
                        layout['text_y']
                        + textraster.baseline_offset(font_height))
        context.show_text(text)

    def _draw_image_element(self, context, element, selected: bool):
        """Draw an image element exactly as it will print (1-bit, dithered)."""
        # Re-dithering a large photo costs ~100ms, so while a resize handle is
        # being dragged reuse the last bitmap stretched to the new bounds; the
        # exact one is regenerated on release.
        pixbuf = None
        if self.active_handle is not None and self.document.is_selected(element):
            pixbuf = element.peek_print_render()
        if pixbuf is None:
            pixbuf = element.get_print_render(to_pixbuf)
        if pixbuf:
            # The pixbuf is at label resolution, the same coordinate space this
            # context is scaled into, so normally this scale is 1:1. GOOD
            # filtering averages the dither dots down to the canvas the way the
            # eye does looking at a real printed label.
            context.save()
            context.translate(element.x, element.y)
            context.scale(element.width / pixbuf.get_width(),
                          element.height / pixbuf.get_height())
            Gdk.cairo_set_source_pixbuf(context, pixbuf, 0, 0)
            context.get_source().set_filter(cairo.Filter.GOOD)
            context.paint()
            context.restore()
        else:
            context.set_source_rgb(0.85, 0.85, 0.85)
            context.rectangle(element.x, element.y, element.width, element.height)
            context.fill()
            context.set_source_rgb(0.5, 0.5, 0.5)
            context.select_font_face("sans")
            context.set_font_size(14)
            context.move_to(element.x + 5, element.y + element.height / 2)
            context.show_text("[No Image]")

        if selected:
            context.set_source_rgb(0, 0, 1)
            context.set_line_width(2)
        else:
            context.set_source_rgb(0.3, 0.3, 0.3)
            context.set_line_width(1)
        context.rectangle(element.x, element.y, element.width, element.height)
        context.stroke()


    def _draw_stored_graphic_element(self, context, element, selected: bool):
        """Draw a ^XG/^IM reference: the real image if this session has it,
        otherwise a placeholder naming what it is waiting for."""
        image = element.resolve()
        if image is not None:
            pixbuf = to_pixbuf(image)
        else:
            pixbuf = None
        if pixbuf:
            context.save()
            context.translate(element.x, element.y)
            context.scale(element.width / pixbuf.get_width(),
                          element.height / pixbuf.get_height())
            Gdk.cairo_set_source_pixbuf(context, pixbuf, 0, 0)
            # Each dot magnified as the printer repeats it, not smoothed: the
            # box is the graphic times ^XG's whole magnifications
            context.get_source().set_filter(cairo.Filter.NEAREST)
            context.paint()
            context.restore()
        else:
            context.set_source_rgb(0.93, 0.93, 0.8)
            context.rectangle(element.x, element.y, element.width, element.height)
            context.fill()
            context.set_source_rgb(0.45, 0.4, 0.1)
            context.select_font_face("sans")
            context.set_font_size(12)
            context.move_to(element.x + 5, element.y + element.height / 2 - 6)
            context.show_text(f"^{element.command} {element.device_spec}")
            context.move_to(element.x + 5, element.y + element.height / 2 + 10)
            context.show_text("(not available this session)")

        if selected:
            context.set_source_rgb(0, 0, 1)
            context.set_line_width(2)
        else:
            context.set_source_rgb(0.6, 0.55, 0.2)
            context.set_dash([4, 3], 0)
            context.set_line_width(1)
        context.rectangle(element.x, element.y, element.width, element.height)
        context.stroke()
        context.set_dash([], 0)


    def _show_context_menu(self, event, element):
        """Show right-click context menu for element reordering."""
        menu = Gtk.Menu()

        item_print = Gtk.CheckMenuItem(label="Print This Element")
        item_print.set_active(element.print_enabled)

        def on_toggle_print(item):
            element.print_enabled = item.get_active()
            self.queue_draw()
            if self.on_change_callback:
                self.on_change_callback()

        item_print.connect("toggled", on_toggle_print)
        menu.append(item_print)
        menu.append(Gtk.SeparatorMenuItem())

        for label, command in (("Cut", 'cut'), ("Copy", 'copy'),
                               ("Duplicate", 'duplicate')):
            item = Gtk.MenuItem(label=label)
            item.connect("activate",
                         lambda _i, command=command: self.emit('edit-requested', command))
            menu.append(item)
        menu.append(Gtk.SeparatorMenuItem())

        item_delete = Gtk.MenuItem(label="Delete")
        item_delete.connect("activate",
                            lambda _i: self.emit('edit-requested', 'delete'))
        menu.append(item_delete)
        menu.append(Gtk.SeparatorMenuItem())

        item_group = Gtk.MenuItem(label="Group")
        item_group.connect("activate", lambda _: self.group_selected())
        item_group.set_sensitive(self.document.can_group())
        menu.append(item_group)

        item_ungroup = Gtk.MenuItem(label="Ungroup")
        item_ungroup.connect("activate", lambda _: self.ungroup_selected())
        item_ungroup.set_sensitive(self.document.can_ungroup())
        menu.append(item_ungroup)

        item_remove = Gtk.MenuItem(label="Remove from Group")
        item_remove.connect("activate", lambda _: self.remove_from_group())
        item_remove.set_sensitive(self.document.can_remove_from_group())
        menu.append(item_remove)
        menu.append(Gtk.SeparatorMenuItem())

        item_front = Gtk.MenuItem(label="Bring to Front")
        item_front.connect("activate", lambda _: self.bring_to_front())
        menu.append(item_front)

        item_forward = Gtk.MenuItem(label="Bring Forward")
        item_forward.connect("activate", lambda _: self.bring_forward())
        menu.append(item_forward)

        item_backward = Gtk.MenuItem(label="Send Backward")
        item_backward.connect("activate", lambda _: self.send_backward())
        menu.append(item_backward)

        item_back = Gtk.MenuItem(label="Send to Back")
        item_back.connect("activate", lambda _: self.send_to_back())
        menu.append(item_back)

        # From the model, as the Qt canvas does: a group is one depth, and
        # only the model knows where the run holding this element ends.
        can_raise, can_lower = self.document.can_raise(), self.document.can_lower()
        item_front.set_sensitive(can_raise)
        item_forward.set_sensitive(can_raise)
        item_backward.set_sensitive(can_lower)
        item_back.set_sensitive(can_lower)
        menu.append(Gtk.SeparatorMenuItem())

        # The right click has already made this element the primary, which is
        # what Properties opens on - the member pointed at, in a group.
        item_properties = Gtk.MenuItem(label="Properties")
        item_properties.connect("activate",
                                lambda _i: self.emit('edit-requested', 'properties'))
        menu.append(item_properties)

        menu.show_all()
        menu.popup_at_pointer(event)

    def on_button_press(self, widget, event):
        """Handle mouse button press for element selection and double-click detection."""
        self.emit('pressed')
        self.grab_focus()
        self.finish_nudge()
        lx, ly = self._screen_to_label(event.x, event.y)

        if event.button == 3:
            clicked_element = None
            for element in reversed(self.elements):
                if element.contains_point(lx, ly):
                    clicked_element = element
                    break
            if clicked_element:
                # select() rather than an assignment, so right-clicking one
                # element of a group does not throw the rest of the group away.
                self.document.select(clicked_element)
                self.queue_draw()
                self._show_context_menu(event, clicked_element)
            return

        if event.button != 1:
            return

        # Reset active handle for new click
        self.active_handle = None

        # Shift adds to the selection instead of replacing it; Ctrl picks
        # exactly the element under the pointer, one inside a group included,
        # rather than its whole group. The rules are the document's - the
        # canvas only says which keys were down.
        additive = bool(event.state & Gdk.ModifierType.SHIFT_MASK)
        direct = bool(event.state & Gdk.ModifierType.CONTROL_MASK)

        # A handle of the resize target - the selected element, or a whole
        # selected group - wins over anything under the pointer
        target = self.document.resize_target()
        if target is not None:
            handle = geometry.handle_at_point(lx, ly, target, self._scale())
            if handle:
                self.active_handle = handle
                self.resize_origin = geometry.resize_origin(target)
                self.drag_start = (lx, ly)
                return

        # Find element at click position
        clicked_element = None
        for element in reversed(self.elements):
            if element.contains_point(lx, ly):
                clicked_element = element
                break

        # Nothing under the pointer: start a rubber band, which selects what it
        # is dragged over and clears the selection if it is dragged over nothing.
        if clicked_element is None:
            self.band_origin = self.band_now = (lx, ly)
            self.band_additive = additive
            self.band_direct = direct
            self.last_click_element = None
            if not additive:
                self.document.clear_selection()
            self.queue_draw()
            return

        # Check for double-click (within 500ms and same element)
        current_time = time.time()
        if (not additive and not direct and
            self.last_click_element == clicked_element and 
            clicked_element is not None and 
            (current_time - self.last_click_time) < 0.5):
            # Double-click detected
            self.emit('element-double-clicked', clicked_element)
            self.last_click_time = 0
            self.last_click_element = None
            return
        
        # Update click tracking
        self.last_click_time = current_time
        self.last_click_element = clicked_element
        
        # Single click selection
        self.document.select(clicked_element, additive, direct)
        # An additive click is a selection gesture, not the start of a drag:
        # picking up the group on the same click would move it by whatever the
        # pointer wandered before the button came back up.
        if clicked_element and not additive:
            self.drag_start = (lx, ly)
            self.move_origin = geometry.selection_bounds(self.document.selection)
        self.queue_draw()
    
    def on_button_release(self, widget, event):
        """Handle mouse button release."""
        if event.button == 1:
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
                self.queue_draw()
            # a drag is one change, reported once it finishes, so that it is
            # one undo step rather than one per motion event
            if self._drag_changed:
                self._drag_changed = False
                if self.on_change_callback:
                    self.on_change_callback()
    
    def _finish_band(self):
        """Select what the rubber band was dragged over, and put it away."""
        (x0, y0), (x1, y1) = self.band_origin, self.band_now
        self.band_origin = self.band_now = None
        caught = geometry.elements_in_box(self.elements, x0, y0, x1, y1)
        if self.band_additive:
            self.document.extend_selection(caught, self.band_direct)
        else:
            self.document.select_many(caught, self.band_direct)
        # A band changes the selection, never the document, so it is not a
        # change to undo - only a redraw.
        self.queue_draw()

    def _set_cursor(self, name: Optional[str]):
        """Set the window cursor by CSS name, or None for the default."""
        if name == self._cursor_name:
            return
        self._cursor_name = name
        window = self.get_window()
        if window is None:
            return
        if name is not None and name not in self._cursor_cache:
            self._cursor_cache[name] = Gdk.Cursor.new_from_name(self.get_display(), name)
        window.set_cursor(self._cursor_cache.get(name) if name else None)

    def _update_cursor(self, event):
        """Show a directional resize cursor over the selected element's handles."""
        if self.active_handle:
            self._set_cursor(self.HANDLE_CURSORS.get(self.active_handle))
            return
        name = None
        target = self.document.resize_target()
        if target is not None:
            lx, ly = self._screen_to_label(event.x, event.y)
            handle = geometry.handle_at_point(lx, ly, target, self._scale())
            if handle:
                name = self.HANDLE_CURSORS.get(handle)
        self._set_cursor(name)

    def on_scroll(self, widget, event):
        """Ctrl+scroll zooms about the pointer; a plain scroll scrolls."""
        if not event.state & Gdk.ModifierType.CONTROL_MASK:
            return False            # let the scrolled window have it
        direction = event.direction
        if direction == Gdk.ScrollDirection.SMOOTH:
            _ok, _dx, dy = event.get_scroll_deltas()
            up = dy < 0
        elif direction in (Gdk.ScrollDirection.UP, Gdk.ScrollDirection.DOWN):
            up = direction == Gdk.ScrollDirection.UP
        else:
            return False
        self.emit('zoom-at', event.x, event.y, up)
        return True

    def on_leave(self, widget, event):
        """Restore the default cursor when the pointer leaves the canvas."""
        if not self.active_handle:
            self._set_cursor(None)
        self.emit('pointer-moved', None)

    def drag_picture(self, kind: str) -> cairo.ImageSurface:
        """The element a palette drag of `kind` would drop, drawn as this
        canvas draws it at the current zoom and held at its centre - which
        is the point a drop centres it on."""
        element = self.document.drop_preview(kind, (0, 0))
        scale = self._scale()
        pad = 2             # room for an outline drawn astride the box's edge
        width = math.ceil(element.width * scale) + 2 * pad
        height = math.ceil(element.height * scale) + 2 * pad
        surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, width, height)
        context = cairo.Context(surface)
        context.translate(pad, pad)
        context.scale(scale, scale)
        context.translate(-element.x, -element.y)
        self._draw_element(context, element, False)
        surface.set_device_offset(-width / 2, -height / 2)
        return surface

    def on_drag_data_received(self, widget, context, x, y, data, info, _time):
        """A palette button let go over the canvas: say which, and where in dots."""
        lx, ly = self._screen_to_label(x, y)
        self.emit('element-dropped', data.get_data().decode(), lx, ly)

    _ARROWS = {Gdk.KEY_Left: (-1, 0), Gdk.KEY_KP_Left: (-1, 0),
               Gdk.KEY_Right: (1, 0), Gdk.KEY_KP_Right: (1, 0),
               Gdk.KEY_Up: (0, -1), Gdk.KEY_KP_Up: (0, -1),
               Gdk.KEY_Down: (0, 1), Gdk.KEY_KP_Down: (0, 1)}

    def on_key_press(self, widget, event):
        """An arrow key nudges the selection: one dot, or ten with Shift.

        Ctrl and Alt are left alone - Ctrl+arrow is the scrolled window's. A
        plain arrow is kept even with nothing selected: let go, GTK would move
        the focus to the next button, and the arrow after a Select All would
        walk the toolbar instead of nudging.
        """
        if self._redrag(event):
            return False
        signs = self._ARROWS.get(event.keyval)
        if signs is None:
            return False
        if event.state & (Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.MOD1_MASK):
            return False
        big = bool(event.state & Gdk.ModifierType.SHIFT_MASK)
        if geometry.nudge_selection(self.document, self.document.selection,
                                    *signs, big=big):
            self._nudge_changed = True
            self.queue_draw()
        return True

    def on_key_release(self, widget, event):
        if self._redrag(event):
            return False
        if event.keyval in self._ARROWS:
            self.finish_nudge()
        return False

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
            if self.on_change_callback:
                self.on_change_callback()

    def blank_reason_at(self, x: float, y: float) -> Optional[str]:
        """Why the element under this point of the canvas draws a
        placeholder, or None - nothing there, or nothing wrong with it."""
        element = self.document.element_at(*self._screen_to_label(x, y))
        return element.blank_reason() if element is not None else None

    def _on_query_tooltip(self, _widget, x, y, _keyboard, tooltip):
        reason = self.blank_reason_at(x, y)
        if not reason:
            return False
        tooltip.set_text(reason)
        return True

    def on_motion(self, widget, event):
        """Handle mouse motion for dragging elements or resizing."""
        self._update_cursor(event)
        self.emit('pointer-moved', self._screen_to_label(event.x, event.y))

        if self.band_origin is not None:
            self.band_now = self._screen_to_label(event.x, event.y)
            self.queue_draw()
            return

        if not self.drag_start or not self.document.selection:
            return
        
        # Calculate movement in label coordinates
        lx, ly = self._screen_to_label(event.x, event.y)
        self._drag_to(lx - self.drag_start[0], ly - self.drag_start[1],
                      bool(event.state & Gdk.ModifierType.SHIFT_MASK),
                      bool(event.state & Gdk.ModifierType.MOD1_MASK))

    def _drag_to(self, dx, dy, shift, alt):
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
        grid = None if alt else self._grid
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
                                lock_axis=shift, scale=scale)
        # Read from where the box came to rest, so a guide never claims a
        # match the printed size did not keep.
        self.guides = (snap.guides(doc, moving, self.active_handle)
                       if snap.snapping_elements(grid) else [])
        self._drag_changed = True
        self.queue_draw()

    _SHIFT_KEYS = (Gdk.KEY_Shift_L, Gdk.KEY_Shift_R)
    _ALT_KEYS = (Gdk.KEY_Alt_L, Gdk.KEY_Alt_R, Gdk.KEY_Meta_L, Gdk.KEY_Meta_R)

    def _redrag(self, event):
        """Shift or Alt went down or up mid-drag: redo the drag with the keys
        held now. True if there was a drag to redo."""
        keyval = event.keyval
        if (keyval not in self._SHIFT_KEYS + self._ALT_KEYS
                or self._drag_delta is None or not self.drag_start
                or not self.document.selection):
            return False
        # A key event's state is the modifiers before it, so the key's own
        # state comes from whether it went down or up.
        pressed = event.type == Gdk.EventType.KEY_PRESS
        shift = bool(event.state & Gdk.ModifierType.SHIFT_MASK)
        alt = bool(event.state & Gdk.ModifierType.MOD1_MASK)
        if keyval in self._SHIFT_KEYS:
            shift = pressed
        else:
            alt = pressed
        self._drag_to(*self._drag_delta, shift, alt)
        return True
