# LinuxZPL — Functional Specification

What the application does, described so it can be rebuilt on a different GUI
toolkit or in a different language. It covers behaviour, data and wire formats;
it does not describe the current Python/GTK implementation except where an
observable behaviour depends on it.

---

## 1. Purpose

A visual designer for Zebra thermal labels. The user places text, frames,
circles, ellipses, diagonal lines, graphic symbols, barcodes and images on a
label-sized canvas, saves the result as a `.zpl` file,
and prints it over the network to a Zebra printer. The canvas is meant to be a
proof of what the printer will produce, not an approximation of it.

---

## 2. Concepts that must survive the port

These four ideas drive most of the behaviour below. A port that drops them will
look right and print wrong.

**Everything is measured in printer dots.** Element positions and sizes, font
heights, frame thickness, bar widths — all integers, all dots. No pixels, no
points, no millimetres are stored anywhere. The grid (§5) may be measured in
inches or millimetres, but it is a way of looking at the label, kept in the
settings file (§13); nothing about it is stored in a label.

**ZPL files record no resolution.** A label of 812 × 1218 dots is 4 × 6 inches
on a 203 dpi printer and 2.7 × 4.1 inches on a 300 dpi one. The same file is
physically a different size on different hardware. The application therefore
tracks the resolution a label was drawn for separately (§11).

**A thermal printer only adds black; it cannot erase.** Overlapping fields
combine — an image placed over text does *not* hide the text, which prints
through the image's white areas. Anything a port draws as opaque on screen
misrepresents the output. That goes for a bar code too: a rule or a frame's
edge under one prints through it, dot for dot on a ZT410 whichever came first,
and over solid black there is no bar code left. The canvases and the preview
used to paint white behind one, which hid the reason it would not scan. It goes
for a graphic recalled by `^XG`, `^IM` or `^IL` as much as for one in a `^GF`:
the preview used to draw all four opaque, and the canvases the recalled ones.

**The canvas shows the printed result, not the source material.** Images are
displayed as the 1-bit dithered bitmap the printer receives; text is displayed
at the width it will actually print. Where a designer affordance must be drawn
(element outlines, backgrounds), it is translucent so it cannot conceal
something that will still print.

---

## 3. The document

### 3.1 Label

| Property | Meaning |
|---|---|
| `label_width`, `label_height` | Label size in dots. Written as `^PW` / `^LL`. |
| `dpi` | Resolution the label is drawn for. Written as designer metadata. |
| elements | Ordered list. Index 0 is the bottom of the z-order, the last element is the top. |

At startup the label is the size last chosen in Label Settings — 4 × 6 inches
until one is (§13) — at the configured printer resolution (4 × 6 inches is
812 × 1218 dots at 203 dpi, 1200 × 1800 at 300).

### 3.2 Properties common to every element

`x`, `y` (top-left corner, dots), `width`, `height` (dots), `element_type`,
`print_enabled` (default true — see §6.6), `reverse_print` (`^FR`, default
false — a checkbox in every element editor that edits ink; Edit Image and
Edit Stored Graphic have none, §7), and `group` (default none — the *path* of
group ids the element is in, outermost first, as a tuple: `(3, 7)` is "in group
7, which is inside group 3"; immutable, so that a snapshot's shallow copy
carries it and undo cannot leave a group pointing at replaced elements).

A **group** is nothing more than its id in each of its members' paths, and it
sits inside another group when its members' paths hold that one's id first.
Ids are unique across the document at every depth. The members stay ordinary
elements in the one flat z-ordered list; the ZPL they write, the way they
paint and the editors that open on them know nothing of it. What a group
changes is selection (§5), alignment and depth (§6.2). Groups nest by
wrapping: grouping a selection that holds a group puts a new id in front of
every member's path, and ungrouping takes the outermost id off again (§6.2).

### 3.3 Element types

#### Text

| Property | Default |
|---|---|
| `text` | `"New Text"` |
| `font_height` | 26 dots |
| `font_width` | 26 dots - with `F`, a size the font prints exactly: its 26 × 13 cell once down and twice across |
| `font_path`, `font_family`, `printer_font_name` | none (uses the document font, or the printer's built-in font) |
| `font_code` | `F` - the built-in font designator, written as `^A<code>`. `0` is the scalable font most other tools use |
| `orientation` | `N` - `^A`'s orientation letter: `N`, `R` (90°), `I` (180°), `B` (270°). A letter the file leaves out is `^FW`'s (§8.3) |
| `block` | none - a field block (`^FB`) or a text block (`^TB`), when the text wraps rather than running on one line |
| `direction` | `H` - `^FP`'s direction: `H` left to right, `V` top to bottom, `R` right to left |
| `char_gap` | 0 - `^FP`'s extra dots between characters, 0-9999 |
| `ratio_locked` | off - Lock Ratio: `font_width` is held at the font's own width for `font_height`, and the field is written with the height alone (below) |

`height` always equals `font_height` **unless the element has a block or is in a
bitmap font**. **`width` is derived, never set
directly**, and must be recomputed whenever the text, the font or either font
dimension changes:

- **With a TrueType font selected**: measure the advance width of the whole
  string with that font at em size = `font_height`, then multiply by
  `font_width / font_height` (the printer scales the em square to
  `font_width × font_height`). Round to an integer, minimum 1. A line break
  in the field data is not a character - a file that puts `^FD` and `^FS` on
  separate lines leaves one at the end of it - and measures nothing: the
  printer discards it.
- **With a downloaded font (`^A@`) that is not installed here**, and no label
  font: measured the same way in DejaVu Sans, which also draws it. The font's
  own widths are not known, so this is approximate - but downloaded fonts are
  nearly all proportional, and six measured averaged 0.50 to 0.60 of
  `font_width` a character, DejaVu Sans 0.58. The stand-in is never the
  field's own font: the field is still written with the font it named, and
  that font is still reported missing before printing (§10.3). With no DejaVu
  Sans installed either, `len(text) × font_width`.
- **Without one, in a resident bitmap font** (`A` to `H`, `F` being the
  default): a row of the font's magnified cells. A bitmap font is magnified
  by whole numbers only - each of `font_height` and `font_width` is rounded
  to the nearest whole multiple (1 to 10) of the font's base cell, from the
  manual's tables for the head's resolution - and it puts its own fixed gap,
  magnified with the width, between each character and the next. So
  `^AFN,36,20` is F's 26 × 13 cell once down and twice across, 26 × 26, with
  6 dots between cells: `HHHHHHHHHH` is `10 × 26 + 9 × 6` = 314 dots wide and
  26 tall, not the 200 × 36 the two numbers suggest. Confirmed against a 203
  dpi printer, which printed it 312 dots wide, 32 dots a character. The file
  keeps the sizes it gave; only the box and the drawing snap.
- **Without one, in the scalable font `0`**: the sum of its characters' own
  widths, which were read off a printer (`font0.py`, §18). Each character is
  `n / 54` of `font_width` - 15 for an `I`, 26 for a digit, 44 for a `W` -
  rounded to a whole dot; a half goes down for a character 13, 15, 21, 23, 25,
  29, 33, 41, 47 or 49 parts wide, so an `H` is 27 dots at 45, and up for the
  rest. `font_height` has no part in it and there is no kerning. So `Illinois 111` at `^A0N,40,40` is 176 dots wide.
  A character that was not measured is as wide as the face that draws it has
  it, rounded the same way. The field is laid out and drawn a character at a
  time (§3.3, `^FP`), and because of the rounding `font_width_for` looks for
  the font width that comes nearest.

  The letters are drawn in a stand-in for the printer's resident face, CG
  Triumvirate Bold Condensed: Nimbus Sans Narrow Bold, the OpenType file
  `fonts-urw-base35` installs, or DejaVu Sans where that is not installed.
  Either is opened at the size that gives it the cap height font 0 printed,
  0.745 of `font_height` (their own are 0.718 and 0.729 em), and each glyph is
  squeezed or stretched to its character's width - to no more than 1.5 times
  its own shape, past which it is centred. With neither face installed:
  `len(text) × font_width`. The stand-in is never the field's own font: the field is still
  written `^A0`, and the stand-in is neither uploaded nor reported missing.
  With a label font set, the field is written `^A@` in that font and measured
  in it instead.
- **Without one, in fonts `P` to `V`**: font 0's own letters, drawn and
  measured as above, but at fixed sizes. Each font has a matrix, `P` 20 × 18
  to `V` 80 × 71 at every resolution, and each of `font_height` and
  `font_width` is rounded to a whole multiple of it, 1 to 10, as a bitmap
  font's is. What prints is font 0 at a size the printer has for that
  multiple, which is not quite a multiple itself: `T` at 48 × 42 is font 0 at
  40 high and 39 wide, and twice that at 81 and 79. The sizes were read off a
  printer (`font0.fixed`, §18), and so were the depth of each one's baseline
  and of its box: 36 and 46 for `T`, 74 and 95 at twice.

  In a `^FB`, and as a Code 128's interpretation line, these fonts are font 0
  outright: baseline, box and line spacing are font 0's at that size, and so
  are the rows of a column (`^FPV`). But there the size goes through the
  rounding again, so the letters can come out smaller than the lines are laid
  out for: `^AP,60` is 49 dots high, and in a block 49 is rounded to twice
  `P`'s 20, which is 34, in lines 49 apart. Each line of a block goes through
  it once more than the one before, until it settles: ten times `P` prints
  its lines 129, 97, 81, 64, 49 and 34 dots high. A `^TB`'s lines are 1.26 of
  the magnified matrix apart, as a bitmap font's are not, and start down at
  the font's own baseline where an `^FO` places the block at `N` or `B`, and
  at font 0's otherwise.

**Text stands on its baseline, whatever letters it has.** The manual: *"The
baselines for all scalable fonts are calculated against the dot size of the
cell. The baseline is 3/4 down from the top of the cell."* So font `0` and a
TrueType font stand `3 × font_height / 4` down the box, rounded down,
whatever the font file gives as its ascent; a resident bitmap font stands on
its own magnified baseline from Table 33, and `P` to `V` on the ones read off
a printer (above). That is the line
`^FT` names, and every path draws on it: both canvases, the preview, each line
of a block, each letter of a column and a bar code's interpretation line. Where
the top of the ink falls follows from the letters - `ace` starts well down its
box, and the accent on a capital rises out of it, as it prints. Lining text up
by the top of its ink instead drew `ace` where `ACE` goes, 15 dots too high at
89. The rasters (`textraster`) start `headroom()` rows above the field's frame
to hold what rises out of it, and are ink alone, covering nothing under them.
Along the line, text starts at its `^FO` and its first letter's ink at that
letter's own side bearing.

Getting the width wrong is the single most visible defect a port can have:
assuming fixed width for a proportional font makes `IIII` print far narrower
and `WWWW` far wider than the canvas showed, and taking a bitmap font's sizes
at their word made every default-font field on the canvas 36 tall and 20 a
character where it printed 26 tall and 32.

**Lock Ratio** (`ratio_locked`) keeps a field in its font's own shape. The
manual: *"If you specify only the height or width value, the standard matrix
for that font automatically determines the other value."* That other value is
the one a locked field holds: for a resident bitmap font, its cell at the same
whole magnification as the height (`^AFN,36` is 26 x 13, `^AFN,52` is 52 x 26,
and font E's bigger cell at 300 and 600 dpi), and for `P` to `V` their matrix
at that magnification (`^AT,96` is 96 x 84); for font 0 or any font drawn in
a face - a TrueType font, the label font - the height itself. It is held
through every change of size: the editors, a handle, a group resize, a new
face or a cleared one, a new resolution, and the font shrinking to fit a
block. In an editor, whichever of Font Height and Font Width the user changes
decides the other; a width between two of a bitmap font's magnifications
takes the nearest. Pressing Lock Ratio keeps the height and makes the width
its own; releasing it changes no size. Plain ZPL holds it: a locked field is
written with the height alone - `^A0N,40`, `^AFN,52`, and through `^A@` an
empty width before the path, `^A@N,40,,E:FONT.TTF` - and a field whose `^A`
or `^CF` leaves a size to the matrix, or gives it as 0, opens locked (§8.3).
A new field starts unlocked.

**A bitmap font's field is laid out a character at a time, in every
direction**, as a `^FP` field is (below): each character one cell, the font's
gap along a row, and none down a column - the printer stacked `^FPV` rows
exactly a cell apart. `^FT` names the font's own baseline, magnified with its
height (21 of F's 26 dots). A resize handle asks for a height and a width and
the box snaps to the nearest whole magnification, so dragging steps through
26, 52, 78 rather than moving smoothly. A bitmap cell belongs to the head's
resolution - only `E` and `H` differ, at 300 and 600 dpi - so settling a
design on another printer re-sizes such a field even where no dot is
rescaled.

**A field block replaces both derivations.** `^FB` gives a width in dots, a
maximum number of lines, extra spacing between them, a justification
(left / centre / right / justified) and a hanging indent. Text in a block:

- breaks first at `\&`, a forced line break inside the field data. `\\` there
  is one backslash. A lone one is dropped, and what is after it is not, but for
  a `(` (`FieldBlock.paragraphs`); it is a soft hyphen, below. Two codes the manual does not have print
  nothing: `\#` with the character after it, and `\(` with two and a `)`
- then wraps greedily to the block width, measured with the same metrics as
  above, so the wrap and the box that holds it cannot disagree
- prints lines past the maximum **over the last one**, as the manual has it,
  none of them justified
- takes its `width` from the block and its `height` from
  `lines × (font_height + line spacing)`, up to the maximum

Where the lines break, and where each one lies, is as a ZT410 had them
(`textraster._wrap_field_block`, `textraster.placements`; §18):

- the gap after a character - a bitmap font's, or `^FP`'s - counts after the
  last one too, so a line has to have room for it
- one space goes with a break. In a run of them the others stay on the line
  that ends, where they push right justified text along, if the whole run fits
  there; if not, the whole run goes
- the indent hangs on the lines a wrap started, not on the first of the text
  or the first after a `\&`, and those lines have that much less to print in;
  a right justified line is not moved by it
- a word too long for the block starts where the line has got to, and as much
  of it as leaves a dot to spare is printed with a hyphen after it. In font `0`
  that is not its own `-` but one 16/54 of the font width wide
- a `\&` straight after what is left of such a word prints as a space, and
  breaks nothing
- the space after a line is a break itself where it reaches the edge, so a
  space before a `\&` there costs an empty line, and the last line of a
  justified block is stretched when it is that full
- a last word that did not fit, with its `\&` straight after it, goes on a
  line with no indent, and the line above it is not justified
- a centred line counts the space it broke at, and so sits half a space to the
  left, unless there is no room for it or the line ended at a `\&` with no
  space before it - the manual's reason to end a centred block with one
- justified, the slack is shared evenly among the spaces, and the dots over go
  one each to the first of them
- a word that fits the block but not beside its indent is not broken, and the
  rest of its paragraph runs on after it past the edge, where it is cut off
  here
- a soft hyphen - a `\` before anything but a `&`, a `\`, a space or the codes
  above - divides a word that does not fit into parts. As many as fit with a
  hyphen after them stay on the line, and the next part starts another. A part
  that ends in a `-` takes no second one, and one with no room for its hyphen
  prints without. If the first part has no room for its hyphen, the line it
  would have started is ended before it, even where nothing is on it yet
- a part too long for a line is broken by letters, as a word is, starting where
  the parts before it end. The soft hyphen straight after what is left of it is
  then a character like any other: `-` in font `0` and a blank in a bitmap font,
  or nothing where the line ends there

**A text block (`^TB`) is a box of fixed width and height.** Its text wraps
as a field block's does, with these differences - from the manual's one page
on it, and from a printed label (§18):

- its `height` is the block's own, in dots, however many lines the text takes;
  lines are 1.26 × `font_height` apart, each rounded to a dot from the top - 38,
  76 and 113 down at 30 - or in a bitmap font its cell's own height, and
  every line that starts inside the height is drawn, the last cut off at it
- it has no justification of its own: its lines align by the field's own
  (`^FO` or `^FT`'s `z`, §11) - right when that is right, left otherwise,
  auto included - and no spacing, maximum or indent
- `<<>` in the data prints `<`, and any other `<...>` prints nothing - the
  spaces either side of it kept, since a run of spaces inside a line is kept
  as written
- a soft hyphen (U+00AD) neither prints nor breaks a line, and a line breaks
  at a space only, so a no-break space holds its words together; a word too
  long for the block goes on a line of its own and breaks, with no hyphen,
  where it runs out of room, and the rest goes on with the next word
- `\&` breaks no line: it prints as the two characters it is
- its rotation turns the whole field: a `^TB` that gives one sets the
  element's `orientation`, before or after the `^A`; one that gives none
  takes the `^A`'s, which is `^FW`'s where there is no `^A`

Of `^FB` and `^TB` in one field, the last is the field's block. Since `\&`
breaks no line in a text block, Edit Text shows a text block's data as it is
written, and a line break typed into one is written as a space.

**A quarter turn transposes the footprint.** `width` and `height` are the box
the label occupies, so at `R` and `B` they are the run and the stack swapped -
exactly as a rotated barcode's are. The box stays axis-aligned at every quarter
turn, which is why hit-testing, dragging, the resize handles and the clamping
need to know nothing about rotation: only the drawing turns, about the
element's origin. A wrapped block turns with its text, its width still measured
along the text.

**Justified (`J`) is the one that cannot be expressed as a starting x.** Every
line but the one that ends its paragraph is laid out word by word, with the
slack between the block width and the words shared equally among the gaps, so
the line meets both edges. A line that ends a paragraph - including whichever
line survives when the maximum truncates the rest - is left aligned, because it
is short from the text running out rather than from the next word not fitting.

**Editing a block is editing the text, not spelling `\&`.** The value field is
a multi-line box: a line break typed into it is written to the file as `\&`,
and `\&` read from a file appears in the box as a line break. A backslash typed
into a `^FB` is likewise written as `\\`, and that shown as one. A box that still
says what it did leaves the data as the file spelled it, so a lone backslash,
which prints nothing and does not show, stays until the text itself is edited
(`textraster.typed_data`) - unless it ends the data. No `^FB` is written so,
or with a `\#` ending it, by a save or a print, since either can stop a printer
until it is restarted (`fields.without_unfinished_code`, §18). Leaving them out
changes nothing that prints. Three rules keep the two in step, because outside a
block, and in a `^TB`, `\&` and `\\` print as the two characters they are
written with:

- typing a break into an element with no block gives it one, wide enough for
  its longest line, so nothing moves on the canvas
- switching wrapping off joins the lines back into one with spaces, rather than
  leaving a break behind for the printer to print
- switching it on, off, or from one kind of block to the other rewrites each
  backslash, so the text prints as it did

**The resize handles scale a block's text; they never re-wrap it.** A block is
scaled as a single line of text is: each handle reads only the axes it moves,
and the font height goes with the stack of lines and the font width with the
run, together with the block - a `^FB`'s wrap width, line spacing and indent,
a `^TB`'s width and height. A `^FB` keeps its maximum number of lines. The
lines therefore break in the same places and none is dropped, where taking a
narrower or shorter box as a narrower wrap or fewer lines silently lost the
lines the printer then discarded. The font width and the wrap width round
separately, so the block is widened to the widest of the lines it held before
when that is a dot or two more than the drag asked for, and the font is then
shrunk to fit (below) should a line still not. Each motion event scales from
the element as it was when the button went down, its `^FP` gap and its ends
included. At `R` and `B` the handles along the lines scale the run and those
across them the stack, as the footprint is transposed. Where the lines break
is the editor's business: Wrap Width, Max Lines and Block Height.

**Typing that overflows a block shrinks its font; nothing else does.** When an
editor's text changes and the block no longer holds every line, the font
height and width shrink by one factor - the largest size at which every line
fits - rather than the printer dropping the lines past the bottom or past a
`^FB`'s last line. A line fits when it is no wider than the block and no word
in it had to be broken with a hyphen, and the lines fit its depth: a `^FB`'s
depth is its maximum lines at the font it had, which it keeps in dots, so the
smaller font gets more lines; a `^TB`'s is its height, and its last line needs
only the font's height rather than a whole pitch. A bitmap font lands on one
of its magnifications, and one already at its smallest cell is left as it is.
It never goes below the editor's own minimum font size. It only shrinks:
deleting text leaves the font where it went, and a font size typed into the
editor is the user's even when the text then overflows.

**A font switch keeps the font size; a block's wrap width follows the face.**
Choosing a font for a wrapped element, or clearing it back to the document's,
leaves the font height and width as they were, as a single line's are, and
scales the block's width by how much wider or narrower the lines it broke into
before print in the new face (`Document._refit_block`): the widest of those
lines now over the widest then, counting only lines that fitted the block - a
`^FB`'s overlong word is not a line it was filled to. Text that filled the
block still fills it, one with room to spare keeps the same share of it, and
the lines break where they did; the block is widened by the dot rounding can
cost, as the handles widen it. Only the width moves - a `^FB`'s lines, spacing
and indent and a `^TB`'s height stay - and the block is assigned, not
mutated, for the undo snapshot that holds the old one. A narrowed `^FB`'s
Wrap Width (below) scales by the same ratio. The editor's Wrap Width row is
set to it, which would otherwise rebuild the old block on the next change.
Left as it was, a narrower face left the box empty on the right and a wider
one re-wrapped the text past a `^FB`'s last line.

**A `^FB` is as wide as its widest line, up to its Wrap Width.** The Wrap
Width the editor shows is the most the block may be (`FieldBlock.wrap_width`),
and the lines break at it; the `^FB` width written is the widest of those
lines (`Document.hug_block`), with the indent of those that hang by it and,
centred, the space each is centred with, never narrower
than the font's cell - a printer prints nothing of a `^FB` narrower than its
font - and kept as `FieldBlock.limit` while it is below the Wrap Width. Every
editor's apply rebuilds the block at the Wrap Width and then narrows it, so
deleting text closes the box in and typing widens it back, while a typed
overflow is still measured against the Wrap Width (above). Narrowing cannot
move a line break: every line still fits, and none can take the next word,
which did not fit the wider Wrap Width - so the printer, given the narrower
`^FB`, breaks where the canvas did. The point the lines are justified to stays
where it was before the edit - their start for `L` and `J`, their end for
`R`, their middle for `C` - along the lines, which run down the label at `R`
and `B` and right to left at `I` and `B`; a centred block keeps the parity
of its width, so it moves by whole dots and a run of edits does not creep.
Justified lines stretch to the narrower block, which is what prints. Text
filled in when printing is not narrowed, since what prints may be longer than
the canvas shows: an element with an ID (`Label.fill`), a `^FN` field, a
`^SN` serial and a `^FC` clock keep the whole Wrap Width, and one given an ID
goes back to it. Nor is a `^TB`, a box of fixed size. ZPL has room for one
width, and nothing else is written: a saved label reopens with the narrowed
width as its Wrap Width, and opening a label never narrows a block - a file
prints as it did until the element is edited.

**A narrowed `^FB` never grows past the label.** The lines break at the Wrap
Width or at the room the label leaves the block, whichever is less
(`Document.wrap_room`): measured from the point its lines are justified to,
as the edit found it, to the far edge from their start, to the near edge from
their end, and as far each way from their middle - a `^FB` is "0 to the width
of the label". Each editor holds the block it builds to that room before a
typed overflow is measured (`Document.cap_block`), so text that reaches the
edge wraps there and shrinks the font past the bottom, rather than the box
running off the label; the Wrap Width the user set stays, and a block moved
back from the edge may grow to it again. A block whose point is already off
the label is held to nothing, and none is held narrower than one character,
which would stack its text a letter to a line. A handle drag, of the block
or a group it is in, makes the Wrap Width the box dragged to (the limit is
dropped): scaled with the box, a 218-dot block dragged across a 4" label at
203 dpi took a Wrap Width of 733 to 2663, and typing then grew the box past
the label. A rescale to another resolution still scales the limit with the
block, and a font switch scales it no wider than the label.

**`^FP` lays the characters out one at a time, inside the element's own
upright frame; `orientation` then turns that frame as it turns any text.** The
manual's Field Interactions charts (Tables 45-48) come out of exactly those two
steps. A character is a base character with the combining marks that follow
it - the manual's *combining semantic clusters* - so an accent shares its
letter's cell.

- `H`: a row, left to right, `char_gap` extra dots between each character and
  the next (none after the last), but none after a space, as printed. `width`
  is the advances plus the gaps.
- `R`: run right to left: the first character at the right end, and each with
  its gap to the right of it still.
- `V`: a column, top to bottom, each character centred on it. The column is as
  wide as its widest character; each row is `font_height` tall with `char_gap`
  between rows, so `height` is `rows × font_height + (rows − 1) × char_gap`.
  A space is no row: it goes down by its own width, and the gap, unless it
  comes first.
  Dragging a column's top or bottom sets the row height and its sides the
  font width, each from the one side the handle moves, since a column one
  character wide is often narrower than the minimum a resize clamps to.

`H` with no gap is the whole-string measurement above, unchanged, except in a
bitmap font, which has a gap of its own, and in font `0`. Anything
else is measured a character at a time, which is also how every drawing path
places it: the canvases and the preview all draw from one layout
(`textraster.layout`), so none of them can put a character somewhere the box
does not. Without a font file each character is a bitmap font's magnified
cell, or as wide as font `0` prints it. Inside a block the gap widens every
line and so wraps it sooner - in a `^TB` in a scalable font it follows the
spaces as well; the direction is carried but a block is always laid out left to right
(§18).

#### Frame

| Property | Default |
|---|---|
| `width`, `height` | 200 × 150 dots |
| `thickness` | 2 dots |
| `colour` | `B` — `^GB`'s fourth parameter, `B` or `W` |
| `rounding` | 0 — `^GB`'s fifth, 0 to 8 |

**White is not the absence of a frame.** A thermal head only adds black, so a
`W` frame prints nothing on bare stock and shows only over something already
black. Drawing it black instead is the one case where the canvas would show the
opposite of what prints.

**Rounding** is an index, not a radius: 8 is the most ZPL will round, which is
half the shorter side, so the radius is `rounding / 8 × min(width, height) / 2`.
A border insets its own radius by half the thickness, as it insets its path.

Thickness is a border drawn inward from the element bounds. Its useful maximum
is `min(width, height) / 2` **rounded up**, at which point the border meets in
the middle and the frame is a solid filled rectangle. Clamp to that maximum,
minimum 1. Rounded up, not down: `^GB400,3,3` is a solid 3 dot rule, and half
of 3 rounded down is a border of 1 that leaves a white row through it. A frame
with rounded corners prints a border 2 dots thick for a thickness of 1, and is
drawn so (§18).

The sides are `^GB`'s own range, 1 to 32000 - "value of t to 32000", the
thickness held to fit the sides rather than the sides to fit it - so a rule
one dot thick can be typed, and a box can run the width of any label.

#### Circle

| Property | Default |
|---|---|
| `diameter` | 150 dots - `^GC`'s first parameter, 3 to 4095 |
| `thickness` | 2 dots |
| `colour` | `B` - `^GC`'s third parameter, `B` or `W` |

**The diameter is the box.** `width` and `height` are always both equal to
it, so a circle can never be stretched into an oval; that is `^GE`, an element
of its own. Everything that treats the two sides of a box separately - a
resize, a label shrunk under it (§7), a group scaled along one axis (§5) -
comes back to the largest circle that fits the box it produced.

A circle is the same shape as a frame whose rounding meets in the middle: a
square rounded by half its side. That is how it is drawn, through the frame's
own drawing, so what a frame does with its colour, with a border thick enough
to fill it and with `^FR` a circle does too. Thickness is a border drawn inward
from the circumference, and its useful maximum is the radius, `diameter / 2`
rounded up, where the circle is a solid disc. Clamp to that maximum, minimum 1.

**A circle's border prints a dot thicker than its thickness, and never under 3
dots:** `^GC100,1` and `^GC100,2` print the same 3 dot ring, and `^GC100,8` one
of 9. An ellipse's is the same. Both canvases and the preview draw the border
that prints; the thickness shown in the editors and written to the file is the
one asked for (§18).

#### Ellipse

| Property | Default |
|---|---|
| `width`, `height` | 200 × 150 dots - `^GE`'s first two parameters, 3 to 4095 each |
| `thickness` | 2 dots |
| `colour` | `B` - `^GE`'s fourth parameter, `B` or `W` |

An ellipse fills its `width × height` box, and its two sides are free: nothing
holds it round, as a circle is held. Thickness is a border drawn inward from
the outline, as a frame's is, and its useful maximum is `min(width, height) / 2`
rounded up, where the ellipse is solid. Clamp to that maximum, minimum 1.

**The ring is the ellipse less an inset one.** The hole is the ellipse filling
the box inset by the border `b` on every side, `(b, b, w − 2b, h − 2b)` from the
box's top-left, where `b` is a circle's: a dot over the thickness, and at least
3. So the border is exactly `b` deep at the ends of both axes; it is thinner
than that where the curve turns fastest on a long, narrow ellipse. Both
canvases and the preview cut the ring with one function that gives the hole,
and a printer cut it the same way (§18).

A white ellipse prints nothing on bare stock, as a white frame does, and `^FR`
inverts under the ring's own ink and ignores its colour, as it does under a
frame's border.

#### Diagonal line

| Property | Default |
|---|---|
| `width`, `height` | 200 × 150 dots - `^GD`'s first two parameters, 3 to 32000 each |
| `thickness` | 4 dots |
| `colour` | `B` - `^GD`'s fourth parameter, `B` or `W` |
| `direction` | `R` - `^GD`'s fifth: `R` leans right, bottom-left to top-right; `L` leans left, top-left to bottom-right |

**The thickness is a run along each row, not a width square to the line.**
Every row of dots from the top of the box to the bottom gets a run `thickness`
dots long, and never under 2, so the line's ends are horizontal cuts along the
top and bottom edges. The left end of the run goes from one corner of the box to
the opposite one, so the line reaches **past the box's right edge** by its own
thickness. The four corners, for `R`, are `(0, h) (t, h) (w, 0) (w + t, 0)` from
the box's top-left, and for `L` `(0, 0) (t, 0) (w, h) (w + t, h)`. The box is
still what `^GD`'s sides say, and what the handles, a right justified origin and
an alignment go by, as a printer places it. A consequence worth knowing: a
shallow line looks thinner on paper than a steep one of the same thickness,
since the run is measured across rather than square to it.

Both canvases draw the four corners from one function. The preview draws the
rows: with the slope `s = floor(65536 × w / h)`, row `r`, from 1, starts
`floor(r × s / 65536)` from the box's left edge for `L`, and that far left of its
right edge for `R` (§18).

Its thickness is held to the width. Clamp to that maximum, minimum 1. A white
line prints nothing on bare stock, as a white frame does, and `^FR` inverts under the
line's own run and ignores its colour, as it does under a frame's border.

#### Graphic symbol

| Property | Default |
|---|---|
| `text` | `A` - the field data, which picks the symbol: `A` ®, `B` ©, `C` ™, `D` the UL mark, `E` the CSA mark |
| `font_height`, `font_width` | 48 × 48 dots - `^GS`'s `h` and `w`, 1 to 32000 each, kept as written. 48 is the cell doubled, so a new symbol's file names the size it prints at |
| `orientation` | `N` - `^GS`'s `o`, the same four letters as `^A`'s. A letter the file leaves out is `^FW`'s (§8.3) |

`^GS` prints from the printer's resident GS font, and it is its own element
rather than text in a font called GS: it has no `^A`, no font file and no
`^FB`. GS is a bitmap font, as fonts A–H are: each character of the data prints
in a **cell** 24 dots square, magnified to the nearest whole multiple of
`font_width` across and of `font_height` down, 1 to 10 each, as a bitmap font's
cell is (§3.3, Text). `^GSN,60,60` is a 72 dot cell, `^GSN,90,90` a 96 dot
one. The run is a cell per character with a 2 dot gap per step of `w`'s
magnification between one and the next - one cell for empty data, so the
element always has a box - and the stack is one cell. A quarter turn
transposes the footprint, as it does for text, and the drawing turns about the
element's origin.

**The five symbols are drawn by the designer.** There is no file for the GS
font, so each symbol is a set of strokes on the cell's 24 × 24 grid, laid out
to fill the box the printer's own symbol fills at the cell's top left: ® and ©
15 × 15, ™ 19 × 10, the UL mark the whole 24 × 24 and the CSA mark 22 × 24.
Each is drawn at the larger of its two magnifications and stretched to the
cell, as a printer stretches its dots. Both canvases and the preview blit one
raster made from them, so none of them can draw a different symbol. A
character that is not `A` to `E` is a blank cell: *"Unidentified characters
should default to a space"*. Both points are recorded in §18.

The baseline an `^FT` names is the bottom of a cell, 24 dots down at each
step. Table 33 gives GS's baseline as three quarters of the height, but a
printer put the whole cell above it (§18). That line is in the field's own
frame and turns with it, as text's first baseline does (§8): at R the cell
stands right of the `^FT` x and runs down from its y, at I it hangs below
the line and runs left, and at B it stands left of the line and runs up.
`^FR` inverts under the symbols' own ink, as it does under text's glyphs.

**The resize handles ask for an `h` and a `w`.** The stack asks for the height
and the run, shared among the cells and the gaps between them, the width, at a
quarter turn the other way round. Each takes the **largest** whole magnification
whose cells fit, 1 to 10, and is written as that many cells' worth - 24, 48, 72
and so on - so the file names the size it prints at; the box then snaps to the
cells. The largest that fits rather than the nearest, as a circle takes the
largest circle, because a label shrunk under a symbol goes through the same
rule and a box rounded up would run off it. A group scaled with a symbol scales
its `h` and `w` (§7), and its box is the cell they round to.

#### Barcode

One element, twenty-six symbologies: Code 128 (`^BC`, subsets B and C), Code
39 (`^B3`), EAN-13 (`^BE`), Interleaved 2 of 5 (`^B2`), a UPC/EAN Extension
add-on (`^BS`), UPC-A (`^BU`), UPC-E (`^B9`), EAN-8 (`^B8`), Code 93
(`^BA`), Codabar (`^BK`), Code 11 (`^B1`), MSI (`^BM`), Plessey (`^BP`),
Industrial 2 of 5 (`^BI`), Standard 2 of 5 (`^BJ`), LOGMARS (`^BL`), the
POSTAL family (`^BZ` - Postnet, PLANET and the USPS Intelligent Mail
barcode), Planet Code (`^B5`), Data Matrix (`^BX`), PDF417 (`^B7`),
MicroPDF417 (`^BF`), TLC39 (`^BT`), Aztec (`^B0`, also spelled `^BO`), six
of `^BR`'s twelve, UPS MaxiCode (`^BD`), and QR (`^BQ`). Code 49, Codablock
and the GS1 DataBar family proper are still not offered - see §18.

**Which command spells which symbology, and what each of its parameters
means, is one table** - `zplcore/symbology.py` - read by the model, the
parser, the preview and both editors. A symbology is added there, not in
five places that could disagree about where `^B3` spells its check digit.

**The symbol reaches the canvas as rectangles.** `symbol()` says what kind of
thing the printer will lay down - `linear` for bars and spaces, `grid` for a
matrix of square modules, `stacked` for rows of modules each its own height
in dots (PDF417 and MicroPDF417, whose `h` need not divide by the module
width),
`postal` for bars of differing height, and `dots`
for a symbol drawn at the head's own resolution because it is not squares at
all (MaxiCode's hexagons and rings) or is two symbols each with a module of
its own (TLC39) - and `geometry.barcode_rects()`
turns each into `(x, y, w, h)` in dots. The preview and both canvases draw those and nothing
else, so a symbology that is not bars and spaces needs nothing from them.

| Property | Default |
|---|---|
| `symbology` | `code128` - which of the twenty-six |
| `barcode_value` | `"123456789"` |
| `bar_height` | 100 dots - the bars themselves |
| `module_width` | 2 dots - and, for a matrix symbology, the magnification its own command carries instead of `^BY`'s w. An omitted one is the manual's default for the print resolution: 1 at 150 dpi, 2 at 200, 3 at 300, 6 at 600. A QR code's and an Aztec code's go no higher than 10 (`symbology.LARGEST_MODULE`), read, dragged, rescaled or typed: a ZT410 drew 11, 20 and 200 as 10. It drew `^BX`'s 30 and `^BY`'s 23 as they were asked for |
| `ratio` | 3.0 - the wide-to-narrow ratio Code 39, LOGMARS, the 2 of 5s, Codabar, Code 11, MSI and Plessey draw their wide elements at (below); the rest are fixed-ratio and ignore it. A TLC39 carries its Code 39's in its own command, `^BT`'s r1, 2.0 when left out, and writes no `^BY` |
| `micro_width`, `micro_height` | `2`, `4` - a TLC39's MicroPDF417 module width and row height in dots, `^BT`'s w2 and h2. What an omitted one means depends on the head - the manual's 2 and 4 up to 300 dpi, 4 and 8 at 600 - and they are always written |
| `orientation` | none - `N` upright, `R` 90°, `I` 180°, `B` 270°. None is written as no letter; a letter the file leaves out is `^FW`'s (§8.3) |
| `show_text` | true - whether the value prints as an interpretation line |
| `text_above` | false for every symbology but the UPC/EAN extension, where it is true - the line goes above the bars instead of below |
| `check_digit` | false - and it means two different things. For Code 39 and Interleaved 2 of 5 it *adds* one (a Mod-43 or a Mod-10). For Code 128 it does so only where mode `N` leaves an odd digit at the end of a run in subset C, which it completes (§3.3). For UPC-A, UPC-E, Code 93 and Plessey it only *shows* one: those symbologies carry theirs whatever the command says, so the symbol is identical either way and the interpretation line is not. EAN-13, EAN-8, the UPC/EAN extension and the 2 of 5 pair have no such flag; Codabar's command spells one that ZPL fixes at N, since Codabar has no checksum at all. Defaults to true for UPC-A and UPC-E |
| `code11_check` | `N` - and it reads backwards: Code 11 is not self-checking, so `N` is *two* check characters and `Y` is one |
| `msi_check` | `B` - MSI's four checksums: `A` none, `B` one Mod 10, `C` two Mod 10, `D` a Mod 11 then a Mod 10. `msi_show_check` says whether the line shows what they added |
| `start_char`, `stop_char` | `A` - which of Codabar's four start and stop characters, a pair a reader can be told to expect |
| `quality_dm` | `0` - `^BX`'s quality level. Only ECC 200 is drawn, whichever is asked for |
| `columns`, `rows` | `0` - force `^BX` up to at least this size, so a row of symbols comes out uniform. Data that will not fit the forced size draws nothing |
| `format_id`, `escape_char`, `aspect` | `6`, empty, `1` - `^BX`'s format ID (carried; it applies to the quality levels that are not drawn), the character that introduces an escape sequence in the field data, and square or rectangular. The manual's default for the second is `_`, but a ZT410 printed `_1ABC`, `__AB` and `_d065B` as they stand under a `^BX` that named none, and read them as escapes under one that named `_` |
| `security` | `0` - `^B7`'s error correction, 0 to 8. Level 0 detects errors without correcting any; each level up roughly doubles the codewords spent |
| `truncate` | `N` - drop `^B7`'s right row indicator and stop pattern, about a fifth narrower and worth having only where the label will not be damaged |
| `micro_mode` | `0` - which of MicroPDF417's 34 sizes `^BF` asks for, by the manual's Table 10: one to four columns, four to 44 rows, each with its own error correction. The mode fixes the size; data that does not fit it draws nothing |
| `aztec_size` | `0` - `^B0`'s error control and symbol size in one number: `0` the default, `1`–`99` a percentage of correction, `101`–`104` a compact symbol of that many layers, `201`–`232` a full-range one, `300` a Rune |
| `eci`, `menu`, `append_count`, `append_id` | `N`, `N`, `1`, none - `^B0`'s extended channel codes, reader-initialisation flag and structured append. All carried, none simulated |
| `databar_type` | `1` - which of `^BR`'s twelve. `7`–`10` are UPC-A, UPC-E, EAN-13 and EAN-8, and `11`–`12` GS1-128; `1`–`6` are the DataBar family and are not drawn (§18). `bar_height` is in dots here as everywhere, always a whole number of modules, since `^BR` counts it in them |
| `separator`, `segments` | `1`, `22` - `^BR`'s separator height and segments per line. Carried; nothing draws a composite yet |
| `postal_type` | `0` - `^BZ`'s Postnet, `1` PLANET, `3` the USPS Intelligent Mail barcode. `2` is reserved and draws nothing |
| `maxi_mode` | `2` - `^BD`'s mode: `2` a US parcel's sorting code (numeric postal code) ahead of the message, `3` an international one (alphanumeric postal code), `4` a plain message, `5` the same with more error correction, `6` reader programming |
| `origins` | none - `^FM`'s origins for a PDF417 or MicroPDF417 series, one per symbol, as offsets from the element's top-left, or none for a symbol `^FM` excludes. None altogether for a barcode placed by `^FO` or `^FT` |
| `symbol_number`, `symbol_count` | `1`, `1` - which of how many MaxiCodes, up to eight, carry one message between them |
| `dpi` | the document's resolution - the head a barcode is drawn for. Only MaxiCode's size depends on it (below), and the document keeps it current |
| `mode` | `N` - how Code 128 reads its data: `N` by the data's own `>` codes, `A` choosing the subsets for itself, `U` an SSCC, `D` GS1 application identifiers (§3.3); no other symbology has a mode |
| `quality` | QR's error correction: `Q` when `^BQ` leaves it out, `M` when `^BQ` names a letter QR has no level for - the manual distinguishes the two |
| `qr_model` | `2`, the model the manual recommends. `1` is carried but drawn as 2 |
| `qr_mask` | `7`, the manual's own default rather than "whichever scores best" |
| `font` | `('0', 20, 20)` for a new barcode, font 0 at 20 dots - the `^A` before the barcode command, which sets a Code 128's interpretation line's font and no other symbology's (below); for one read from a file, the `^A` it had, else none, whatever the file's `^CF` (§8.3) |
| `printer_font_name`, `printer_font_spec`, `font_path` | none - for an `^A@` before the barcode command: the font's name, its `d:f.x` path as the file gave it, and its file on this machine if it is installed (§10.2). A save writes the path back |

**`width` and `height` are the footprint, not the bars.** The element box is
the symbol plus the interpretation line, transposed when the barcode is
rotated:

```
linear:  run = sum(module widths) × module_width,  stack = bar_height
         a wide element is floor(module_width × ratio) dots
grid:    run = columns × module_width,             stack = rows × module_width
postal:  run = bars × pitch,                       stack = bar_height
         pitch = floor(2.5 × module_width) dots
stacked: run = modules across × module_width,     stack = rows × bar_height
dots:    MaxiCode's one size at the document's resolution, about 26 mm across:
         210 × 200 dots at 203 dpi, 300 × 299 at 300, 630 × 596 at 600
box      = (run, above + stack + below) upright,  transposed rotated
           above, below = text_space(): the line's height and its gap on its
           side of the bars, and 13 dots below for a UPC or EAN's guard bars
```

**A wide element is a whole number of dots, rounded down** (`wide_dots()`):
`^BY2,2.5` makes it 5, and so does `^BY2,2.7`. The manual's Table 12 says so
and a printer did it at all 66 combinations read, though the manual's example
beside the table rounds `^BY9,2.4`'s 21.6 up to 22. Two symbologies have an
element of a third width. Code 11's `0`, `9` and `-` have one wide element where
the other characters have two, and it is `floor(5 × module_width × ratio / 3)`
dots, which at 3.0 makes every character as long as the rest. Plessey's
terminator starts with a bar as wide as a wide and a narrow together.

The postal codes are the one family that does not vary bar *width*. Every bar
is one module wide and two and a half from the next, rounded down, and the gap
after the last is part of the symbol: a printer centres the text and turns the
bars with it counted in. What carries the data is how tall each bar is and
where it sits. `^BY`'s ratio
changes nothing in them, though the manual gives `^BZ` one. Their encoder
returns each bar's top and bottom as a fraction of the symbol's height -
`(0.0, 1.0)` a full bar, `(0.6, 1.0)` a short one - and the Intelligent Mail
barcode uses four such extents rather than two. In dots (`bar_span()`) a short
bar is two for every whole five of height, and an Intelligent Mail bar stops
`floor(height / 3)` short of the edge it does not reach.

A matrix symbology has no bar height at all - its size is its grid - so
neither its own command nor `^BY` carries one, and the Bar Height row is not
offered for it.

**A PDF417's and a MicroPDF417's rows are a height in dots.** Neither's `h`
is a multiple of the module: the manual's own `^BF` example, `^BY6^BFN,8,3`,
is drawn with modules 6 dots wide and rows 8 dots tall, and a printer drew
both `^BY2^BFN,4` and `^BY2^B7N,4` in rows 4 dots tall. An omitted `h`
is `^BY`'s whole-symbol height divided by however many rows the symbol has,
rounded down and never under 1, as a printer drew both (§18) - for a `^BF`,
10 when there is no `^BY` either. How many rows is not known until the data
has been encoded, so it is worked out then and written back. The module width
is `^BY`'s, so each writes a `^BY`. A `^B7` with neither its columns nor its
rows given takes the manual's 1:2 aspect ratio as a printer takes it: the
fewest columns that bring the symbol nearest half as tall as it is wide,
counting a row as 3 modules tall whatever `h` says. `^BF`'s `m` names one of 34 fixed
sizes rather than letting the data choose one, so the Size row offers all 34
by columns and rows, and data too long for the size draws nothing and keeps
that size's footprint. A drag asks for a module width across and a row height
down, independently, as a linear barcode's does. The symbol starts in byte
compaction, so a message that opens with text spends a codeword latching into
it. The room the data leaves is padded with the eight codewords a printer
pads with, over and over - text compaction's switches between its submodes,
which decode to nothing - starting again, after a 900 more, every three times
through, where zint pads with a text latch. Every size, every correction share and both of
Table 10's capacities are checked against the table; every size filled to
its last codeword is drawn module for module as zint draws it, and read back
by zxing-cpp. Seven symbols on a printed label - four `^BF` sizes, a series
of two and a `^B7` - match it module for module, padding and all.

**PDF417 and MicroPDF417 write a message in the modes a printer does**, which
are not always the fewest codewords, since what does not fit the size asked
for draws nothing. Fourteen digits or more go into numeric compaction, and
fewer only when there is no text next to them: any number in a MicroPDF417 or
after bytes, eight or more in a PDF417 or after text. Text is written a
character at a time: a capital among lower case, and punctuation anywhere, is
shifted to, unless five capitals or four of punctuation come together, which
are latched to. A byte text cannot hold is shifted to when it is alone in
text, and otherwise takes text of fewer than five characters either side into
byte compaction with it. A message too long that way for its size - a `^BF`,
or a `^B7` given both its columns and rows - goes in as bytes alone if it
fits so, as letters and digits by turns do.

A backslash in either one's field data starts an escape, read before the
message is compacted or an `^FM` series cut up: `\&` is a carriage return with
a line feed and `\\` a backslash, as the manual has them, and a printer drops
the backslash before anything else, or at the end of the data. The field is
saved as it was typed. A Code 128 in mode `A` reads the same escapes; its
other modes and the other symbologies carry a backslash as it is.

**An `^FM` series is one element.** `^FM` gives a PDF417 or MicroPDF417 whose
message is too long for one symbol an origin for each symbol it needs - up to
sixty, an `e` for one left out - and the printer cuts the message into pieces,
one a symbol, each carrying a control block that says which piece it is and
of how many, so a reader can put them back together - as a printer writes
it: the marker, the piece's index, a file ID of three codewords (`0, 0, 36`,
which both series on one printed label carried), a field giving the count,
and on the last piece a terminator, after the padding. Every piece leaves
room for the whole of it, terminator and all, as a printer did. The designer
holds the
whole series as one barcode element: its box goes round every symbol that
prints, the origins are held as offsets inside it, and so a drag, a nudge, a
paste, a group move or a rescale carries every symbol without knowing it is
one of several. Each symbol is the size the command asks for - `^B7` with both
`c` and `r` gives every one that shape, and otherwise each piece fills the
largest the command allows - and each is turned about its own origin, as
`^FO` turns any field. Data cut into more pieces than there are origins
prints nothing at all - the manual's "if too few are designated, no symbols
print", which a printer bore out - and keeps one symbol's footprint at the
first origin, with the reason on `symbol_error`. Data that fits one symbol
still draws a symbol with a control block, one of one. A field after a series
follows its first origin, whether or not anything printed. A series offers no resize
handles: Edit Barcode's **Positions** lists each origin as a label position
with a Print tick, and Add puts a new one a symbol's height and a gap under
the last. An empty list places the barcode by `^FO`, where its box was.
`^FM` before any other symbology is ignored, as the printer ignores it, and
not kept. Every piece of the manual's own example, and of series in both
symbologies at every turn, reads back through zxing-cpp and joins to the
message; the control block is laid out module for module as zint lays out its
own structured append given the same file ID.

**A MaxiCode is one size.** UPS's parcel symbol is 33 rows of 30 hexagons
round a bullseye, about an inch across at every resolution: `^BD` carries no
height, magnification or orientation, and the manual says `^BY` "has no
effect" on it. So it is written with no `^BY`, `^FW` does not turn it, it
offers no resize handles, a group resized round it moves it without resizing
it, and its size in dots is the resolution's. Settling a design on another
printer, whether the dots are rescaled or kept, re-draws it at the same size
on paper (§11). Its field data is what the manual describes: in modes 2 and 3
a high-priority message comes first - `aaabbbcccccdddd`, a class of service,
a country code and a nine-digit ZIP+4, or `aaabbbcccccc` with a six-character
alphanumeric postal code - and the rest is the message, normally fields
separated by GS and RS and ended by EOT, written as `^FH` escapes. Modes 4, 5
and 6 carry the whole field as the message. A high-priority message that does
not fit its mode draws nothing, keeps the symbol's footprint and says why; a
printer errors out on the same field.

**A TLC39 is two symbols.** `^BT`'s field data is a six-digit ECI number, and
then, after a comma, a serial number and whatever else follows it; the Code
39 carries the ECI number and a four-column MicroPDF417 the rest, its commas
written as asterisks. With no comma after the ECI number there is no
MicroPDF417, only the Code 39; an ECI number that is not six digits draws
nothing and keeps the Code 39's footprint, since the printer refuses it. The
Code 39 is `^BT`'s w1, r1 and h1 - module width, ratio and height, held
where every barcode holds them - and the MicroPDF417 its w2 and h2, a module
width and row height in dots. As a printer drew them (§18): the MicroPDF417 on
top, one of the Code 39's modules in from the origin and a dot down; the Code
39 one of its own modules below it, at the origin's left; and a lone Code 39 `T`, with
no start or stop, ten of the Code 39's modules past its end and past each of
its ends up and down by 0.2136 of its height - 250 × 99 dots for the manual's
example at a 203 dpi head's defaults. Its Code 39 and `T` are what it is
turned and justified by, and its box: a MicroPDF417 wider than they are runs
on past it. A `T` taller than the MicroPDF417 leaves room for reaches up past
the `^FO`, and the box with it; an `^FT` names the last row of the Code 39.

The MicroPDF417 carries the letters and digits after the first comma, with
asterisks for the commas between them, and leaves out anything else; more
than 25 characters between commas, or 150 in all, print nothing. It opens
with ISO/IEC 15438's linkage flag, which zxing-cpp will not read, and is
compacted and padded as a `^BF` is. How many rows it is given room for goes by
how many characters there are, not by what they are: for a serial number
alone 6 up to 22 characters and 8 past that, and otherwise the smallest
four-column size that holds them in byte compaction, but never the one of
four rows. What does not fit that goes in bytes, with no linkage flag, if it
fits so; failing that it is drawn a size larger, which reaches up past the
`^FO`; and failing that a printer leaves the MicroPDF417 off, where this
draws nothing and says why. Two module widths in one symbol cannot be
a grid, so it is drawn in dots as a MaxiCode is, turns as one field, and
offers no handles; Edit Barcode's Module Width, Ratio and Bar Height set the
Code 39, and two number boxes the MicroPDF417. Every one of the five sizes
has a default per head, resolved on reading and always written back.

Because a quarter turn leaves the box axis-aligned, rotation needs nothing from
hit-testing, dragging or the resize handles - they only ever see the box.

**Derive the width from the symbol, not from the character count.** Code
128's subset C packs two digits into one symbol, so `(35 + n×11) × module_width`
is wrong by nearly half for a numeric value in mode A - and no formula at all
covers Interleaved 2 of 5's checksum digit or EAN-13 and the extension's own
fixed lengths. Summing each symbology's own encoded module widths is right for
all of them; only Code 128's happens to have a closed form as well.

**What a Code 128's data becomes is its mode's business** (`code128.symbol()`,
which gives the symbol values and the line of text together). All of it was
read back out of the bars a ZT410 drew (§18):

- **`N`** starts in subset B unless the data opens with `>9`, `>:` or `>;`, and
  changes only where the data says so: the manual's Table 7 of `>` and one
  character. One the subset has no meaning for is passed over, as is a start
  code anywhere else. Subsets A and C take two digits to a symbol. A character
  that is no digit is passed over where a pair would start and takes the digit
  before it with it where a pair would end, and an odd last digit is dropped.
  `check_digit` completes that odd digit, in subset C, with the check digit of
  the digits in a row it ends. It does nothing else, and nothing at all in the
  other modes. A `~` or a `^` as it is, which takes an `^FH` escape to be there
  at all, is passed over; `>=` and `><` are theirs. SHIFT (`>4`) lasts for one
  character, but where an escape comes next what follows that is read in the
  other subset too.
- **`A`** chooses for itself, and `>` is only a character. A backslash starts
  an escape, read first, as in a PDF417: `\&` is a carriage return with a line
  feed, `\\` a backslash, and one before anything else is dropped, so
  `C:\dir` prints as `C:dir`. A run of four digits or more goes into subset C.
  An odd digit goes last when the data starts with the run and first when it
  does not. Subset A is for control characters and B for lower case. A
  character the subset has not got is reached by SHIFT when the next is one
  only the subset has, or there is no next, and by changing subset otherwise.
- **`U`** is an FNC1, the first 19 digits and their check digit. Fewer are filled
  up with zeros on the *left*; the manual says the right. Anything else in the
  data is left out of the bars. The line has every digit given, however many,
  the spaces and parentheses among them, and the check digit.
- **`D`** is an FNC1, then the data in the subsets `A` would choose, but for
  where an odd digit goes. Parentheses and spaces are for the line alone. `>8`
  or a GS is another FNC1, unless it is the last thing there, and any other `>`
  ends the data. When it starts with the identifier 00, 01 or 02, the 18 or 14
  digits after that lose whatever else stands among them, and the last becomes
  their check digit whatever was written there.

The interpretation line prints the encoded value - including a check digit
when there is one, and EAN-13's own thirteenth digit or the extension's fitted
length always. `text_line()` is what it says, which for some symbologies is
more or less than that:

- a Code 39's has its start and stop asterisks round it - a LOGMARS's, the same
  bars, has not - and a Codabar's its start and stop letters. A Code 93's has a
  small box at each end and a Code 11's a triangle, its bars' start and stop
  having no character;
- a Code 93's has each shift (`&`, `'`, `(` or `)`) and the character after it
  as the one the two stand for in the manual's tables 5 and 6, so `)A` is an
  `a`. A control character is a solid box and the character it is Ctrl of
  (`code93.shown()`);
- a Plessey's check digits, when shown, are its check's bits read as the data's
  are, least significant first;
- a POSTNET's and a PLANET's leaves out the check digit its bars carry. One
  given 6, 10 or 12 digits, a ZIP code's 5, 9 or 11 and one more, is taken to
  have its check digit already: the line leaves that out, and so does the sum
  for the new one, but the bars have both;
- an Intelligent Mail barcode's is in groups: 2 digits, 3, the mailer's 6 (or 9
  when they start with a 9), the serial number's 9 (or 6), then a ZIP code's 5,
  4 and 2.

What the line is set in is `text_font()`:

- a Code 128's is the font its `^A` selected, at that font's dot height. After
  an `^A@` that is the downloaded font it names, when it is installed here. It
  is never the font set for the whole label, which is the text fields';
- a Code 128's in mode `D` is font 0 whatever its `^A`, as high as it is wide,
  at the size that fills the bars (`_fitted_size()`). The printer starts at
  twice the bars' width over the number of characters. When that is too wide it
  goes down to the first size that fits, and when it is not it goes up for as
  long as the next is narrower than the bars;
- a Code 128's with no `^A`, and every other symbology's whatever `^A` comes
  before it, is font A magnified by the module width: 9 dots high for each dot
  of module width at 203 dpi;
- an EAN-13's, EAN-8's, UPC-A's or UPC-E's digits under the bars, and a UPC/EAN
  extension's over them, change from font A to font E, OCR-B, at the module
  width the manual gives for `^BU`: 3 dots at 203 dpi, 5 at 300 and 9 at 600
  (`OCR_MODULE`). Font E is magnified once for each time that width goes into
  the module width - an extension's twice at the most;
- an Intelligent Mail barcode's is font 0, 40 dots high and 8 wide for each
  dot of module width, 10 at least.

So the editor offers Text Height for a Code 128 only (`text_font` in
`BARCODE_FEATURES`). A new barcode is given a font, `DEFAULT_FONT` (font 0 at
20 dots), so that it has a height to set. One read with no `^A` shows the
height the printer gives it, and gains an `^A` only when that is changed: an
edit of its bars leaves its line as it prints.

The line's cell starts 6 dots under the bars, or ends 8 dots above them
(`TEXT_GAP_BELOW`, `TEXT_GAP_ABOVE`), and the box takes in the line and its
gap. A Code 128's starts at the bars' left edge once an `^A` has named its
font, and one longer than the bars runs on past them, and past the box. So
does an Intelligent Mail barcode's. The line of a Code 128 with no `^A` or in
mode `D`, and of every other symbology, is centred (`text_from_left`),
counting the gap after its last character as part of it. All of it turns with
the bars. A printer settled each of these (§18).

**A UPC or EAN's digits stand among its guard bars.** `GUARD_BARS` are the
bars of an EAN-13, EAN-8, UPC-A and UPC-E that reach 13 dots past the rest
(`GUARD_DROP`), whether or not the digits print and whichever side they are on.
Digits under the bars start 4 dots below the ordinary ones and are in the runs
of `GUARDED_DIGITS`: the first of an EAN-13, and the first and last of a UPC-A
and a UPC-E, are outside the bars, and so outside the element's box, which is
as wide as the bars. `^FO` and `^FT` name the ordinary bars' corner. Digits over
the bars are one centred line like any other symbology's. A UPC/EAN extension
has no guard bars; the feet of its digits are 4 dots over its bars.

**A `^BR`'s UPC, EAN or GS1-128 is not laid out as `^BU`'s or `^BC`'s is.** The
printer keeps blank modules at both ends of the bars, 7 of them, or 10 for
types 11 and 12, and places the field by the whole of it, so they are inside
the element's box (`quiet_modules()`). It gives a UPC or an EAN-13 bars 74
modules high and an EAN-8 60, with no guard bars and whatever the command's
height, which is why the editors offer Bar Height for types 11 and 12 alone
(`symbology.features()`). Theirs is the command's height times the
magnification, 25 modules when it is left out and never `^BY`'s. There is no
line of text. A magnification over 10 is 10, and the manual's default
orientation of `R` is wrong: it is `^FW`'s, as every command's is.

Types 11 and 12 choose their subsets by rules of their own
(`code128.databar_symbol()`): as mode `A` for digits, and subset C for two that
are all the data, but between A and B by the next character only one of them
has, however far on, with A where there is none and never a SHIFT. Type 12
prints nothing for data of fewer than three symbol characters.

The canvases and the preview draw the line as they draw a text field: it is
one, `BarcodeText` - several, for digits among guard bars - which
`text_pieces()` places in the bar code's own frame.

**The UPC and EAN symbols fit the value to a fixed length rather than
validating it.** They have room for 11 digits (UPC-A), 12 (EAN-13) and 7
(EAN-8), pad fewer with zeros on the left, and work out the check digit after
them. What they do with more was read back from a ZT410's bars (`ean13.fit()`):

- one digit more is taken for the check digit and left off, right or wrong, so
  the 12 digits printed under a UPC-A are the same symbol as the first 11;
- with more than that a UPC-A or an EAN-8 has the last of them, an EAN-13 the
  first and then the last 11, and an EAN-8 given 9 to 13 the sixth to the
  twelfth;
- a character that is no digit is a 0, and still takes up its place;
- **UPC-E** (`upce._read()`) is given 10 digits, by the manual, and shortens
  them. It takes the short form as well: 6 digits, 7 with the number system
  ahead of them, or 8 with a check digit after, which is worked out again. A
  number system of 1 inverts the parities and is left out of the check digit;
  any other is a 0. Of 11 digits it has the *first* 10, so a full UPC-A number
  is not a way to give it one, and of more the last 10;
- the **extension** is 2 digits if that many or fewer were given and otherwise 5,
  the first 5 of more.

A `^BR` reads its UPC and EAN types' data otherwise (`databar._bars()`): too
many digits lose their first ones, but the check digit is over them all, and
nothing prints for more than 12 or for a UPC-E that can't be shortened.

Interleaved 2 of 5 similarly gets a leading zero if, after any check digit, its
own digit count is odd - two digits share every symbol, so an odd count cannot
be interleaved at all.

Resizing a barcode is a request for a module width and a bar height, not for an
arbitrary rectangle: the drag sets those two and the box snaps back to what
they produce, so the symbol is never stretched to fill.

**Code 128's `width` has a closed form**: `(35 + len(value) × 11) × module_width`.
The constant 35 is the start, check and stop modules; each data character is
11 modules. It holds only for Code 128 subset B - see above.

#### Image

| Property | Default |
|---|---|
| `image_path` | the file the user chose |
| `width`, `height` | the picture's own shape, 200 dots on its longer side; a PDF page its actual size |
| `crop` | `(0, 0, 1, 1)`: the whole picture |
| `page` | 1: which page of a PDF |
| `ratio_locked` | on for an image the user adds |

**Lock Ratio** (`ratio_locked`) keeps the box in the proportions of the part
of the source the crop keeps - its pixels, or a PDF page's points. While it is
on, a typed Width brings the height to match and a typed Height the width; a
canvas handle on a side sets that side, and at a corner the side dragged
further, relative to its size, decides, the other following, with the edges
the handle leaves held still and the box stopping where the label stops either
side; scaled with a group, its height scales and its width follows; and a
smaller label shrinks it, its shape kept. Turning it on puts the height back
in proportion to the width, and shrinks it, shape kept, if that leaves it
bigger than the label. Replacing the file keeps the width and takes the new
picture's height while it is on, and fills the box as it is while it is off.
Nothing is saved for it: an image read from a file is locked if its box is
in its source's proportions to within a dot, and unlocked if it was saved
stretched.

**Actual Size** puts an image of a PDF page back to the part kept at its true
size, points × dpi / 72, where it is, moved onto the label and shrunk, shape
kept, only as far as the label needs. A JPEG or PNG has no size in inches,
and a PDF image read back from a file is a picture, so neither has one.

Loaded from JPEG, PNG or a page of a PDF. The image is resized to the element's dot dimensions
(high-quality/Lanczos resampling) and then converted to 1-bit with
Floyd–Steinberg dithering. That dithered bitmap is what is displayed, what is
saved, and what is printed. Resizing the element re-dithers from the original
source at the new size — never from the previous bitmap.

**Crop** is the part of the source the box shows: left, top, right and bottom,
each a fraction of the whole source, so one crop holds whatever the source's
resolution. Only the kept part is resized into the box. A crop is applied at
the scale the image prints: the part kept neither grows nor shrinks and stays
where it was on the label, and the box closes in around it. Widening the crop
grows the box back out the same way, so a crop undone by hand lands where it
began. Whatever then hangs off the label is moved back onto it, and is shrunk,
its proportions kept, only if it is bigger than the label. Replacing the file
shows the whole of the new picture. A cropped image is saved without
`^FXDESIGNER_PATH` (§8.2), so reopened it is the kept part at its printed size
and the crop can no longer be widened.

**A PDF page** is told by the file's contents (`%PDF-` in its first 1024
bytes), not its name, and is measured as a PDF viewer shows it: its crop box,
turned by its `/Rotate`. It is not resized from a picture: at every size the
box is given, the part the crop keeps is drawn afresh from the page straight
to 1-bit, without anti-aliasing, so bars and text land whole on the dot grid
and greys come out as the renderer's halftone rather than Floyd–Steinberg
dithering. Added, the kept part goes on at its actual size, the page's points
× dpi / 72 - a 4 × 6 inch page fills a 4 × 6 inch label - and is shrunk, its
proportions kept, only if it is bigger than the label. A PDF of more than one
page, or whose page at actual size is bigger than the label, opens the Crop
window first, with a Page row for several pages (§7.3); its Cancel adds
nothing. Replacing the file with a PDF keeps the box, as for a picture; for a
PDF of several pages the Crop window opens first to choose the page, measured
in that box, and the page chosen is cropped as Crop does. The panel names the
page after the file's name for a PDF of several pages. An image from a PDF is
saved without `^FXDESIGNER_PATH`, like a cropped one: reopened, it is a
picture, with the same dots, that a resize dithers from its preview.

The page is measured and drawn by poppler-utils' `pdfinfo` and `pdftoppm`,
run as programs with a time limit (15 s to measure, 60 s to draw). Without
them a PDF chosen in + Image or Replace Image gives a message naming the
package and changes nothing; in the core, adding a PDF as an image or putting
one into an image raises `pdfpage.PopplerMissing`, its message that same one,
and changes nothing (POPPLER_UTILS.md). They count as missing when either is
found but won't run, as well as when it isn't found: each is run once with
`-v`.

poppler-utils is the default **PDF engine**. A program using the core may give
`pdfpage.set_engine()` an engine of its own: a `pdfpage.PdfEngine`, which
measures a page, draws part of it 1-bit at a given size, draws the Crop
window's grey picture, and says whether it can draw at all. Everything in
this section then holds with that engine in poppler-utils' place, and with
its own `missing` message in place of the one naming the package.
`set_engine(None)` puts poppler-utils back. `pdfpage`'s functions are the
only way the core and the frontends reach an engine, and they make every
engine behave alike:

- They ask it only about a file that holds a PDF header, from page 1, while it
  says it can draw.
- They keep its measurements until the file or the engine changes.
- They make what it draws 1-bit, or grey, at exactly the size asked.
- They count an exception from it as no answer, with a warning.

POPPLER_UTILS.md gives the contract, and `tests/check_pdf_engine.py` checks
an engine against it.

**A file that can't be drawn** is refused, rather than added as an image with
no picture that the saved label would leave out, so the label would print
without it. This covers a damaged or cut-off JPEG or PNG, a file that isn't a
picture, a PDF the engine can't read (damaged, or locked with a password:
"*name* isn't a PDF LinuxZPL can read: it may be damaged, or locked with a
password."), and a page past a PDF's last. + Image and Replace Image check
before anything else, the Crop window included: they show a message naming the file and why,
titled PDF for a PDF and Image otherwise, and change nothing. In the core,
`Document.image_problem(path, page)` gives that message, or None, and
`add_image_element` and `replace_image` raise `model.UnreadableImage` with it
and change nothing. The check is the same one that decides whether an image
draws as a broken one (`ImageElement.has_picture`).

---

## 4. Main window

```
┌─────────────────────────────────────────────────────────┐
│ File Edit … Settings Help Title  ↶ ↷  − Fit +  Align ▾ ✕│  header bar
├────────────┬────────────────────────────────────────────┤
│ [+ Text]   │in│0   1   2   3   4                         │  rulers, when shown
│ [+ Time]   │──┼─────────────────────────────────────────│
│ [+ Frame]  │1 │           design canvas                 │  tool palette,
│ [+ Circle] │2 │                                         │  scrollable canvas
│ …          │  │                                         │
├────────────┴──┴─────────────────────────────────────────┤
│ Ready                           1.251, 0.798 in  75% ▏  │  status bar
└─────────────────────────────────────────────────────────┘
```

The menu bar sits in the header bar. At its right end are undo and redo
(disabled when their history stack is empty), the zoom group `−` / `Fit` /
`+`, and `Align ▾`, in that order. The element tools are a vertical palette
down the left of the canvas. (GTK packs the cluster at the header bar's end;
Qt puts it in the menu bar's right corner.) The canvas is
scrollable, with the vertical scrollbar always present so the width a fit is
measured against cannot change when it appears.

**Title.** The titlebar names the file being edited - its basename, not its
path - and `LinuxZPL` when no file is open. It is set when the window opens and
again wherever the current file changes: New, Open, and a save that adopts a new
path. A failed save leaves it naming the file still being edited. Neither the
toolkit nor any other name for the program appears in it, in either frontend;
where the titlebar is a header bar the window's own title is set to match, so
the task switcher says the same thing. A program embedding the window may name
the label instead (below).

**Opening size.** The window opens onto the monitor the pointer is on — not
whichever is primary — at a comfortable fraction of that monitor's *work area*,
never larger than it, capped at 1200 × 900, and centred. A window taller than
the work area is placed wherever the window manager can put it, which on a
stacked multi-monitor desktop can be almost entirely off the bottom edge and is
indistinguishable from the application never starting. Nothing may impose a
minimum that stops the window being shrunk: the canvas is inside a scroll area
and must never dictate the window's size.

**Remembered.** Position and size are written to the settings file on close and
restored next time, clamped back onto the monitor that is attached then — which
may be smaller, or elsewhere, than the one they were saved on.

The zoom percentage is its own widget in the status bar, so a status message
does not wipe it away; `(fit)` marks a scale being decided by a fit rather than
pinned. Beside it, another widget of its own gives **where the pointer is** on
the label, in the grid's unit (§7.3): inches to the thousandth, millimetres to
the tenth or whole dots, `1.251, 0.798 in`, about one dot's worth at 203 dpi.
It follows the pointer over the canvas, during a drag too, and is blank while
the pointer is anywhere else. It has no switch.

**The rulers**, shown by View ▸ Rulers (§6.3) and hidden until they are, run
along the canvas's top and left edges, 20 pixels thick, outside the area that
scrolls, so they stay put while the label moves under them. Their 0 is the
label's top-left corner, found from where the canvas is on screen, so it
follows the scroll position and the centring of a label smaller than the view.
Along the label they are white, beyond it shaded. They are in the grid's unit,
which the square where they meet names. Their numbered step is the smallest
of 0.1, 0.2, 0.5, 1, 2, 5 or 10 inches, 1, 2, 5, 10, 20, 50, 100 or 200 mm, or
10, 20, 50 dots and so on up to 5000, that keeps the numbers 50 pixels apart,
divided into tenths, fifths or halves - the finest that keeps the marks 5
pixels apart - with a longer mark at each half. Decimal inches, as Label Size
takes them, not a carpenter's sixteenths. The left ruler's numbers read up it.
A red mark on each follows the pointer. Showing or hiding them takes their
room from the view or gives it back, and a fit follows. Both frontends take
their marks from the core, so they number the same ones.

**For a program that embeds the window.** Either window may be opened by
another program, which keeps its labels somewhere other than in files. Both
offer it the same calls, by the same names, and with none of them made the
window behaves exactly as described everywhere else in this spec. The
behaviour is in `zplcore/embedding.py`; `tests/test_embedding.py` holds both
windows to it.

- `set_document_handler(handler)` takes a `DocumentHandler`, or `None` for
  the window's own ways. The window tells it when a label is `opened` (New,
  a file, or text - with no path for New and text), once the label is in
  place, its history started and its unsaved flag settled; when the label is
  `saved` to a file; and when the unsaved flag turns (`dirty_changed`), but
  not on every edit.
- The handler's `title()` names the label in the titlebar, or gives `None`
  for the window's own title. It is asked after every load, save, New,
  recorded change, undo and redo, whenever the unsaved flag turns, and again
  after `opened` and `saved`. `update_title()` asks again.
- The handler's `check_unsaved()` is asked before New, Open, Open Recent and
  closing, every time: `True` goes on, `False` stops there, `None` leaves it
  to the window's own question, asked only when there are unsaved changes.
- The handler's `image_chosen(path)` is asked by + Image and Replace Image
  once the person has chosen a file - and, for a PDF, its page and what to
  keep of it - just before the image is added or changed; cancelling any
  of those asks nothing. It gives back the path to use, perhaps another
  file, or `None` to add or change nothing. It is never asked about a file
  an image can't draw, and a path it gives back is checked the same way,
  for the page chosen: one that can't be drawn is refused, saying why, and
  nothing changes.
- The handler's `resolution_differs(document_dpi, printer_dpi, assumed)` is
  asked wherever the window would ask about a label drawn for another
  resolution, and before it does, and about an empty label, which the window
  rescales without asking (§11): `'rescale'` and `'keep'` do what the
  question's buttons do, `None` leaves it to the question, and `'handled'`
  leaves the document as it is, at its own resolution. The handler may put
  another document on the canvas (`show_document`) before giving that answer.
  A size accepted in Label Settings then goes to the document on the canvas,
  in inches at its own resolution, and a label home typed there to it too.
- The handler hears about the undo history, each state of the label being an
  entry that stays the same object for as long as the history holds it.
  `recording(entry)` comes before a change is recorded, and what it does to
  the document is part of that entry; `restored(entry)` after undo or redo has
  gone to one; `history_started(entry)` when New or a load starts the history
  afresh, just before `opened`. `history` is the window's own
  (`zplcore/history.py`), the same 50 entries described in this spec.
- `show_document(document, history=None)` puts another document of the same
  label on the canvas, with the history given or a fresh one. The file, the
  unsaved flag, Open Recent and the printer's resolution stay as they are, and
  neither `opened` nor `history_started` is called. An edit still pending in
  the panel, or a nudge, is recorded for the document being replaced first.
- `load_text(text)` opens ZPL given as text, as a label with no file: Save
  asks for a name and Open Recent is not touched. It and `load_zpl_file(path)`
  return whether the label loaded, and neither asks about unsaved work.
- `recent_files()` gives Open Recent as the settings file holds it, the latest
  first; `forget_recent(path)` takes one file off it.
- `properties.add_form_hook(hook)` has `hook(element, form)` called each time
  the Properties panel builds one element's editor form, once its rows are
  in and, in GTK, before they are shown. `form.body` is the widget the rows
  are in, and the ID box there is named `element_id`.
  `properties.remove_form_hook(hook)` stops it; adding or removing one builds
  the panel again at once, so what a hook adds appears and goes with it.
  `properties.refresh()` builds the panel again.
- `image_start_dir`, `None` unless set, is the folder + Image and Replace
  Image open in; `None` leaves the folder to the file chooser.
- `zplcore.helpdocs.set_help_handler(handler)` gives `handler(parent, topic)`
  every help request first: each Help button, F1, and Help > Contents. A
  true answer means it showed the help; a false one, or no handler, opens
  LinuxZPL's help as described in §6.8.

---

## 5. Canvas behaviour

### Display

- The canvas draws in label coordinates, uniformly scaled. All hit-testing
  converts pointer position back to label coordinates before comparing against
  element geometry.
- **The scale is a zoom level, or a fit.** A fit is measured against the
  *visible area*, never against the canvas itself: the canvas's own size is a
  consequence of the scale, so measuring against it is a feedback loop. The
  visible area is handed on once the toolkit has finished laying out, not
  from inside the layout: in GTK a resize asked for during the layout pass is
  marked and never carried out, so a fit there left the canvas at its old
  size, overhanging the view, and every zoom after it did nothing until the
  window itself was resized. Moving the Properties panel's divider did it, and
  showing the rulers.
  - **Fit Label** — the smaller of the two ratios, so the whole label is
    visible. This is the default, for a new document and after a load.
  - **Fit Width** — the label fills the width and a taller label scrolls.
  - **A pinned zoom** — one of a fixed ladder of steps from 5% to 800%. Zoom In
    and Zoom Out move to the next step above or below *the current scale*, so
    zooming in from a fitted 62% lands on 67% rather than jumping back to
    wherever the last step was.
- **The canvas widget is exactly the label at the current scale**, and the label
  is drawn from its origin. That is what gives the scroll area something to
  scroll, what lets the container centre a canvas smaller than the view, and
  what keeps every hit-test free of a pan offset. A canvas that is not resized
  with the scale clips the part of the label that falls outside it, with no
  scrollbar to reach it.
- **Zooming about the pointer**: Ctrl with the wheel steps the zoom and moves
  the scroll offsets so the dot that was under the pointer is still under it.
  A plain wheel scrolls.
- White background; the label boundary is a light grey dashed rectangle.
- **The grid**, shown by View ▸ Show Grid (§6.3) and hidden until it is, is
  drawn over the white and over any `^IL` image, and under every element,
  inside the label only. Its lines are one pixel wide at every zoom, in a
  translucent pale blue: a grey hairline across the label would read as a
  printed rule. Its spacing is set in Grid Settings (§7.3), in inches,
  millimetres or dots; a physical spacing follows the label's resolution, as
  the label size does. Line *k* is at *k* spacings rounded to the nearest dot,
  never at *k* times a rounded spacing: 1 mm is 7.99 dots at 203 dpi, and
  rounding the spacing first would put the last line of a 25 inch label five
  dots short. Counting from the label's top and left edges, every *n*th line is
  a major line, drawn darker. Lines that would be closer than 5 screen pixels
  are left out — the minor ones first, then the major ones as well — so
  zooming out thins the grid to its major lines and then to nothing, never to
  a grey wash. The grid is a view, like the zoom: it is never in a preview or
  on a printed label, and nothing written changes with it.
- Elements are drawn in list order, bottom first.
- An element with `print_enabled` false is drawn at 35% opacity — visible and
  fully editable, but marked as not printing.
- Text and frame elements are drawn with a translucent background and a thin
  outline (blue when selected, lighter otherwise) so nothing beneath them is
  hidden.
- Images are drawn as the dithered bitmap with **white treated as
  transparent**, so elements underneath remain visible, exactly as they will
  still print.
- **A barcode whose symbol cannot be built** is drawn as a placeholder: the
  symbol's area pale red, crossed corner to corner in red (§18). Resting the
  pointer on it shows why in a tooltip, in the same words as the Properties
  panel (§7.1). Nothing else on the canvas has a tooltip.

### Selection and manipulation

- **Left click** selects the topmost element containing the point, or clears the
  selection.
- **Shift-click** adds the element under the pointer — its whole group, if it
  is in one — to the selection, or takes it out again if it is already in. A
  plain click on an element that is already selected keeps the whole
  selection, so a group can be picked up by any of its members; a click on
  empty canvas, or Deselect All (§6.2), is what reduces a group back to
  nothing.
- **Ctrl-click** is a *direct pick*: exactly the element under the pointer,
  even one inside a group, and nothing else. It narrows a selected group down
  to that one member. It is a pick, not a toggle, so it starts a drag like a
  plain click does — which is how a member is moved on its own without
  ungrouping. **Ctrl+Shift-click** adds or removes exactly that element.
- **Dragging on empty canvas** draws a rubber band, and everything its rectangle
  **overlaps** is selected when the button comes up — overlapping, not
  containing, so an element running to the edge of the label can still be caught.
  Holding Shift adds the catch to the selection instead of replacing it;
  holding Ctrl takes the catch exactly, without widening a member to its group.
  A band changes only the selection, never the document, so it is not undoable.
- The selection is **ordered by when each element was picked**. Its last member
  is the *primary*: the one that carries the resize handles when it is the only
  element selected, and the one the z-order commands move.
- **Drag** moves the selection. A single element is clamped so it stays inside
  the label: `0 ≤ x ≤ label_width − width`, likewise for y. A group moves by one
  shared delta, clamped against the group's own bounding box — clamping each
  element separately would let the ones still inside carry on while the one
  against the edge stopped, and the group would come apart. A field that
  follows the one before it (§8.3) stays where it is dropped when it is
  dragged on its own, and is written with the coordinates the drag moved;
  dragged together with the field it follows, it goes on following. A nudge,
  an align, a resize that moves its corner and a label shrunk under it are
  moves of their own the same way.
- **A move is measured from the press**, as a resize is (below): each motion
  puts the selection where the whole drag so far takes it, rather than adding
  the latest step to wherever the last one left it. A drag pushed past the
  label's edge and brought back therefore keeps the point it grabbed under the
  pointer, instead of setting off again from the edge; and a snap, which
  rounds, rounds the whole drag rather than rounding each small step away.
- **Snap to Grid** (§6.3) puts what the pointer moves on the grid, whether the
  grid is shown or not. A move takes the top-left corner of the selection's
  box - a group's joint box, so the group keeps its shape - to the nearest line
  on each axis. A resize takes the edge or edges its handle moves, a corner
  handle both of its edges, and leaves the others alone. A box that snaps back
  to what it will print (text, a barcode, a circle, a graphic symbol) is then
  sized by its own rules below, so its dragged edge can come to rest off the
  grid while the edge the drag left alone stays put; a frame, an ellipse, a
  diagonal line, an image and a group's handles land exactly. A tie between
  two lines goes to the higher. The clamp to the label comes after the snap,
  so an element pushed against an edge that is not on a line stays against the
  edge.
  - **Alt**, held once a drag is under way, turns snapping off for as long as
    it is held - to the grid and to elements alike, guides included. A key for the middle of a drag, not the start: window
    managers often take Alt with a button press for themselves. While a drag
    is live, a press and release of Alt belong to the drag, never to the menu
    bar's keyboard navigation, which in Qt would otherwise take the focus and
    the Alt release with it.
  - **Shift**, held once a drag is under way, keeps a move on whichever axis
    the pointer has gone further along; the other axis stays exactly where it
    was pressed rather than snapping to a line of its own. Shift at the press
    is a shift-click, which adds to the selection and starts no drag, so the
    two never meet. A resize ignores it.
  - Pressing or letting go of either key redoes the drag at once, without
    waiting for the pointer to move.
  - **Only the pointer snaps.** Arrow-key nudges, a typed X or Y, Align and a
    paste go exactly where they are told, and the arrows - a dot, or ten with
    Shift - are how something is placed off the grid while snapping is on.
- **Snap to Elements** (§6.3) lines what the pointer moves up with what is
  already on the label: the left edge, centre and right edge, and the top,
  middle and bottom, of every element not being dragged - each member of a
  group on its own - and of the label itself. A move tries every edge and
  centre of its box; a resize only the edge or edges its handle moves. On each
  axis, the nearest pair within **6 screen pixels** - `6 / scale` dots, so the
  reach looks the same at every zoom - is put together, a centre onto an edge
  as nearly as whole dots allow, which is within half a dot. Within reach it
  wins over the grid; an axis with nothing in reach goes to the grid, if Snap
  to Grid is on. Nothing being dragged is a target, so a group's members never
  line up with each other. Alt, Shift and the redo on a key change work as
  they do for the grid, and a locked axis snaps to nothing.
- **Guides** show what has lined up, while a drag with Snap to Elements on
  lasts: magenta lines one pixel wide, drawn over everything else and gone
  when the button comes up. They are read from where the box came to rest -
  after the clamp to the label, and after a text, a barcode, a circle or a
  symbol has taken the size it prints at - so a guide never claims a match
  the printed size did not keep. Each runs along the shared coordinate across
  the dragged box and every box on that line, or the whole label where the
  label's own edge or centre is one of them. A resize looks only at the edges
  its handle moved.
- **Arrow keys nudge** the selection: one dot, the finest step a printer can
  place, or ten with **Shift** — the 10× most drawing programs use, fixed in
  dots at every resolution. A nudge is a move like a drag: one shared delta,
  clamped against the selection's joint box, so a group against the edge
  stays put rather than coming apart. The keys belong to the canvas only while
  it has the keyboard focus, which a click on it gives, so an arrow still moves
  the cursor in an entry. With Ctrl or Alt held the key is left to the scroll
  area. With nothing selected Qt's scroll area scrolls on a plain arrow, while
  GTK's canvas keeps the key and does nothing with it: let go, GTK would move
  the focus on to the next button, and the arrow after a Select All would walk
  the toolbar instead of nudging. A press is **one undo entry however long it
  is held** — reported when the key comes up, or first if a click, an undo or
  the focus leaving comes before that — since an arrow repeating thirty times
  a second would otherwise push the whole undo history out in two seconds. A
  press that moved nothing is no entry at all.
- **Eight resize handles** on the *resize target* — four corners, four edge
  midpoints — drawn as small filled squares, once, after every element, so
  nothing drawn above the target covers them. The target is the one selected
  element when exactly one is selected, or the selected **group** when the
  selection is exactly every member of some group at any depth — a nest picked
  by a click resizes as its outer group, every member of an inner pair picked
  directly resizes the pair — and its handles sit on the members' joint box. A
  loose multi-selection, or a partial pick of a group, gets none: there is no
  single box to resize, and a handle on each member would offer a drag with
  nowhere to go. A handle is **8 screen pixels**, drawn and hit-tested at
  `8 / scale` dots, so it is the same size to the pointer at every zoom. A handle
  is hit if the pointer is within that of its centre, and where two are in reach
  the **nearer one wins**. That radius is wider than the drawn square on purpose,
  so zoomed out the handles of a short element overlap — and a text element is
  short by nature, its height being its font height. Answering with the first
  handle in order would then hand back one the pointer is further from, and the
  user who grabbed the bottom edge would watch the side move. While hovering one,
  the pointer changes to the matching directional resize cursor (`nw-resize`,
  `n-resize`, `ne-resize`, `w-resize`, `e-resize`, `sw-resize`, `s-resize`,
  `se-resize`).
- **A resize is measured from the press**, not from the previous motion event.
  The rules below do not store the rectangle they are given: they read a font
  width, a line count or a module width out of it and snap the box back to what
  that will print. Against the previous event that snap eats the drag — every
  motion smaller than one unit of the derived property is computed, snapped away
  and forgotten, so a slow drag moves nothing while a fast one jumps. Against the
  press the same snap is harmless, because the next event starts from the box the
  drag began with. A move is the opposite: it has nothing to snap back to and
  carries on from wherever the pointer is now.
- **A box that snaps back grows from the edge the drag left alone.** The derived
  size is rarely the dragged one, so a top or left handle anchors the opposite
  edge of the box as it was at the press. Growing from the dragged corner instead
  walks the element up or along the label, a step per motion event.
- Resizing enforces a **minimum of 20 dots on each side the handle moves** -
  or the side's size at the press, where that was already less - and none on a
  side it leaves alone. So the end handle of a 3 dot rule leaves it 3 dots
  thick, and its bottom handle grows it from 3 rather than jumping to 20; a
  side under 20 is a typed value, never a dragged one. It then clamps the
  element to the label bounds — origin first, then the size against the room
  left beyond it, so a box dragged larger than the label is cut down rather
  than pushed off the left edge — and then applies per-type rules:
  - frame: thickness clamped to `min(width, height) / 2`, rounded up
  - circle: the box is taken as a request for one diameter. A side handle
    means its own axis - the width for the left and right handles, the height
    for the top and bottom - and a corner handle the smaller of the two, which
    keeps the circle inside the box the pointer drew, as a matrix symbology's
    one magnification does. Held to the label's shorter side, then the box
    snaps to the circle and grows from the edge the drag left alone; the
    thickness is clamped to the radius
  - ellipse: thickness clamped to `min(width, height) / 2`, rounded up, as a
    frame's is
  - diagonal line: thickness clamped to the width
  - graphic symbol: the stack and the run, divided among the cells and their
    gaps, each take the largest whole magnification of the 24 dot cell that
    fits, written as `font_height` and `font_width` - transposed at a quarter
    turn - and the box snaps to the cells (§3.3)
  - stored graphic (`^XG`/`^IM`, §11): once this session has the graphic, its
    box is the graphic's own size in dots times the magnification, so a drag
    of an `^XG` asks for a magnification on each axis - the nearest whole one,
    1 to 10 - and the box snaps to what that prints; an `^IM`, which has no
    magnification, offers no handles, as a MaxiCode offers none. Until the
    session has the graphic nothing says how big it is, and its box is a
    placeholder the handles size freely
  - text: `font_height` is set to the new height, `font_width` is solved so the
    text prints at the new width, and the box is then snapped to that printed
    width — the outline the user drags is the outline that prints. At a quarter
    turn the box is transposed, so the font height comes from the side across the
    text and the font width is solved along it, exactly as a rotated barcode
    takes its module width from its run. A ratio-locked text (§3.3) keeps its
    shape instead: a handle that moves the side across the text - top,
    bottom or a corner, turned with the text - sets the font height, and a
    side handle, which moves only the run, sets the height whose own width
    prints the text at the new run - the nearest magnification, in a bitmap
    font. A wrapped one scales by that one factor, so its lines break where
    they did
- **Resizing a group scales its members.** The handle's untouched corner or
  edge is the anchor; a corner scales both axes, a side handle one, each freely
  — as a single element resizes, and as ZPL's independent font height and width
  allow. The moving edge may go as far as the room its fixed edge leaves, so the
  anchor never has to move, and the joint box is held to the same **20 dot
  minimum** on each side the handle moves. Every member is put back to how it was at the press and scaled
  from there, about the anchor, by the same rule a change of print resolution
  applies (§11) with one factor per axis: positions and boxes outright; a text
  element's font height by the factor across its lines and its font width by
  the one along them, a barcode's bar height and module width likewise, and a
  graphic symbol's `h` and `w` likewise, the three
  swapping axes at a quarter turn, and their boxes then coming back from the
  metrics; a block's wrap width and indent along, its line spacing across, its
  line count kept — a scale is a scale, not a re-wrap; a frame's thickness by
  the smaller factor, then held under half its shorter side; a circle's
  diameter and thickness both by the smaller factor, since one size cannot take
  two; an ellipse's thickness by the smaller factor, then held under half its
  shorter side, as a frame's is; a diagonal line's thickness by the factor
  across, since it is a run
  along each row, then held under its width; a stored graphic's `^XG`
  magnifications by their factors, rounded, 1 to 10, and its box back from
  them, while an `^IM` is moved without resizing and a placeholder's box
  scales as any box does; an image's box,
  its bitmap re-dithering at the new size on the next paint. Members have no
  minimum of their own — a group holding a 12-dot text still shrinks — only a
  floor of one dot on every size. Because the members snap to what will print,
  their joint box drifts a little from the one dragged, so the group is shifted
  back to put the anchored edge where the press had it, then held inside the
  label as one, the way a drag is.
- **Double click** (same element, within 500 ms) shows the Properties panel
  (§7.1) on the selection the first click made — brought back if it was closed
  or floating out of sight. A modified click is a selection gesture and never a
  double click.
- **Right click** selects the element under the pointer and opens a context menu
  (§6.6). If that element is part of a group the rest of the group is kept, and
  the element becomes the primary — so the z-order commands in the menu act on
  the element that was actually pointed at.
- **Delete** removes every selected element, not only the primary. A group left
  with one member by it is no group and is dissolved.
- **A grouped element is never selected on its own except by a direct pick.**
  Every other way into the selection widens a pick of one member to its whole
  outermost group: a plain click on a member selects the group with that member
  as the primary; a shift-click on a member adds the whole group, again with
  that member primary, or drops the whole group if it was selected; a rubber
  band that overlaps one member catches the group; and assigning a single
  element programmatically selects its group. Dragging, Delete and Align then
  treat the group as one because the selection *is* the group. The widening is
  done in the model, not the canvas — the canvases only say which keys were
  down — so the two frontends cannot disagree about it.
- **A directly picked element behaves as a loose one** for as long as it is
  selected: handles, resize, drag, Delete and Align act on it alone (Align
  treats it as a unit of its own beside whatever else is selected), and its
  editor opens as ever. Its group is still seen by the z-order commands, which
  move the whole top-level group it is in (§6.2), and by Group and Ungroup
  (§6.2). A plain click on it keeps the pick; a plain click on another member
  of its group selects the whole group again.
- **A selected group is outlined**: a dashed rectangle outside the members'
  joint bounding box, in the rubber band's blue with a longer dash (8 on, 4
  off) so the two never read as one — and so is each group nested inside it.
  The innermost outline drawn sits 2 dots outside its members, and each level
  enclosing it sits 2 dots further out again, so a nested box is always inside
  its parent's. A group only some of whose members are selected has no outline
  (a box around the picked ones would say the group is those), and neither has
  a group of one. Each member keeps its own selection rectangle; the handles,
  when the selection is a whole group, sit on the members' joint box with the
  outline 2 dots outside them.
- **A plain click on a member selects its group, and the Properties panel
  shows the group** — the rows its members share (§7.2). Ctrl-click a member to
  edit that member alone. **Print This Element** in the right-click menu on a
  member toggles that member alone: the menu names the one element pointed at.

---

## 6. Commands

### 6.1 File

| Command | Behaviour |
|---|---|
| **New** | Prompts about unsaved changes (§6.7), then a blank label of the remembered size (§13) at the printer's resolution. Clears the elements, the undo history and the current file, and resets the status to `Ready`. |
| **Open…** | Prompts about unsaved changes (§6.7), then a file chooser filtered to `*.zpl`. The chooser previews the selected `.zpl` by rendering it to an image, scaled to at most 300 px wide. Opening replaces the whole document and resets the undo history. |
| **Open Recent ▸** | The last 10 files opened or saved, newest first, numbered `1`–`9` then `0` as mnemonics. An entry reads as the file's name, plus its folder (home shown as `~`) when another entry has the same name; its tooltip is the full path. Opening or saving a file already listed moves it to the top. Choosing an entry whose file is gone takes it off the list and says so, *before* any prompt about unsaved changes; otherwise it prompts (§6.7) and opens like Open…. **Clear List**, under a separator, empties it. Greyed out while the list is empty. The list is kept in settings.ini (§13), not the desktop's recent files: those age out (after a week on some desktops) and include every `.zpl` any file chooser picked, firmware images among them. |
| **Save** | Writes to the current path, or behaves as Save As if there is none. |
| **Save as…** | File chooser, default name `untitled.zpl`. A name typed with no extension gets `.zpl`; one that already has an extension is left alone. Confirms before overwriting an existing file, and declining returns to the chooser. Adopts the chosen path as the current file. |
| **Print…** | Opens the Print window (§7.3): the label's print settings, under a line naming the printer. Its Print button prints (§9). |
| **Quick Print** | Prints at once with the settings already in force, without the window (§9). |
| **Choose Printer…** | Opens Choose Printer (§7.3): the printer every print and every printer window uses, network or USB, kept as the default only when asked (§9, §13). |
| **Upload Template to Printer ▸ To Flash (E:)… / To RAM (R:)…** | Asks for a name (1–16 letters and digits, shown upper-case; offered from the document's `^DF`, else the file's name, else `TEMPLATE`), then sends the design to the printer with `^DF<device>:<NAME>.ZPL` in place of any `^DF` it had. The printer stores the format and prints nothing; recall it with `^XF`. Flash survives power-off, RAM does not. Refused for an empty document. Runs behind the busy row, and is withheld while another request is out, like Print. |
| **Quit** | Prompts about unsaved changes (§6.7). |

**The menu is in four groups**, separated in this order: start a document
(New, Open, Open Recent), persist it (Save, Save as), print it (Print…, Quick Print, Upload Template),
leave. A port that runs them together is the thing this grouping exists to
avoid.

Saving refuses an empty document ("No content to save" — a document whose ZPL
is empty or just `^XA` / `^XZ`). Save clears the modified flag; a failed save
must report the real error and leave the flag set.

### 6.2 Edit

Undo, Redo, then Cut / Copy / Paste / Duplicate / Delete, then Select All /
Deselect All / Invert Selection, then Group / Ungroup / Remove from Group, then
Bring to Front / Bring Forward / Send Backward / Send to Back, then an
**Align** submenu, then **Properties**. Cut, Copy, Duplicate, Delete, the four
z-order items and Properties are
disabled when nothing is selected; Paste is disabled when the clipboard holds
no text; the raise pair is disabled when the selection is already on top and
the lower pair when it is already at the bottom. Sensitivity is re-evaluated
each time the menu opens, and **released when it closes**: a greyed-out item
also swallows its shortcut, and the selection goes on changing while the menu
is shut, so a menu last opened with nothing selected would otherwise leave
Ctrl+C dead on whatever is picked next. Every command does nothing when there
is nothing for it to do (§14), which is all a shortcut needs.

**Copy** (Ctrl+C) puts the selection on the system clipboard as ZPL (§8.4) and
changes nothing in the document. **Cut** (Ctrl+X) is Copy then Delete, and is
one undo entry. **Paste** (Ctrl+V) adds the elements the clipboard's ZPL
describes on top of the z-order and makes them the selection — ZPL from
anywhere, not only a copy made here, since the clipboard is read with the
parser Open uses. **Duplicate** copies the selection in place without going
through the clipboard; it has no shortcut and no mnemonic, and is reached by a
click, here or in the right-click menu (§6.6). Paste and Duplicate are one undo entry
each; a paste that finds nothing to build records none and says "Nothing to
paste".

What is copied is what the outline says is selected (§5): a group every member
of which is selected comes along as a group, nested groups inside it too, and
a group only partly selected — the group around a directly picked member, or
two of a group's three members picked directly — does not. A copy is **never
a member of the group it was copied from**: every group it arrives in gets an
id of its own, so a group pasted twice is two groups, and a directly picked
member duplicated comes out loose.

**Where the copies land.** Where they were copied from, unless that spot is
taken: while any copy would land exactly on an element already there — same
type, same box — the whole set steps a tenth of an inch down and to the right
(20 dots at 203 dpi, 30 at 300, 60 at 600), and steps again. So a cut pasted
back lands where it was, a paste into another label of the same stock lands in
the same place, a paste of something still on the label lands beside it and
each paste after that beside the last; Duplicate starts one step out. The set
moves as one box, held inside the label the way a drag holds a group (§5), and
stops stepping once the edge holds it; only a member still hanging over the
edge after that — a copy from a larger label — is cut down, as a label shrunk
under it would cut it. A copy of a field that follows the one before it (§8.3)
is placed where it was shown and written with its coordinates: it lands after
fields it never followed.

**Select All** (Ctrl+A) selects every element, whole groups included, with the
topmost element as the primary; it is enabled while anything is left
unselected. **Deselect All** (Ctrl+Shift+A) clears the selection, and is
enabled while there is one. **Invert Selection** selects exactly what was not
selected — widened to whole groups, so a member picked directly (§5) comes
back with the rest of its group — and is enabled whenever there are elements;
inverting everything leaves nothing, inverting nothing selects everything. All
three change the selection and never the document, so none records an undo
entry (§12), and a shortcut that arrives with nothing to do does nothing.

**Group** (Ctrl+G) wraps the selection in a new group. It is enabled when the
selection holds two or more *units* — a unit being a loose element or a whole
top-level group — so two loose elements, a group plus a loose element, or two
groups can be grouped, and exactly one group on its own cannot. Every member
gets a fresh id put in front of its path, which is how a group inside the
selection is **nested** in the new one rather than folded into it. Whole
top-level groups go in, even where the selection holds only a directly picked
member of one (§5): a group cannot be split by grouping, and afterwards the
selection is the whole new group. Grouping also makes the members **one
contiguous run in the z-order**, keeping their order among themselves — so a
group already among them keeps its own run — and placing the run where the
topmost member was, so the group stays above everything that member was above.
**Ungroup** (Ctrl+Shift+G) dissolves the outermost group of every selected
element — for every member of that group, not only the selected ones — so
groups nested inside it become groups of their own, which another Ungroup
peels in turn. It is enabled when any selected element is grouped; the
selection is left as it was. Both are document changes and undoable.

**Remove from Group** takes the selected *unit* out of the group around it,
one level up. The unit is what the outline says is selected (§5): an element
picked directly on its own, or a whole group every member of which is picked —
so a directly picked member leaves its innermost group, and a nested pair
picked entirely leaves the group around it, keeping its own id. Walking each
selected element's path from the outside in, the first group wholly inside the
selection is that unit; none means the element is; one at the very top means
the whole top-level group is selected and there is nothing to lift it out of.
The command is enabled when some selected element is grouped and its whole
top-level group is not inside the selection — so a plain click on a group
lights Ungroup and never this, and a Ctrl-click lights this. What is lifted
lands just above the last member it leaves behind in the z-order, so every
group's run stays one run and the lifted element stays on top of what it left,
where it was; several are lifted from the top down so they keep their order
among themselves. A group left with one member is no group and is dissolved.
The selection is left as it was; one undo entry; no keyboard shortcut, since it
is reached after a Ctrl-click, which the context menu (§6.6) is already under.

The z-order commands move the **unit holding the primary** element: the primary
alone, or its whole group as one run. Not the rest of a loose multi-selection —
what "bring forward" should mean for three elements at different depths is a
question of its own, and answering it badly is worse than leaving it. A group is
different: it has one depth by construction. Stepping past a neighbouring group
steps past all of it, so that group's run survives too. The raise and lower
pairs are enabled from the units, not from the primary's own index: a group
whose run is at the top cannot go higher even when the primary is not the last
element in the list. Changing the depth of anything rebuilds the list from its
units, which also mends a group whose members a hand-edited file left
scattered.

**Align** holds six commands, in this order: Align Left, Centre Horizontally,
Align Right, Align Top, Centre Vertically, Align Bottom. Each moves one axis and
leaves the other alone, and all six are disabled when nothing is selected.

| Selection | What it lines up against |
|---|---|
| Two or more units | The selection's own bounding box — Align Left takes every unit to the leftmost x in the selection, Centre Horizontally puts every unit's centre on the selection's centre |
| Exactly one unit | The label, which is the only other thing there is to line it up with — Align Left is `x = 0`, Centre Horizontally is `(label_width − width) / 2`, Align Right is `label_width − width` |

What is lined up is each **unit** — a loose element, or a whole group moved as
one rigid box by one shared delta — so aligning left does not stack a group's
members at the same x and undo the very arrangement grouping was meant to keep.
A group selected on its own is one unit and lines up against the label.

**Properties** (Alt+Enter) shows the Properties panel (§7.1) on the selection,
with the focus in its first row: what brings a closed or floating panel back.
With nothing selected it does nothing. It is the same command as the
right-click menu's (§6.6) and does what a double click does.

Results are clamped into the label the way a drag is, so a unit larger than the
label lands against the edge rather than at a negative coordinate. An align
that moves nothing records no undo entry. Nothing else about an element changes:
a field placed by `^FT` is written back as `^FT` at its new position, and a
rotated element aligns by its footprint, which is axis-aligned at every quarter
turn (§3.2).

The align commands have **no keyboard shortcuts**: six more window-wide bindings
would be six more keys taken away from the canvas (§14).

### 6.3 View

Zoom In, Zoom Out, then Fit Label, Fit Width, Actual Size — separated into
those two groups. §5 describes what each does to the scale. Then, as a group
of their own, **Rulers** (Ctrl+R), a check item that shows and hides the
rulers (§4), **Show Grid** (Ctrl+'), a check item that shows and hides the
grid (§5), and **Grid Settings…**, its spacing (§7.3). Then **Snap to Grid**
(Ctrl+Shift+'), a check item that puts what the pointer drags, and what the
palette adds, on the grid (§5, §6.5), and **Snap to Elements**, a check item
with no shortcut that lines what the pointer drags up with the other
elements and the label, and shows guides while it does (§5). All five are
remembered the moment they change (§13). Then **Properties Panel**, a check item that
shows and hides the Properties panel (§7.1), docked or floating, and is kept
ticked to match it however it was shown or closed.

### 6.4 Settings

| Command | Behaviour |
|---|---|
| **Label Size** | §7 |

The printer is chosen under File (§6.1), not here: Choose Printer is one
window for the printer in use and the default, so there is no separate
Default Printer.

### 6.5 Tool palette

`+ Text`, `+ Frame`, `+ Circle`, `+ Ellipse`, `+ Diagonal`, `+ Barcode` add an
element with the defaults from §3.3.
`+ Image` opens a file chooser (JPEG, PNG or PDF) first, refuses a file it
can't draw with a message saying why, and for some PDFs opens the Crop window
after it (§3.3). Each new element is placed at a
staggered offset so successive additions do not stack exactly, and becomes the
selection. There is no Delete button: Delete is in the Edit menu, on the Delete
key, and in the element's right-click menu (§6.6).

Every palette button except `+ Symbol ▾` can also be dragged onto the canvas.
The element is then centred on the point where it is let go, rather than put at
the staggered offset, and is brought fully onto the label the same way: a drop
near an edge lands against that edge at full size. A dropped `+ Image` opens its
file chooser once the drag has ended, and the image lands at the drop point. A
drop is one undo entry, like a click.

**With Snap to Grid on** (§5) a new element's top-left corner goes to the
nearest grid line - a dropped one after it is centred on the point, a clicked
one one grid space further down and right for every element already on the
label. That grid space replaces the stagger: a 10-dot step on a 20-dot grid
would round two clicks in a row onto the same line, which is the stack the
stagger is there to prevent. Bringing the element onto the label comes last,
so one that would overhang an edge still lands against it.

While the drag is under way, the pointer carries the element itself. It is built
by the same code the drop will run, drawn as the canvas draws it at the current
zoom, and held at its centre, so the element lands on the pixels it was dragged
as - unless a drop near an edge pushes it back onto the label. `+ Image` carries
the button's own picture instead, because it has no file until the drop asks
for one. The drag carries only the element's kind, under a private type
(`application/x-linuxzpl-element`) that is offered to this application's own
widgets and nothing else. `+ Symbol ▾` stays click-only, because dragging out
of an open popup menu is unreliable in GTK3.

`Align ▾` opens the same six commands the Edit menu holds, under the same enable
rules, re-evaluated as the popup opens — the popup can be reached without the
Edit menu ever having been shown. One button rather than six: the header bar is
text-labelled, and the icon theme has no object-align icons to label six with.

`+ Symbol ▾` opens the five `^GS` symbols of §3.3 - Registered trademark,
Copyright, Trademark, UL approval and CSA approval - and adds the one chosen,
with the other defaults of §3.3, like any other `+` button. One button rather
than five, for the same reason as `Align ▾`. Each item shows the symbol it adds
beside its name, drawn by the raster the canvas uses, since the UL and CSA
marks have no character of their own to name them with. Both frontends build
the list from the one table in the core, so neither can offer a symbol the
other does not.

### 6.6 Element context menu (right click)

- **Print This Element** — a checkbox, default on. Unticking keeps the element
  in the design and in the saved file but leaves it off the printed label. This
  is how a user suppresses an element that would otherwise print through an
  image covering it.
- **Cut / Copy / Duplicate**, exactly as the Edit menu's (§6.2), on the
  selection the right click left - the whole group, when the element is in one.
  Paste is not here: this menu opens on an element, and a paste lands where
  its copy was, not where the pointer is.
- **Delete**, as the Edit menu's, on the same selection, as one undo entry.
- **Group / Ungroup / Remove from Group**, under the same rules as in the Edit
  menu (§6.2).
- **Bring to Front / Bring Forward / Send Backward / Send to Back**, disabled at
  the ends of the z-order — of the units, so a group at the top offers neither
  raise even when the member right-clicked is not the last element (§6.2).
- **Properties**, as the Edit menu's (§6.2): the Properties panel, on the
  selection the right click made — the whole group, when the element is in
  one.

### 6.7 The unsaved-changes prompt

Shown when loading a file or quitting with unsaved changes. Three choices:

| Choice | Result |
|---|---|
| Save (default) | Save, then continue **only if a file was actually written** — a cancelled or failed save aborts the operation |
| Discard Changes | Continue, losing the changes |
| Cancel (also Escape / closing the dialog) | Abort; the document is untouched |

Loading a file must clear the modified flag, including any flag set as a side
effect of building elements while parsing.

### 6.8 Help

The last menu in the bar. **Contents** (F1) opens LinuxZPL's help at its
contents, wherever the focus is. F1 is the same command but for one place,
the Properties panel (below).

Each window has a **Help** button of its own that opens the page about that
window, at the section about it, and F1 inside the window does the same. The
button sits where the toolkit puts Help, at the start of the button row, and
is never one of the window's answers: pressing it leaves the window open and
its question unanswered. Which page each window opens is one table,
`helpdocs.WINDOW_HELP`, that both frontends read and the tests hold them to:

| Window | Opens (page#section) |
|---|---|
| Label Settings | `resolution#label-size` |
| Grid Settings | `view#grid` |
| Choose Printer | `printing#choose-printer` |
| Print | `printing#print-window` |
| Local Fonts | `fonts#which` |
| Printer Fonts | `fonts#manager` |
| Upload Font To | `fonts#memory` |
| Printer Graphics | `stored-graphics#store` |
| Store Graphic As | `stored-graphics#store` |
| Printer Objects | `stored-graphics#objects` |
| Store Object As | `stored-graphics#objects` |
| Upload Template | `templates#upload` |
| Printer Console | `printer-status#console` |
| Printer Status | `printer-status#status` |
| Firmware Update (§10.8) | `firmware-update` |
| The resolution question (Rescale / Keep Dots, §11) | `resolution#rescale` |
| The missing-fonts question (Upload & Print, §10.3) | `fonts#check` |

The two questions are message boxes. A message box closes on any of its
buttons, so their Help is cut loose from the box and only opens the page:
the question stays up and the answer given afterwards is the one returned.

The Properties panel (§7.1) has a **Help** button of its own, beside its
title, that opens the page about what it shows: the selected element's kind
- the text page, at its section for a clock, serial or numbered field; the
barcode page; the stored graphics page at using one - or, with nothing or
more than one element selected, the panel's own page
(`helpdocs.element_topic`). F1 with the focus in the panel, docked or
floating, does the same; F1 anywhere else in the main window opens the
contents. Help > Contents chosen from the menu opens the contents even with
the focus in the panel: the key is caught before it reaches the menu item's
shortcut (Qt's shortcut override, GTK's window key handler), so only F1
follows the focus.

A window whose question was a stock one-line prompt is a small window of its
own instead, so it can hold the button: Upload Template's name is asked for
in a window titled Upload Template, with **Name in E:** (or R:), **Upload**
and **Cancel**, and a name the printer won't take is asked for again with
the reason above the field.

The help is Mallard pages in `help/C/`, read where they are, so it works
straight from the unpacked zip with nothing installed. It opens in a viewer
of its own wherever one can be started, and the designer does not wait for
it:

1. **Yelp**, given the folder for the contents and a page's file for a
   topic. Either way it reads the folder as one document, so a page's links
   and its trail back to the contents work. A topic naming a section, as
   `fonts#manager` does, is given as the page's file with that fragment, and
   Yelp opens scrolled to the section.
2. **LinuxZPL's own viewer** (below), in the toolkit the designer runs in,
   at the topic and its section.
3. **The same viewer inside the designer,** when neither could be started
   or both failed at once - as where AppArmor forbids starting any program.
   It is one window, which later topics go to; closing it hides it, and it
   goes when the designer does. It stays usable while a modal window is up:
   in Qt it makes itself the transient of the modal window open (on opening,
   and whenever Qt blocks it), which Qt lets past, though never of one of
   its own windows such as Print's message; in GTK it has a window group of
   its own, outside the modal window's grab. Once the help has come to it,
   it stays there for the rest of the session. If it cannot be opened
   either, a message says why, that neither viewer could be started, to
   install Yelp, and where the pages are.

Yelp comes with GNOME, Cinnamon and MATE, not with KDE or a minimal install,
hence the viewer of LinuxZPL's own. A viewer that cannot show the help
usually says so at once by exiting with an error, so the one started is
watched for its first five seconds, and an error hands over to the next way
down the list. A program that cannot be started at all - its start refused
- hands over at once. The pages, the list, the watching and the messages
are shared (`zplcore/helpdocs.py`); a frontend only runs the timer, opens
the window inside itself, and shows a message.

#### The built-in viewer

A window made to look and work like Yelp 42, for a system without Yelp. Each
page is the same Mallard, read by the same reader as the PDFs below
(`zplcore/helpview.py` turns it into runs and blocks; `qtui/helpviewer.py`
draws them into a `QTextDocument` through a `QTextCursor`, and
`gtkui/helpviewer.py` into a `Gtk.TextBuffer` with tags - no HTML in
either). A page using Mallard the reader does not know is refused rather
than shown with words missing, and the test suite opens every shipped page
in both.

- **Its own program.** `linuxzpl.py --qt|--gtk --show-help TOPIC`, started
  as Yelp is: almost every Help button sits in a modal window, which blocks
  every other window of the program that opened it, and the help stays open
  after the designer closes. While it runs, a later topic is written to its
  standard input, one to a line, and it goes there and comes to the front,
  so there is one help window, as there is one Yelp window. At the end of
  its input it stops listening and stays open. Where no program may be
  started, the same window opens inside the designer instead (3 above).
- **The look.** Yelp's header bar: Back and Forward at the left, the page's
  title over "LinuxZPL Help", Search and the menu at the right. A topic
  opens with its trail back to the contents in a grey band; the title and
  section headings are grey, each section heading over a rule; topic links
  are blue over a grey description; `<gui>` words are grey and keys are
  keycaps; steps sit beside a yellow bar, notes in a grey box behind the
  desktop theme's information, warning or error icon (its label where the
  theme has none); a table has a shaded heading row; and a topic ends,
  under a blue rule, with **More Information** - the sections of the
  contents that list it - and **See Also**, each link followed by a dash and
  its description. Colours and sizes are measured from Yelp's own pages.
- **Commands,** one table (`helpview.COMMANDS`) both viewers read, which the
  conformance suite compares:

  | Command | Keys | Where |
  |---|---|---|
  | Back, Forward | Alt+Left, Alt+Right | header; each place keeps where it was scrolled |
  | Search | Ctrl+S | header: a search bar, its results a page of their own |
  | Find… | Ctrl+F | menu: a bar below the page, every match marked, Previous/Next, "n of m" |
  | Print… | Ctrl+P | menu: the page's PDF in a PDF viewer, to print from there |
  | Larger Text, Smaller Text | Ctrl++ (or Ctrl+=), Ctrl+- | menu: 70 % to 200 %, kept in settings.ini `[help] text_size` |
  | Contents | Alt+Home | menu |
  | Help | F1 | menu: the viewer's own page |
  | Close | Ctrl+W | menu |

- **Search** finds the pages holding every word, in any letter case: those
  with every word in the title first, then in the title and description,
  then in a section's title, then in its text, a page found by a section
  linked at that section.
- **Print** opens the page's PDF, which is also how the help prints: every
  page is its own PDF, named for the page's id, opened with `xdg-open` - so
  in whatever the desktop opens PDFs with - or, without it, in the first of
  evince, okular, atril, xreader, qpdfview, zathura and mupdf on the PATH,
  at its top. A link to another page opens that page's PDF beside it, and a
  page's sections are the PDF viewer's outline. The PDFs are made from the
  Mallard pages (`zplcore/helppdf.py`, with reportlab), set in DejaVu Sans
  when it is installed and the PDF base fonts when not, into the user cache
  (`$XDG_CACHE_HOME/linuxzpl/help/`), once for each version of the pages.
  Where that cannot be written they go into `linuxzpl-<uid>/help/` in the
  temporary folder, made for the user alone and used only while it is a
  folder of the user's own that no one else may write to - not a link, or
  someone else's folder in a shared `/tmp`. With no PDF viewer, or none
  that may be started, a message gives the PDF's path.

---

## 7. Dialogs

### 7.1 The Properties panel

The element editors that are forms of fields — Edit Text, the clock, serial
and numbered text editors, Edit Frame, Edit Circle, Edit Ellipse, Edit
Diagonal Line, Edit Symbol, Edit Stored Graphic and Edit Barcode — are shown
in one **Properties panel** beside the canvas, not in a window per element.
The panel is docked on the right of the designer by default, beside the
canvas, and can be pulled off to float in a window of its own and docked back
— in Qt by its title bar, in GTK by the button in its own header. It comes
back where it was left: its size, and whether it floats (§13).

- **Docked, it always shows the selection**; there is nothing to open.
  **Floating, it stays away until it is asked for** — a double click, Edit ▸
  Properties or right-click ▸ Properties (Alt+Enter), or View ▸ Properties
  Panel — and then follows the selection in the same way until it is closed.
  A panel left floating starts the next session hidden. Closed, docked or
  floating, it comes back the same ways.
- **What it shows.** A title — the kind of element ("Frame", "Time Field"),
  "Group of 3" for one whole group, "3 elements" for anything else selected
  together, or "Nothing selected" — with **Help** beside it (§6.8), and then:
  - **X and Y**, the left and top of the selection's box in dots, and **Print
    This Element**. Typing an X or Y moves the whole selection by the
    difference, held inside the label as a drag holds it (§5). Print This
    Element is half-ticked while only some of the selection prints.
  - For **one element**, its own rows — the table at the end of this section.
    An image has its file, with **Replace Image…**, which opens the file
    chooser; its Width and Height, the shared rows, with Lock Ratio (§3.3) as
    a padlock at the end of the two boxes, as tall as both; and **Crop…** on
    a row of its own, which opens the Crop window (§7.3), greyed out while
    the image has no picture to crop, with **Actual Size** beside it, greyed
    out for anything but a PDF page that has one (§3.3). A replaced, cropped
    or actual-sized image is one history entry, and a Crop window cancelled,
    or accepted unchanged, is none; the padlock is an edit like a typed
    value. A barcode whose symbol
    cannot be built has a warning line under the title that says why — "QR
    Code needs a Python package this machine does not have: qrcode.", or that
    the data is too long — read again after every edit, so it goes as soon
    as an edit makes the symbol fit and comes back if another makes it too
    long. A multi-selection shows none.
  - For **several**, the rows every one of them has (§7.2), and a line saying
    that text, data and symbology settings are each element's own: Ctrl-click
    one to edit it (§5).
- **An edit applies as it is made.** The element changes and the canvas
  redraws with each keystroke, tick or choice. A burst of edits is **one
  history entry** (§12), recorded when the focus leaves the panel, on Enter,
  after a second without a change, when the selection changes, and before any
  command, click on the canvas or undo can act on what was edited. **Escape**
  throws the burst in progress away; the selection stays where it is.
- **A change made anywhere else** — a drag, a resize, Align, a paste, undo —
  is read back into the rows, so the panel never holds a stale value that a
  later edit would write back over it.
- **The rows follow what the element has become.** Unticking the clock of a
  time field shows plain text's rows in their place, on the same element. A
  line break typed into text whose Wrap is clear gives it a block and ticks
  Wrap; clearing Wrap joins the lines in the text box as well as in the
  element. An applied row never leaves another row saying something the
  element no longer is.
- A row the panel is too narrow for puts its field under its label rather
  than widening the panel, and a list asks for room for a few characters
  rather than its longest choice.
- **A row whose meaning isn't plain from its label has a tooltip**, shown on
  hovering the field or its label: Reverse print, Print This Element, and so
  on (X, Width and their kind have none). The words come from one table both
  frontends read, `zplcore/tips.py`, keyed by the row, so a row is explained
  the same way in either frontend, in an element's editor, among the shared
  rows of §7.2 and wherever else it appears. A tip explains a row in a few
  plain sentences, ending with the ZPL command when the label doesn't show it.
  An explanation is a tooltip rather than a note under its row, which would
  cost the narrow panel a line on every element that has it: Reverse print's
  is, and so is the list of `%` codes a time field's format can use. The
  windows of §7.3 are explained the same way - the Print window's rows,
  Label Settings' home, the printer's rows, Grid Settings' major lines, the
  store windows and the printer's managers - and so are the palette buttons
  whose name alone doesn't say what they add (+ Time, + Serial, + Numbered,
  + Image, + Graphic). Undo, redo and the zoom buttons name their shortcut
  in both frontends. A note that warns rather than explains stays a line of
  text: the Print window's "Printer's setting sends nothing".
- The font chooser opened from the text rows is modal to the window the panel
  is in, not to the application.

### 7.2 Shared rows

What a selection of several elements offers, from one table in the core
(`zplcore/properties.py`) that both frontends draw from. A row is offered when
**every** selected element has it; its value is shown when they all agree and
reads **Mixed** when they do not; and a value set is written to every one of
them, with whatever each element's own editor does after that change. Its
range is the narrowest of theirs, so no element is given a value its own
editor would refuse.

| Row | Offered on | After the change |
|---|---|---|
| Width, Height | frames, ellipses, diagonal lines | the thickness is held under what the new size allows |
| Diameter | circles | the box follows; the thickness is held under the radius |
| Thickness | frames, circles, ellipses, diagonal lines | — (its maximum is the smallest of theirs) |
| Colour | frames, circles, ellipses, diagonal lines | — |
| Corner Rounding | frames | — |
| Height, Width | graphic symbols | the box is re-measured |
| Font Height, Font Width | every text field | the box is re-measured; on a ratio-locked field the other size follows the one written |
| Lock Ratio | every text field | locking makes each field's width its height's (§3.3); unlocking changes no size |
| Bar Height | barcodes whose symbology has one (not a matrix code) | the box is re-measured |
| Module Width | barcodes whose symbology has one (not MaxiCode); named as their editor names it — Magnification, Module Size — when they agree | the box is re-measured |
| Orientation | text, graphic symbols, barcodes that can be turned (not MaxiCode) | the box is re-measured |
| Reverse print (^FR) | everything with ink — not images or stored graphics | — |

Text, barcode data and each symbology's own parameters, a block, a font file,
`^FN`, `^FM` positions, IDs, an image's file and a stored graphic's name are
each element's own, and only the panel for one element offers them.

### 7.3 Every editor, and the other dialogs

- **An editor's ranges are its command's own**, from the manual, held on the
  element's class (`FrameElement.MIN_SIDE`, `TextElement.MAX_FONT_SIZE`,
  `FieldBlock.MAX_LINES`, each shape's `thickness_limit`, the symbology
  table's heights) and read by both frontends' editors and by the Properties
  panel's shared rows, so the three cannot disagree. The label's own size is
  not a limit on a typed value; a drag is held inside the label (§5).
- **Label Settings carries the label home; the Print window carries what
  prints it** — `^LH`'s x and y stay beside the size because preprinted stock
  is a design decision. `^PO`, `^PM` and `^LR`, the copies and the rest of
  `^PQ`, `^CV` and the printer set-up commands are in the Print window, beside
  the printer they go to, so how a label prints is decided in one place. `^LS`
  and `^LT` round-trip without being exposed: one is a dead Z-130
  compatibility shim and the other is printer calibration, and neither is a
  thing to design with.
- **Edit Text and Edit Barcode both carry the same three `^FN` rows** — a tick
  for "data comes from a numbered field", the number, and the field name — built
  from one shared helper per frontend so the two editors cannot offer them
  differently. A tick rather than a number meaning "none", because 0 is a field
  number ZPL allows. The box is re-measured after they are applied, since what
  the canvas draws changes with them (§8.3).
- **Every editor of an element that carries data has an ID row** — Edit Text,
  the clock, serial and numbered text editors, Edit Barcode and Edit Symbol —
  built from one shared helper per frontend, as the `^FN` rows are. It reads and
  writes the element's ID (§8.2). Frames, circles, ellipses, diagonals, images
  and stored graphics carry no data to fill, so they have none. An empty box
  removes the ID.

The remaining dialogs — Label Size, Choose Printer, Print, Grid Settings, the
file choosers and the prompts — are modal.

| Dialog | Fields | Range / notes |
|---|---|---|
| **Edit Text** | Text (multi-line); Font Height; Font Width; Lock Ratio; Orientation; Direction; Character Gap; Reverse; Font (Choose… / Clear); Wrap; Block; Wrap Width; Block Height; Max Lines; Line Spacing; Justification; Indent; ID | Heights and widths 8–32000 dots: up to `^A`'s 32000, from 8 rather than `^A`'s 10 so that no label which opens today is refused one of its own sizes (a bitmap font rounds any of them to its cell's whole magnifications). Lock Ratio is a padlock toggle button at the end of the Font Height and Font Width boxes, as tall as the two, so it takes no row of its own - the panel is short of height - and its words are in its tooltip; it shows a shut padlock while pressed and an open one while not, from the desktop theme (`changes-prevent` and `changes-allow`, or `object-locked` and `object-unlocked`), and the words "Lock Ratio" where the theme has neither (§3.3). While it is pressed, the size the user changes decides the other, which its box then shows; the box being typed into keeps what was typed, so a bitmap width between two magnifications shows the nearest one only when the rows are next built. The Time, Serial and Numbered editors have the same three rows. Choose… lists installed TrueType families only; Clear reverts to the document default, shown as "Default (family)". The wrap fields are the block (§3.3). Block is "Field block (^FB)" or "Text block (^TB)", the list both frontends share. A `^FB` shows Max Lines, Line Spacing, its Justification and Indent: 1–9999 lines, −9999–9999 spacing, the justification list of §3.3 and 0–9999 indent, `^FB`'s own ranges. A `^TB` shows Block Height, 1–32000 dots, and a Justification of Left or Right, which is the field's own `z` (§11): Right makes it right justified, and Left makes a right justified field left, leaving a left or auto one as it was. The box does not move for it, but the edge the `^FO` names is then the one a change of size keeps still. Wrap Width, 1–32000 dots, is either's. All but the checkbox are insensitive while Wrap is clear; Wrap Width starts at the width the text already prints at, and Block Height at the lines it takes there. A text block breaks no line at `\&`, so while one is chosen the text is shown as written and a line break typed into it is written as a space. Direction and Character Gap are `^FP` (§3.3): the list of directions both frontends share, and 0–9999 dots. Direction is insensitive while Wrap is ticked, and keeps whatever the element has. Reverse is `^FR` (§3.2), a checkbox shared in name, effect and tooltip across every element editor that has one. |
| **Edit Frame** | Width; Height; Thickness; Colour; Corner Rounding; Reverse | 1–32000 each, `^GB`'s own range, and 1 to `min(width, height) / 2` rounded up — the thickness maximum updates live as the size fields change. Colour is `^GB`'s `B`/`W`, rounding its 0–8 (§3.3). Reverse (`^FR`) inverts whatever is already on the label, ignoring Colour (§18). |
| **Edit Circle** | Diameter; Thickness; Colour; Reverse | Diameter 3–4095, `^GC`'s own range, so a small circle from a file is not enlarged by accepting an editor it was only looked at in. Thickness 1 to `diameter / 2` rounded up, the maximum updating live as the diameter changes. Colour and Reverse as Edit Frame's. |
| **Edit Ellipse** | Width; Height; Thickness; Colour; Reverse | Width and height 3–4095, `^GE`'s own range, so an ellipse from a file is neither cut down nor enlarged by accepting an editor it was only looked at in. Thickness 1 to `min(width, height) / 2` rounded up, the maximum updating live as either side changes. Colour and Reverse as Edit Frame's. |
| **Edit Diagonal Line** | Width; Height; Thickness; Colour; Direction; Reverse | Width and height 3–32000, `^GD`'s own range, so a line from a file is neither cut down nor enlarged by accepting an editor it was only looked at in. Thickness 1 to the width, the maximum updating live as the width changes. Direction is right-leaning ( / ) or left-leaning ( \ ) (§3.3). Colour and Reverse as Edit Frame's. |
| **Edit Symbol** | Symbol; Height; Width; Orientation; Reverse; ID | Symbol is the five of §3.3, each named as `+ Symbol ▾` names it, after the character it prints or the initials of the mark ("®  Registered trademark", "UL  Underwriters Laboratories approval"). Data that is not one of the five - `^GS^FDAB` is two symbols - is offered first, as "As written: AB", and selected, so accepting the editor unchanged does not rewrite it. Height and width 1–32000, `^GS`'s own range, for the same reason. Orientation is the four of Edit Text. Reverse as Edit Text's. |
| **Edit Barcode** | Symbology; Value; Insert; Bar Height; Module Width; Ratio; Orientation; Value Text; Text Height; Check Digit; Mode; Reverse; ID; and the chosen symbology's own rows | Bar height 1–32000 dots, `^BC`'s and its kin's own range (1–9999 dots for PDF417 and MicroPDF417, whose row height it is), module width 1–100, or 1–10 for a QR code or an Aztec code, text height 6–200, ratio 2.0–3.0 in tenths. A height below its symbology's range is clamped only once that range is known, so opening a PDF417 with rows 3 dots tall and pressing OK leaves it 3. Symbology is the choices of §3.3; the rest are that symbology's own parameters, and every row is shown only for the symbologies that have one — Check Digit's own label changes with it, and Module Width is called Magnification for a matrix symbology. A parameter two symbologies share takes each one's own label and choices: a Data Matrix's columns and rows are Least Columns and Least Rows from 10 up, and a PDF417's are Columns, 1–30, and Rows, 3–90, so a row never offers, or writes back, a value from the other's list. Their tooltips are each symbology's too, as is Check Digit's, whose label names three different checksums and three choices of showing one (§7.1). A matrix symbology hides Bar Height (its size is its grid) and both interpretation-line rows (it has no line). PDF417 and MicroPDF417 show **Positions**, `^FM`'s origins, as an X, a Y and a Print tick per symbol, with Add and Remove (§3.3). TLC39 shows Ratio for its Code 39, and its MicroPDF417's module and row height as number boxes, 1–10 and 1–255 dots — a parameter with too many values to list is a number box rather than a choice. MaxiCode hides Module Width and Orientation as well, since `^BD` has neither, and shows Mode, Symbol Number and Total Symbols, and **Insert**: GS, RS and EOT buttons that put the character in at the cursor as a `^FH` escape (`_1D`, `_1E`, `_04`), because no keyboard types them. A field with no `^FH` yet has it switched on, and any `_` already typed is escaped as `_5F` first so it goes on meaning itself. Like every other row, an insert applies at once. The extra rows come from the catalogue rather than from either toolkit, so a parameter cannot arrive with no way to set it, and which rows to *write* is read from the catalogue too rather than from whether a row is on screen — a dialog driven rather than clicked has no visible widgets at all. Width is derived from the symbol, never entered. |
| **Edit Image** | file chooser | Replaces the source file, keeping position and size |
| **Crop Image** | Page (a PDF of several pages); the picture; Left; Top; Right; Bottom; Reset | The whole source drawn at the shape it prints, filling the window - a small image enlarged so each dot can be taken off - with the part the crop trims off dimmed. The kept part's edges and corners drag, and its inside moves it whole, as far as the source's edges. Left, Top, Right and Bottom are the dots trimmed off each side at the size the image prints, each limited to what leaves one dot between it and the side opposite; the boxes and the picture follow each other, and a line under them gives the result in dots. An edge dragged past the opposite one stops a dot short of it. Reset keeps the whole picture. OK applies the crop (§3.3) and Cancel changes nothing; OK with nothing moved keeps the crop exactly as it was rather than one rounded through whole dots. Opened on a PDF being added or replaced, it shows the page drawn in grey, anti-aliased, and a PDF of several pages has a Page row, "n of N"; another page is shown at its own size with nothing trimmed, and OK answers the page with the crop. |
| **Label Size** | Presets 4×6, 5×7, 6×4, 3×5, 2×3; custom Width and Height **in inches**; DPI; Home X and Y | Home is `^LH`, 0–32000 dots. 0.5–25 inches, two decimals, stepping by a tenth. DPI is the same 203 / 300 / 600 choice as Choose Printer and writes the same one setting; changing it here runs §11's prompt. A live hint shows the resulting dots at the **chosen** resolution and the `^PW` / `^LL` values — changing the resolution holds the inches fixed and recomputes the dots. Shrinking clamps elements to the new bounds. The accepted size is remembered (§13). |
| **Grid Settings** | Unit; Spacing; Major line every | Unit is Inches, Millimetres or Dots. Spacing is 0.005–2 in to three decimals, 0.1–50 mm to two, or 1–400 dots; one that comes out under a dot at the label's resolution is held at one. Changing the unit converts the spacing, so the grid stays its size as far as the new unit's precision and range allow: 0.1 in becomes 2.54 mm, not 0.1 mm. Major line every is 1–100 spaces. A live hint gives a physical spacing in dots at the label's resolution, where a fraction means the lines are not evenly spaced, and a dot spacing in inches. Only the spacing is here; showing the grid is the View menu's (§6.3). Accepting redraws the grid and remembers it (§13). It changes nothing in the label and records no undo entry (§12). |
| **Choose Printer** | Connection; Address and Port, or Printer and Refresh; DPI; Font memory; Test Connection; Use Default; Save as the default printer | It opens on the printer in effect, whose choice every print and printer window follows (§9). Connection is **Network** or **USB**, and only the rows for the one chosen are shown: Address and Port (1–65535) for a network printer, or for a USB one the Printer list and Refresh (§9, "A printer on USB"). Both are kept while the other is chosen, so switching back offers what was there. DPI is a choice of 203 / 300 / 600. Font memory is §10.4.1's. Test Connection opens the connection - the socket, or the USB printer's node - and then asks the printer its resolution, filling the DPI field in (§11); a USB problem the user can put right is reported in its own words. Use Default re-fills the rows from the persisted default. Accepting makes the printer the one in effect for this session; **Save as the default printer**, unticked each time the window opens, also persists the printer, the DPI and the font memory (§13), so a printer chosen for a while - a USB one, to see what it holds - never becomes the default unless asked to. A DPI change runs §11's prompt. |
| **Print** | **Printer**: a line naming the printer in effect and its DPI; Change…. **Copies (`^PQ`)**: Copies; Pause every; Replicates; Don't pause between groups; Cut after a voided RFID label. **Label**: Print upside down (`^PO`); Mirror left to right (`^PM`); Reverse fields, white on black (`^LR`); Check barcode data as printed (`^CV`). **Printer setup sent with the label**: Darkness (`^MD`); Print, Slew and Backfeed speed (`^PR`); Print mode (`^MM`) and Prepeel; Media tracking (`^MN`) and Black mark offset; Media type (`^MT`). Buttons Print, OK, Cancel | Change… opens Choose Printer over the window; a printer chosen there takes effect on its own OK and the line follows it, so it stays chosen even if Print is then cancelled. Everything but the printer is saved with the label, and its rows come from one table both frontends share. `^PQ`'s own ranges: Copies 1–99,999,999, Pause every 0 to 99,999,999 labels, 0 never pausing (Qt shows it as Never; GTK, whose numeric spin button takes no letters, says "0 = never" beside the box), Replicates 0–99,999,999. Darkness is −30 to 30 in tenths, relative to the printer's configured darkness, with a tick beside the box, since a number box has no "unset". Print speed is 1–14 in/s and slew and backfeed 2–14, each labelled with the letter A–E that also names it where there is one. Every set-up row's first choice is **Printer's setting**, which writes nothing (§9). Slew is greyed out until Print speed is set and Backfeed until Slew is, so no `^PR` goes out with a blank in the middle; Prepeel is greyed out without a print mode, and the offset, −240 to 566 dots, without mark sensing. A value the label carries that no row offers — a reserved print mode, a speed past the list, a darkness with two decimals — is offered first as "As written: …" and selected, or shown beside a number box, as Edit Symbol does with data it has no symbol for; and a command left alone keeps its spelling, so `^PRC` stays `^PRC`. Accepting the window unchanged never rewrites the label. **Print** applies and prints (§9), **OK** applies without printing and **Cancel** changes nothing. Print is the default button. A visit that changes the label is one undo entry, and one that changes nothing records none (§12). |

---

## 8. File format

### 8.1 What is written

```
^XA
^CI<encoding>                      only when the file gave one, or the label holds non-ASCII (see below)
^CW<letter>,<device>:<name>.<ext>  one per ^CW the file gave, verbatim
^FL<ext>,<base>,<link>^FS          one per ^FL the file gave, verbatim, in order
^PR… ^MD… ^MM… ^MN… ^MT…           one per command the file gave, the last of each, verbatim
^PW<label_width>
^LL<label_height>
^FXDESIGNER_DPI:<dpi>
  ... one block per element, in z-order ...
^XZ
```

| Element | Block |
|---|---|
| Text, built-in font | `^FO<x>,<y>` / `^A<font_code><orientation>,<font_height>,<font_width>` / `^FD<text>^FS` — a ratio-locked field (§3.3) leaves the width out: `^A<font_code><orientation>,<font_height>` |
| Text in a block | as above, with `^FB<width>,<lines>,<spacing>,<justification>,<indent>` between the font and the data |
| Text in a text block | as above, with `^TB<orientation>,<width>,<height>` there instead - the orientation always, the same letter as the `^A`'s - and the `^FO`'s `z` giving its justification |
| Text with a direction or gap | as above, with `^FP<direction>[,<gap>]` after the font and any `^FB` — written only when it is not `H` with no gap, and the gap only when it is not 0 |
| Text, downloaded font | `^FO<x>,<y>` / `^A@<orientation>,<font_height>,<font_width>,<path>` / `^FD<text>^FS` — `<path>` is `E:<NAME>.TTF` for a font this designer assigned, since that is where it uploads one; a font a loaded file named is written back at the path that file gave, verbatim (§10.2). A ratio-locked field leaves the width empty: `^A@<orientation>,<font_height>,,<path>`. |
| Frame | `^FO<x>,<y>` / `^GB<width>,<height>,<thickness>[,<colour>[,<rounding>]]` / `^FS` — the colour and rounding are written only when they are not `B` and `0` |
| Circle | `^FO<x>,<y>` / `^GC<diameter>,<thickness>[,<colour>]` / `^FS` — the colour is written only when it is not `B` |
| Ellipse | `^FO<x>,<y>` / `^GE<width>,<height>,<thickness>[,<colour>]` / `^FS` — the colour is written only when it is not `B` |
| Diagonal line | `^FO<x>,<y>` / `^GD<width>,<height>,<thickness>[,<colour>[,<direction>]]` / `^FS` — the colour and direction are written only when they are not `B` and `R`, and the direction always as the letter |
| Graphic symbol | `^FO<x>,<y>` / `^GS<orientation>,<font_height>,<font_width>` / `^FD<letters>^FS` — all three of `^GS`'s parameters always, since an omitted size is whatever `^CF` last set and a save writes no `^CF` of its own; `^FR`, `^FV`, `^FH` and `^FN` as a text field writes them |
| Barcode | `^FO<x>,<y>` / `^BY<module_width>[,<ratio>]` / (`^A…` if one was set) / `^BC<orientation>,<height><options>` / `^FD<value>^FS` — or `^B3`, `^BE`, `^B2`, `^BS`, `^BQ` for the other symbologies, each in its own parameter order (§3.3). Every parameter is trimmed after the last one that is not that position's default, except the height and the magnification, which are always written: they are the two a printer would otherwise resolve from its own settings, so a file that left them out would come back a different size on a different head. A matrix symbology writes no `^BY`, whose module width it is not drawn at |
| Image | `^FO<x>,<y>` / `^FXDESIGNER_PREVIEW:<base64 JPEG>` / `^FXDESIGNER_PATH:<path>` / `^GFA,<bytes>,<bytes>,<bytes_per_row>,<hex>` / `^FS` |

A field placed by `^FT` is written `^FT<x>,<y>` where the table says
`^FO<x>,<y>` (§8.3), and a coordinate that still follows the field before it
is left out: `^FT`, `^FT,<y>` or `^FT<x>`, a justification kept as `^FT,,1`.
A PDF417 or MicroPDF417 series is written `^FM<x1>,<y1>,<x2>,<y2>,…` there
instead, `e,e` for a symbol left out.

Each command is on its own line. `^BY` must be emitted: without it the printer
uses its own default module width of 2, which pins the barcode's physical size
to the head resolution and makes it the one element that cannot be rescaled.
Its ratio is written too when it is not the default 3.0.

**Field data holding `^` or `~` is written with them as `^FH` escapes** (`_5E`,
`_7E`). Raw, a `^` ends the field and a `~` starts a control command even
inside `^FD`, so `Smith ^ Sons ~JR` reopened as `Smith ` and printed by
resetting the printer, and a `^XZ^XA` in a value split one label into two.
The manual's way to carry either is `^FH`, and so the escape goes under the
field's own indicator if it has a `^FH`, otherwise under `_` with `^FH_`
written ahead of the `^FD` (and of any `^FN`), in which case any `_` already
in the data is escaped as well (`_5F`): the manual wants two hex digits after
the indicator, so a bare `_` would be malformed. A serial field's `^SN`
starting value is field data too - the manual names `^FD`, `^FV` and `^SN` as
the commands `^FH` serves - so it is escaped the same way under the same `^FH`
(`^FH_^FDA_5E1^SNA_5E1,1,N`); raw, `^SNA^1,1,N` read as `^SNA` and lost the
increment and leading zeros. It is read back the same way too (§8.3). This
applies to every field with data, and to a recall call's `^FN` pairs
(`^FN1^FH_^FDx_5Ey^FS`),
whatever put the characters there - an editor, `Label.fill`, the command
line's `--field` - and data with neither character is written as it always
was, with no `^FH`.

`^PQ<quantity>[,<pause count>,<replicates>,<override pause>,<cut on error>]` is
written last, immediately before `^XZ`, and only when at least one of its five
values is not ZPL's own default (`1,0,0,N,Y`) — trimmed to however many of them
that takes, so a quantity-only label writes just `^PQ5` rather than
`^PQ5,0,0,N,Y`, and a label that turns cut-on-error off writes all five.

`^CVY` is written after the `^FXDESIGNER_DPI` line and before the first
element — it is a switch over the barcodes that follow it — and only when the
file turned code validation on. `^CVN` is ZPL's own default and is not written
by a save (§9 for why printing differs).

**`^CI` declares the encoding the field data is in, and what a save writes is
UTF-8.** It goes right after `^XA` (after `^DF` and `^IL`, which have their
own claim on that spot), where the manual asks for it — *"we recommend that a
^CI command (or Unicode BOM) is included at the beginning of each ZPL
script"* — and which one is decided in this order:

1. the body holds any byte outside ASCII → `^CI28`, whatever the file said.
   The bytes *are* UTF-8; a file that opened under a single-byte `^CI` held
   nothing but ASCII, so any non-ASCII in it now is the user's own edit, and
   writing `^CI6` over UTF-8 bytes would print `Ã¼` for `ü`;
2. otherwise the `^CI` the file carried, verbatim, remap pairs and all —
   under `^CI6` a `[` prints as `Ä`, and under `^CI0,21,36` a `$` prints as
   `€`, so an ASCII-only label must keep the set it was written for;
3. otherwise nothing. Every ASCII-only file this designer ever wrote stays
   byte-identical (§9 for why printing differs).

**A field that would not print as it is under `^CI28` has a `^CI` of its own**
(`Document._prints_otherwise`, `fields.keep_characters`), and the label's
`^CI28` stated again after it for the fields that follow. A printer does three
things under `^CI28` that the design does not show (§18):

- it leaves `\` and `~` out of a QR code whose data is all ASCII
  (`qr.loses_characters`), so a Wi-Fi network's `\;` or the `~` of a web address
  would not be in the code;
- it prints a `\` in text as `¢`;
- it prints a `\` in a Code 128's line of text as `¢`, and that under any `^CI`:
  the line is always out of `^CI0`'s characters.

One thing settles all three. `^CI0` leaves nothing out of a QR code, and its
characters are `^CI28`'s but for a place of their own for a backslash, at 31. So
`^CI0,31,92` ahead of the field puts that one where the `¢` is, and `^CI0,92,92`
puts the `¢` back after it. The second is as needed as the first: a printer goes
on with a remap after the label is over. Two others have a backslash in text
without a remap, and neither will do: `^CI27` prints a `ð` for the hyphen a
`^FB` breaks a word with, and `^CI13`, which the manual names for a backslash,
has another `0` in fonts `A` to `D`, `F` and `G`.

It is done only where the label is written under `^CI28`, by a save or a print,
and only for a field that has such a character. Fonts `E` and `H` print a `\`
as one already and are left alone, unless a `^CW` has given their letter to
another font. Nor is it done where it would not help: in a serial number's or a
clock's text, or beside a character outside ASCII, whose UTF-8 bytes `^CI0`
would print as others (§18). In a `^FB` only a `\\` is a backslash. The data of
a recall call does not say what kind of field it fills, so it is done for any
pair with a `\` in it, and for one that starts with a QR code's switches and
would lose characters. Reading it back changes nothing, since a label's `^CI` is
the first one in it.

`^CW` and `^FL` follow it, one line each, exactly as the file spelled them:
`^CW` in first-seen order of letter, each letter with its last assignment,
and every `^FL` in order, since a link and an unlink are both actions. `^FL`
is written with the `^FS` the manual's own example gives it.

`^PR`, `^MD`, `^MM`, `^MN` and `^MT` come after the label transforms and before
`^PW`, one line each, exactly as the file spelled them: in the order each
command was first seen, each with the last value the file gave it. A label
that carried none writes none.

**Graphic encoding** (`^GFA`): one bit per dot, rows padded to whole bytes,
`bytes_per_row = ceil(width / 8)`, data as uppercase hex. **A set bit is
black** — the inverse of the usual 1-bit image convention, where 0 is black.
Padding bits at the end of a row are white (0).

**Written uncompressed, read in four encodings.** Plain hex is what this
designer writes; almost nothing else does, because a 5 KB logo is 100 KB of it.
A port must *read* all of:

| Encoding | Form |
|---|---|
| plain hex | the digits, as written above |
| `:B64:` | `:B64:<base64 of the bytes>:<crc>` |
| `:Z64:` | `:Z64:<base64 of the zlib-deflated bytes>:<crc>` |
| ASCII run-length | the shorthands below, expanded into the hex stream |

The run-length shorthands, which is why expanding them needs the row width:
`G`–`Y` repeat the next hex digit 1–19 times; `g`–`z` repeat it 20–400 times in
steps of 20; a lowercase followed by an uppercase adds the two, so `hK` is 45;
`,` fills the rest of the row with white and `!` with black; `:` repeats the row
above.

The trailing CRC is read past rather than checked — Zebra does not publish which
CRC-16 variant it is, and rejecting a valid label over a guessed initial value
would be worse than not checking. `:Z64:` carries zlib's own checksum anyway.

**Take the row count from the decoded data**, `len(bytes) / bytes_per_row`, not
from either header count: `^GFa,b,c,d` has two, and once the data is compressed
generators disagree about which is the transmitted length and which the
uncompressed total.

`^GFB` and `^GFC` are binary. A designer that reads its files as text cannot
recover those bytes, so they are **reported as unsupported** — as is a `^GFA`
whose data will not decode. Failing silently costs the label an image and says
nothing.

### 8.2 Designer metadata

Five `^FX` comment keys, which printers ignore:

| Key | Payload | Purpose |
|---|---|---|
| `^FXDESIGNER_DPI:` | integer | The resolution the label was drawn for (§11) |
| `^FXDESIGNER_PREVIEW:` | base64 JPEG | The image at original quality, so a reopened file need not be rebuilt from the 1-bit data |
| `^FXDESIGNER_PATH:` | plain filesystem path | Where the image came from. Not written for a cropped image: the file there is the whole picture, and nothing in the label says what was cut off it, so a reopened image would fill its box with all of it. Nor for an image from a PDF, which the label could not say which page of |
| `^FXDESIGNER_NOPRINT:` | base64 of a whole element block | An element kept in the design but not printed |
| `^FXDESIGNER_GROUP:` | comma-separated integers | The groups the next field belongs to, outermost first (§3.2, §5) |

The group marker is written on its own line immediately before each member's
block — before the `^FXDESIGNER_NOPRINT:` line of a hidden member, and outside
its payload, so the payload stays exactly the element's own ZPL. Its value is
the member's whole path: `1,2` is "in group 2, inside group 1". Groups are
numbered 1, 2, 3… in order of first appearance, walking the fields in file
order and each path from the outside in, whatever ids a session's grouping and
ungrouping left in memory. A level with only one member is not a group and is
left out of the path, and if nothing is left the marker is not written. An
element that writes nothing (an image with no source) gets no marker either,
since the marker would otherwise attach to whatever field came next. A file
from a build before groups could nest reads back unchanged — its single
integer is a path of one — and such a build ignores a nested marker as a whole.

**`^FX` comments end at the next caret, not at the end of the line.** Any
payload that could contain a caret must therefore be base64 encoded — otherwise
a "hidden" element's own `^FO` / `^FD` would resume executing and print anyway.
This applies to the preview and no-print payloads. The DPI value and the image
path are caret-free and are stored as-is.

**Any other `^FX` is the author's comment, and is kept.** Printers ignore it,
but it is what someone wrote, so a save does not drop it. A comment ahead of
every field is about the label as a whole and is written straight after `^XA`
(after `^DF` and `^IL`, which have to come first). A comment inside a field or
ahead of it belongs to that element, and is written on its own line in front
of the element's block and its group marker, so it moves, hides and is deleted
with the element. A field that builds nothing does not use it up; it goes to
the next element built. Comments after the last field are written just before
`^XZ`. The text is kept as written, except that a caret in it has already
become a space (§8.3), so it needs no encoding. An `^FXDESIGNER_` key this build
does not know is not taken for a comment.

**An `^FX` that starts `id:` is the element's ID.** `^FXid:customer` gives the
element a name a Python program can fill it by (`Label.fill`, `label["customer"]`,
`Label.ids`), for the elements with no `^FN` to be reached by. It is an ordinary
author's comment as far as a printer and §8.2's other rules go, with two
differences:

- It always belongs to an element. A comment ahead of every field is otherwise
  the label's, but one starting `id:` goes to the next element built, so the
  first element's ID is still on it after a save and a reload.
- The text after `id:` is the ID, with blanks at its edges dropped; setting one
  also turns a caret or tilde in it into a space, and replaces any ID the element
  had rather than adding a second. An element's other comments are kept.

It is written, like any comment, on its own line ahead of the element's block;
written by hand it may sit anywhere in the field, between `^FO` and `^FS`. Only
an element that has data can be filled by it: the editors offer the row to those
alone (§7). Several elements may share an ID, and filling it sets all of them.
An ID that no element carries, or one made only of digits (which would be taken
for an `^FN` number), is refused by `Label` rather than ignored. When an element
has both an ID and an `^FN`, the `^FN` value wins.

### 8.3 What is read

`^PW`, `^LL`, `^FO`, `^FT`, `^FM`, `^A` in every form (`^A0`, `^AF`, any bitmap font,
`^A@`), `^CF`, `^FW`, `^FB`, `^TB`, `^FP`, `^GB`, `^GC`, `^GD`, `^GE`, `^GS`, `^BC`, `^BY`, `^GFA` in every encoding of §8.1,
the stored-format family (`^DF`, `^XF`, `^FN`, `^FV`), the stored-graphic
family (`^IM`, `^XG`, `^IL`, `^IS`), the label transforms (`^LH`, `^LS`, `^LT`,
`^PO`, `^PM`, `^LR`), `^FO`/`^FT`'s justification and `^FW`'s, `^PQ`, `^CV`,
`^CI`, `^CW`, `^FL`, the printer's settings (`^PR`, `^MD`, `^MM`, `^MN`,
`^MT`), and the five metadata keys.

**Under `^FH`, the escape for a `^` or `~` (`_5E`, `_7E`) is read as the
character**, in `^FD`, `^FV` and `^SN`'s starting value alike. A field's data is otherwise kept as the file wrote it, escapes
and all, and decoded only where it is drawn or encoded; these two are the
exception because the model holds them as themselves and a save writes them
as escapes again (§8.1). So text typed with a `^`, saved and reopened, shows
the `^` in its editor, and so does a label from elsewhere that escaped one -
or a `^CC` label's literal caret. Written back, the escape's hex digits are
upper-case: `_5e` is saved as `_5E`. Any other escape, the indicator's own
`_5F` included, is left as written.

**Every parameter of a command is optional, and an omitted one is not an
absent one.** A pattern that requires all of them either replaces what was
given or drops the field, and does both silently, since the command itself is
one the model holds:

| Written | Means |
|---|---|
| `^A0N,40` | height 40 and width 40: one size given decides the other, and font 0's two are equal. The field opens ratio-locked and is written back as it was (§3.3) |
| `^AFN,18` | height 18 and width 13: font F's 18 rounds to one cell, so the width is one cell too. A bitmap font's missing size takes the same whole-number magnification as the one given, **whatever width `^CF` set** |
| `^CF0,89` | every later field without sizes of its own is `^A0N,89,89`: a `^CF` naming one size resolves it the same way, in the font it names. Each opens ratio-locked and is written `^A0N,89` - unless an `^A` puts the sizes in a font whose shape they are not: `^ADN` after `^CF0,40` is 40 x 40, not locked |
| `^A0N,40,0`, `^ADN,0,20` | `^A0N,40,40` and `^ADN,36,20`: an `^A` size of 0 is a size left out, resolved as above; the field opens ratio-locked and is written back with the height alone, `^A0N,40` and `^ADN,36` (§18) |
| `^A0N,0,0` after `^CF0,60,60` | `^A0N,60,60`: both sizes 0 are both `^CF`'s, as both left out are |
| `^A0N` | both sizes from `^CF` |
| `^GB300` | a 300 x 1 rule: `w` and `h` both default to the thickness |
| `^GB300,0,4` | a 300 x 4 rule: `w` and `h` are also **clamped up** to the thickness, so neither can be thinner than the border drawing it |
| `^GC` | a circle 3 dots across with a 1 dot border, the manual's two defaults |
| `^GC5000,10` | 4095 dots across: *"larger values are replaced with 4095"*, and a diameter under 3 is raised to 3 |
| `^GD` | a 3 x 3 line, 1 dot thick, leaning right: the thickness defaults to 1 and each side to it, raised to `^GD`'s minimum of 3 |
| `^GD,,5` | a 5 x 5 line, 5 dots thick - so solid |
| `^GD200,100,6,,/` and `^GD200,100,6,,\` | leaning right and left: the manual lets the direction be spelled as the slash it draws, and a save writes `R` and `L` for them, which print the same |
| `^GE` | a 3 x 3 ellipse, 1 dot thick: the thickness defaults to 1 and each side to it, raised to `^GE`'s minimum of 3 |
| `^GE,,4` | a 4 x 4 ellipse, 4 dots thick - so solid |
| `^GE5000,100,10` | 4095 wide: *"larger values are replaced with 4095"* |
| `^CFD,18,10` … `^GS^FDC` | a ™ with `h` 18 and `w` 10, printed in a 24 dot cell at ×1, 19 × 10: with neither size given, `^GS` takes both of `^CF`'s - the manual's own example |
| `^GSN,40^FDA` | a ® with `h` and `w` 40, printed at ×2, 30 across in a 48 dot cell: one size keeps the symbol square, as font 0's does (§18) |
| `^GSN,0,48^FDA`, `^GSN,0,0^FDA` | `^GSN,48,48` and `^CF`'s two sizes: a `^GS` size of 0 is a size left out, as `^A`'s is, and written back resolved (§18) |
| `^GS,40,30^FDA` | turned the way `^FW` says, like any field that leaves its orientation out; a letter that is not `N`, `R`, `I` or `B` is `^FW`'s too |
| `^GSN,40,40` with no `^FD` | no field, as a text field with no data is none |
| `^TB` | a text block 1 dot wide and 1 tall, the manual's two defaults, turned as the field's `^A` is: the top dot of its first line |
| `^TB,300,100` after `^A0R,30,30` | turned `R`, as the `^A` is, and written back `^TBR,300,100` |
| `^BY3` | module width 3, keeping the ratio and height the last `^BY` set |
| `^BY3,3.0,150` | and a `^BC` that gives no height of its own is 150 dots tall |
| `^FO,20,20` | x 0, y 20: both coordinates default to 0 (the manual's own spelling, page 127) |
| `^FT` | both coordinates where the last field left the pen, written back as `^FT` (below) |
| `^FT,300` | x where the last field left the pen, the baseline at 300: each coordinate left out follows on its own |

`^A0N,40` came back as `^A0N,36,20`, losing the height it did give, while the
preview - which required nothing - drew it at 40. `^GB300` and `^GB,,4` were
dropped outright, and a rule survived only as a box with a zero side, which
the canvas then drew as nothing at all.

**A barcode's orientation is one letter, so a character glued to it is the
next parameter with its comma missing.** The manual's own `^CV` example
(page 161) spells its QR code `^BQN2,3`. Reading `N2` as the orientation put
the `3` in the model, where it is not a valid value, and left the
magnification at the default for the head: the symbol opened at 2 rather than
3, and a save wrote `^BQN,2,2`. It now reads as `^BQN,2,3`, and every barcode
command follows the same rule, since each one's first parameter is the
orientation. A save writes the comma, so the saved file no longer depends on
what a printer would make of the typo.

**`^CF` is the default font, and a field without an `^A` is not a field without
a font.** `^CF<f>,<h>,<w>` sets the font every later field prints in unless it
names its own, and each of its three parameters keeps its previous value when
omitted. With no `^CF` anywhere the default is ZPL's own: font `A` at 9 × 5
dots. Requiring an explicit `^A` before building a text element does not
degrade such a field — it **discards** it, and the element is gone from the
canvas, the preview and the next save.

**A barcode takes nothing from `^CF`.** With no `^A` of its own its
interpretation line prints in a font the printer picks, and a save writes no
`^A` for it. A ZT410 at 203 dpi drew twelve kinds of bar code the same to the
dot under `^CF0,60`, `^CF0,30,30`, `^CFF,52,26` and `^CFD,36,20` as under no
`^CF`, set at the top of the label or inside the field. An `^A` with no sizes
does take `^CF`'s, before a barcode as before text. From 2026-11-07 to
2026-12-29 a barcode was given the `^CF`'s font, on the belief that its line
printed in it, and a save then wrote an `^A` that changed what printed.

**`^FW` is the default orientation, and a field that leaves its orientation
out is not an upright field.** `^FW<r>` sets the orientation every later
command with an orientation parameter uses when it leaves that parameter out:
`^A`'s is *"the last accepted `^FW` value or the `^FW` default"*, and every
barcode command's is *"current `^FW` value"*. `^CF` has no orientation
parameter at all, so a field with no `^A` has nothing but `^FW` to turn by. It
is a running default like `^CF` and `^BY` — *"affects only fields that follow
it"* — with a power-up value of `N`, and only the four letters change it: a
bare `^FW`, an undefined letter, or the x.14 justification on its own
(`^FW,1`) keep the *orientation* in force, which is the reading that never
turns a field the file did not spell. `^FW`'s second parameter is read
separately, as the justification default below.

| Written | Means |
|---|---|
| `^FWR` … `^A0N,25,20` | upright: the field spelled its own letter |
| `^FWR` … `^A0,25,20` | turned 90°, and saved as `^A0R,25,20` |
| `^FWR` … `^CF0,30` … a field with no `^A` | turned 90°, and saved as `^A0R,30,…` |
| `^FWR` … `^BC,100` | turned 90°, and saved as `^BCR,100` |
| `^BC,100` with no `^FW`, or under `^FWN` | none, and saved as `^BC,100` — as before |

The first two rows are the manual's own example. Skipping the command did not
merely draw the second field upright: a save wrote `^A0N,25,20` back, pinning
it to a turn the file never gave it, and a `^CF` field and a `^BC,100` went the
same way. `^FW` is resolved into each field as it is read and **never written
back**, the same trade `^CF` makes: every text field already spells its letter,
and a barcode `^FW` turned spells one too, so the saved file prints the same
label with no `^FW` in it. A barcode nothing turned goes on writing no letter,
so a file that never used `^FW` saves byte-identical.

**`^BY` is the same kind of command for barcodes, and it is read wherever it
appears.** `^BYw,r,h` sets the module width, the wide-to-narrow ratio and the
bar height that every later barcode inherits, and it stays in effect until
another `^BY` replaces it. Each of its three parameters keeps its previous value
when omitted.

**A `^BQ` sets the module width too.** A ZT410 kept a QR code's magnification as
`^BY`'s w: a `^BC` with no `^BY` of its own was drawn at 6 dots a module after a
`^BQN,2,6`, and at 2 after a `^BY4` and a `^BQN,2`, which means 2 at 203 dpi. It
does so as the command is read, data or none, and leaves the ratio and the
height alone. `^BX`, `^B0`, `^BT`, `^BD`, `^BR`, `^B7` and `^BF` change nothing.
The manual does not say so. `parser.default_after_qr` is the rule, for the
canvas and the preview both; every bar code is saved with its own `^BY`, so a
file saved here never depends on it.

Reading it only inside an open field — below the point that needs a `^FO` —
dropped every `^BY` written at the top of a format, which is where the manual's
own examples put it and where most generators emit it. The barcode came back at
the power-up module width of 2 and **printed at half the width the file asked
for** (404 dots to 202), and a save wrote that back. Nothing was said either,
because `^BY` is a command the model holds.

The ratio is carried but not modelled for the fixed-ratio symbologies - Code
128, Code 93, and the UPC and EAN family - since ZPL states it has no effect on
them, nor for the postal codes, which a printer drew the same at any. In the
others (`USES_RATIO`) it changes how wide the wide elements are (§3.3). Either
way it round-trips so that a file which gave
one does not lose it. `^BY`'s `h` is read but not written, because the
height always goes on the barcode command itself and there is nowhere for the
two to disagree - but for a QR code, below.

**A QR code prints `^BY`'s height less one dot away from its `^FO`**, though
nothing else about it depends on `^BY`. Upright it is that far below, 9 dots at
the 10 a printer is switched on with. At `B` it is as far to the right, and at
`R` and `I` it is on the point. A margin on its right fills it out to a
multiple of 8 modules, 3 or 7 of them, and right justified it stops that far
short of the point. `^FT` ignores `^BY`: the code stands the same margin above
the point, less a dot, at every turn. The letter does no more than that: **the code
itself is always upright**, as the manual says, so it is drawn so, its editor
offers no Orientation, and the letter - its own, or `^FW`'s, which a printer
placed one by - is kept and written back. All of it is `geometry._qr_offset`,
read off a ZT410 (§18).

So a QR code placed by `^FO` is written with the height it was read under,
`^BY,,<h>`. Without it the code would move with whatever height the last label
sent to the printer had set. A new one is written with 1, which puts it exactly
on its `^FO`, and so is one dragged nearer the label's edge than its own height
allows, which would otherwise need an `^FO` above the label.

**`^CI` is the encoding the field data is in, and `^CW` and `^FL` are the
printer's font table; all three are read wherever they appear and carried
verbatim.** `^CIa,s1,d1,…` names a character set (0–13 the CP850 national
sets, 27 and 31–36 Windows code pages, 28 UTF-8, 29 and 30 UTF-16) and up to
256 byte remaps; `^CWa,d:o.x` assigns a letter to a downloaded font, replacing
a built-in one wherever the format calls for it; `^FL<ext>,<base>,<link>`
links a font to another for the glyphs it lacks. None of them says anything
about where a field sits, so there is nothing to draw — but each was met with
the "does not understand" dialog and dropped on save, after which a `^CI28`
file's UTF-8 text printed as CP850 mojibake and a `^CWQ` file's `^AQ` fell
back to `^CF`'s font.

The **first** `^CI` is kept, the one the fields at the top were written under
(the `^LH` rule): a trailing `^CI0` that puts the printer back before `^XZ` is
something generators do write, and must not be the one a save puts at the
top. A `^CI` naming no number is ignored. `^CW` is kept by letter, a letter
assigned twice keeping its place and taking the last assignment; one with no
letter is ignored. Every non-empty `^FL` is kept, in order.

**A file that is not UTF-8 is read by the `^CI` it declares.** Every read
was `open(…, encoding='utf-8')`, so a file whose accents were single bytes —
a `^CI0` file with `é` as `0x82`, the way a printer at power-up reads it, or a
`^CI27` one with `é` as `0xE9` — did not open at all. Now a BOM is honoured
first (UTF-16 by its BOM; a UTF-8 BOM, the manual's own alternative to
`^CI28`, is dropped rather than left ahead of `^XA`), then UTF-8 is tried,
and failing that the first `^CI` in the file picks the codec: 0–13 CP850, 27
CP1252, 31 CP1250, 33–36 CP1251/1253/1254/1255, 15 Shift-JIS, and no `^CI`
at all CP850, the power-up value. The user is then told, in a notice ahead
of the unsupported-commands one, which code page the file was read as and
that a save will write it as UTF-8 with `^CI28` — the same glyphs, for a file
whose `^CI` was honest. A `^CI` whose bytes cannot be read — 14, 16, 24 and
26, whose meaning is a `*.DAT` table on the printer, or a `^CI28` that is not
UTF-8 — is refused by name rather than guessed at, since a wrong guess would
be written back as real text on the next save. The file-chooser preview reads
the same way, so it shows the accents the file will open with.

`^CW` is carried rather than resolved into the fields the way `^CF` and `^FW`
are. The `^AQ` that calls the letter already round-trips as a letter (§3.3), so
the saved file names the same font the printer had, and resolving it would gain
nothing while costing the letter itself — a later `^CW` reassigning that letter,
or a printer whose own `^CW` set it, would no longer line up. (An `^A@` can
spell `R:MYFONT.FNT` since §10.2, so the spelling is no longer what stands in
the way; it was the original reason and is recorded here as no longer one.)

**`^PR`, `^MD`, `^MM`, `^MN` and `^MT` are the printer's own settings, read
wherever they appear and carried verbatim.** `^PRp,s,b` is the print, slew and
backfeed speed; `^MDa` the darkness, relative to the configured value;
`^MMa,b` what happens to a label once printed (tear-off, peel-off, cutter…);
`^MNa,b` how the media is tracked (continuous, web, black mark…); `^MTa`
thermal transfer or direct thermal. They are what a generator's header sets
ahead of the first field — ZebraDesigner writes `^MNW^MTT^PR6,6` in a set-up
format of its own and `^MMT` at the top of the label — and each was met with
the "does not understand" dialog and dropped on save, after which the printer
ran the label on whatever it had last been told: a label for continuous media
back on web sensing, or a cutter job torn off.

Each command is kept once, in the place it was first seen, with the last value
the file gave it — the printer's end state, since each stays in force until the
next and two `^MD`s do not add up (each is measured from the configured
darkness). One with no value is ignored, as the printer ignores it, rather than
wiping out an earlier one that had a value.

**`^FT` places a field from its baseline, and `^FO` from its top.** `^FT`
opens a field exactly as `^FO` does; ignoring it does not misplace such a field
but drops it, so a label written by a tool that typesets its text opens
completely empty. Its `y` is the baseline of the first line for text, and the
bottom left of everything else: the last row of a box, circle, ellipse,
diagonal line or stored image (`^XG`, `^IM`), so its bottom edge is one dot
below `y`, but for a `^GF` two rows under its last one. A printer placed them so
(§18). The point is found from the element as it is when it is written, so one
made taller, turned or given another font height opens again where it was left.

For text that baseline is in the field's own frame, and turns with it. The
manual's Field Interactions charts (Tables 45-48) put the point `^FT` names
where the first baseline starts: its left end upright, its top at `R`, where
the baseline runs down the label at `x`, its right end at `I` and its bottom
at `B`. Right justified, it is where the baseline ends. So at `R` the field's
box starts at `y`, not a baseline's depth above it, and left of `x` by as
much of the cell as lies below the baseline. A printer agrees at all four (§18).

**The frame a printer places characters by is not quite the box they print
in** (`geometry.Placing`, worked out by `TextElement.placed_in`). Upright and
by `^FO` the two start at the same corner, so nothing shows; turned, `^FO`
names another corner of that frame, and the characters stand off the point by
the difference. As read off a printer (§18):

- in a bitmap font, and for `^GS`, the frame holds the gap after the last
  character as well as those between, and `^FP`'s added gap in any font: at
  `I` the characters start that far right of `x`, and at `B` that far below `y`
- in font 0, `P` to `V`, and any other scalable font, it is one dot short along the line
  and one down it: turned characters start a dot nearer the point at `R`, `I`
  and `B`
- a column (`^FPV`) or a reversed line (`^FPR`) is in a frame as wide as the
  font's own width, whatever its characters take
- a `^FB`'s frame holds every line it has room for, printed or not. Turned to
  `R` by `^FO`, one line in a block of three starts two lines' depth further
  from `x`. Right justified, at `R` it stands a further line spacing left of
  `x`, and at `B` it is the top of the last line that is on `x`
- `^FT` names the baseline of a `^FB`'s **last possible line** - the manual:
  "from bottom to top" - and a `^TB`'s bottom edge
- in a bitmap font, and for `^GS`, the dot `^FT` names is one of the
  characters' own: the row above the baseline, and at `I` and `B` the first
  column of the line. In a scalable font it is the row under them.

A field nearer the edge of the label than an `^FO` can put it - a coordinate
cannot be negative - is written so that it prints there all the same: a `^FB`
with room for lines it does not have is written with only those it has, and
otherwise the field with an `^FT`.

**A bar code's `^FO` and `^FT` name its bars**, never the line of text with
them. `^FO` is the bars' top-left corner, or top-right when right justified,
at every turn, so a line printed above upright bars, left of bars at `R` or
above bars at `I` lies outside the point the file gave, and the element's box
starts that much before it. `^FT` is the start of the bars' last row, turned
with them as text's baseline is: the bars stand on it upright, lie right of it
at `R`, below and left of it at `I`, and left of and above it at `B`. The dot
named is in that row, so upright the bars end one dot below `y`. The matrix
codes, which have no line, are placed the same way, all but the QR code
(above). Both are measured from the box each time (`geometry.symbol_box`), so a
bar code whose height or line is edited is written where the canvas shows it.

Three things a printer does with that point are its own, and are followed:

- Right justified, `^FO` names the dot after the bars, but the bars' own last
  column at `R` - and at `B` for a TLC39 - so they stand a dot further right
  there. An Aztec's and a `^BR`'s never do.
- An Aztec or a `^BR` placed by `^FT` has the dot named in its last column where the point
  is at that end of it, at `I` and `B`, and in its last row at `R` when right
  justified.
- A **MicroPDF417** is placed by a box 35 modules wide whatever its own width,
  or 69 for mode 0, `^BF`'s default (`micropdf417.placed_width`). Upright and
  left justified that changes nothing. Turned to `I` or `B` by `^FO`, or right
  justified, it stands off its point by the difference: a mode 7 one, 55 modules
  wide, right justified reaches 20 past it. Mode 0, 38 wide, can so be nearer
  the edge of the label than any `^FO` puts it, and is written with an `^FT`
  there.

The gap between that point and the element's top is **kept on the element**, and
a save writes the `^FT` back. Normalising it to an `^FO` would be simpler, but
that rewrites the field every time such a label is opened and saved, as a point
worked out here in place of the one the file gave.

**A symbology that cannot be drawn is dropped, not redrawn as text.** `^B4`
and the rest still reach the text branch's own trap otherwise, so a QR
code sixty dots tall would arrive as nine-dot text holding its data, and save
that way. The label gaining something that was never in it is worse than
losing the barcode, which the load warning names either way. `^B3`, `^BE`,
`^B2`, `^BS`, `^BQ`, `^BD` and `^BF` used to be dropped the same way; they are real
symbologies now (§3.3) and reach the barcode branch instead. Which commands
those are is `zplcore/symbology.py`'s catalogue, which is also what the load
warning's own list of modelled commands is built from - so a symbology cannot
be added without the warning learning about it at the same time. `^GS` fell
into the same trap without being a `^B` command at all - `^GSN,50,50^FDA`
arrived as nine-dot text reading "A" - and was dropped with them until it
became an element of its own (§3.3).

**Read the source as commands, not as lines.** A ZPL command is a caret (or
tilde) plus exactly two characters, and its parameters run to the next caret -
wherever the newlines happen to fall. Real ZPL routinely puts several commands
on one line (`^FO45,50^BY3`), and a port that scans line by line will silently
lose every command that does not start one. Two characters is also what makes
the font family fall out for free: `^A0`, `^AF` and `^A@` are one command whose
second character is the font.

A `^FO` opens a field and `^FS` closes it; everything between is gathered, and
the element type is decided once the whole field has been read rather than at
the first command that looks decisive - otherwise a `^FB` sitting between the
font and the data loses the element.

**The field origin is printer state, not part of one field.** It survives
`^FS` and goes back to 0,0 at `^XA`, so a field with no `^FO`/`^FT` of its own
opens at the last one set, as soon as a command that belongs to a field
arrives. The manual's `^IS` example (page 243) prints both cases: its border
has no `^FO` before it, and `^FDARTICLE#^FS` lands at the `^FO15,180` an empty
field before it set. Opening fields only at a well-formed `^FO` dropped every
command up to the `^FS`, silently, and the next save or print made it
permanent. Two refinements keep this from inventing fields:

- A `^FO` that meets a field with only its font, symbology or flags so far
  places that field rather than ending it, so `^BCN,80^FO10,10^FD123^FS` is
  one barcode. A field that already has data, a box or a graphic has lost its
  `^FS`, and ends there as before.
- `^FN#^FD` with no origin of its own is a value for the fields of that
  number - the whole of a recall call after `^XF` - and is not also built as
  a field.

A save writes every such field with its origin spelled out, which prints the
same.

**A coordinate `^FT` leaves out is where the last field ended.** *"When a
coordinate is missing, the position following the last formatted field is
assumed"* (page 200), which is how ZPL strings fields along a line. The
manual's own example is `^FT10,200^A0N,30,20^FDACME ^FS` followed by four
fields placed by `^FT` alone, and it prints `ACME ™ Summer Clearance Sale`
along one baseline. Reading the missing coordinates as 0, as `^FO`'s are, put
four of its five fields above the label's top edge, and a save wrote them
there as `^FT0,0`.

After a line of text or a `^GS` it is at the
line's end: for an upright line, its right end on its baseline, whatever its
justification - and after a `^GS`, past the gap that follows its last
symbol, as after every symbol before it. A line that runs another way - turned by `^A`, or top to bottom
or right to left by `^FP` - carries on the way it runs. What anything else
does was read off a ZT410 (`tests/fixtures/pen.json`, §18):

| After | Placed by `^FT` | Placed by `^FO` |
|---|---|---|
| Box, circle, ellipse | its other end: its width along from the point | its `^FO`, not past it |
| Diagonal line | the same, and its thickness less a dot further | its `^FO` |
| Bar code, `^XG`, `^IM` | its other end, on the line the `^FT` names | its other end, on its bars' last row |
| QR code | past the margin that fills it out to a multiple of 8 modules | the same, but on a row counted from the top of the label: that filled height less a dot |
| MaxiCode | its other end; right justified, the point itself | its `^FO` |
| TLC39 | up at the end of its MicroPDF417 | its `^FO` |
| `^GF` | its other end, on its own last row | wherever it was before: the `^GF` does not count as a field |
| Right justified block | its other end | the same; on the frame's edge at `I` and `B` |

A right justified field's other end is back to the left, or whichever way a turn
takes that. A bar code's line of text is not part of its run. Only characters
were taken to move the pen on before, so a field strung after a bar code was
drawn on top of it.

In the file, the last field is the last one sent to the printer, so a
hidden one (§6.6) is skipped, and before the first the pen is at the label's
own top left corner, whatever `^LH` and `^LS` say. Each coordinate follows on its own: `^FT,300` takes x from the
chain and puts the baseline at 300. A field with no origin of its own after
such an `^FT` follows too, since the running origin it opens at is that
`^FT`.

**The chain is kept, not resolved.** A field that follows is written back
without the coordinates it left out, so the printer goes on putting it after
whatever the field before it becomes - and the design follows too: both
canvases catch every follower up as they paint, and a save does the same
first, so lengthening `ACME ` moves the four fields after it on screen as it
will on the label. Writing the coordinates in would pin each field wherever
this designer measures the text before it to end, which is an estimate (§3.3),
and bake that into the file: the reason `^FT`'s baseline offset is kept rather
than normalised, above. A coordinate stops following once the field is moved
on its own (§5), and is written where it was put; moved with the field it
follows, or rescaled with the label, it goes on following.

**A field follows one field, not whichever comes before it.** Once the field
it followed stops coming right before it among those sent to the printer -
brought forward or to the front, sent back, deleted, cut, hidden, or with
another put between them - it stays where it is and is written there, while
every field after it goes on following its own. Following the new field
moved it, and after a first field was brought to front, deleted or hidden,
the four others in the manual's example went to a
baseline at 0, above the top edge, and printed there too. Undo puts the
chain back along with the field. A copy is not the field it was copied from,
to anything that follows that one. Fitting `^LH` to
the elements (§11) passes over a coordinate that follows, since it is not
written: a first field that follows nothing sits on the home, its box above
it, and fitting the home to that box moved where the next open found it.

Parsing is deliberately tolerant: an unrecognised command is skipped rather
than treated as an error, and missing parameters fall back to the defaults in
§3.3. Because a save rebuilds the file from the model, anything skipped is
gone once the user saves, so on load the application lists the print-affecting
commands it could not model.

**Control-character redefinition is honoured on read and normalised on
save.** `^CC`, `^CT` and `^CD` (and their `~` twins) move the format prefix,
the control prefix and the parameter delimiter - `^`, `~` and `,` - for every
byte that follows, and the tokeniser knows only the defaults. Rather than
teach it, and every parameter split after it, a label that moves a character
is rewritten once, before anything reads it, into the label it would have
been with the defaults: commands are re-spelled with `^` and `~`, delimited
parameters with `,`, and the redefinitions themselves are left out. The
rewrite runs ahead of the tokeniser at every entry that takes file text -
parsing, the load warning's own scan, and the file-chooser preview - and a
text holding none of the six default spellings is not scanned at all, since
the first redefinition can only ever be spelled with the defaults.

The scan follows the tokeniser's own rules so that its output tokenises as
the printer would have read the file: a prefix starts a command only when
two name characters follow (a bare `~` in `^FC%,#,~` is data), parameters run
to the next format prefix or command-starting control prefix, and the
characters in force are tracked from the start, so the restoring command,
spelled with the *new* character (`^CC/` … `/CC^`), is found and dropped
too. The delimiter is never rewritten inside `^FD`, `^FV`, `^FX` or `^FN`,
whose parameters are text, and only in the leading counts of `^GF`, `~DG`
and `~DY`, whose payload follows them.

Field data is the one place the rewrite is not a substitution. The point of
`^CC` is to put a literal `^` in a field, and once `^` is the prefix again
that byte would end the field, so any default character the data holds
*while it is not in force* becomes the `^FH` escape for it (`_5E`, `_7E`) -
under the field's own indicator if it has a `^FH`, otherwise under `_` with a
`^FH` supplied ahead of the `^FD`, in which case any `_` already in the data
is escaped as well (`_5F`) so the new indicator cannot invent an escape. A
`^FX` comment gets a space for each such character instead; its content is
not modelled and a `^` in it would end it early.

On load the application then reports the redefinitions as written
(`^CC/, /CC^`), saying the label has been read with them in force and that
saving writes the standard characters in their place and leaves the
redefinition out, so the saved file prints the same label but no longer
changes the printer's control characters. The ordinary unsupported list
follows as usual, computed on the rewritten text, so it names what is really
there.

**A file of several labels is read onto one, and the user is told.** Every
`^XA`…`^XZ` in the text lands on the same document. That is right for a format
that only sets the printer up, such as the one ZebraDesigner writes ahead of
each label, whose `^MN` and `^PR` belong to that label. It is wrong for two
that each print: their fields end up on top of each other, one `^PW`, `^LL`
and `^PQ` is kept between them, and a template stored with `^DF` comes back
as one that recalls itself. Every command involved may be one the model
holds, so the unsupported list has nothing to say about it. On load both
frontends therefore count the formats that have something to print, store or
recall (`parser.count_labels`), and above one they say how many labels were
opened as one and that a save writes that one in their place
(`workflow.warn_several_labels`). This comes after the encoding notice and
ahead of the other two. A file with one such format says nothing, whatever
set-up formats are around it. Pasting several labels puts all their elements
on the current one and does not warn, since that label's own size and copies
stay as they were.

Before parsing, `^FXDESIGNER_NOPRINT` payloads are decoded and expanded back
into the line stream in place, preceded by a marker, so hidden elements keep
their z-order position.

**A marker ahead of a field is used up by that field, whatever it builds.** The
no-print marker and the group marker both flag "the next field"; a field that
turns out to be one the model cannot hold (§3.3) consumes them all the same, so
neither can fall through to the supported field after it and hide or group one
the file never meant. Only a marker the `^FO` has not yet followed is carried.
A group marker whose value is not a comma-separated list of integers is
ignored as a whole; duplicate ids in a hand-edited file simply mean the same
group; a path that disagrees with another member's — the same id at two depths
— is kept as it is, since selection and units go by the outermost id and at
worst such elements do not group, and the next save renumbers what is
consistent and drops what is not a group; members a file leaves scattered
through the z-order are not moved on load (the file opens as it is), and are
gathered into one run the first time their depth is changed (§6.2).

**Restoring an image**, in order of preference:

1. the original file, if `^FXDESIGNER_PATH` still exists on disk
2. the embedded JPEG preview - for a cropped image, or one from a PDF,
   always, since it has no path: the kept part at its printed size, with
   nothing left to widen a crop into
3. decoding the 1-bit `^GF` data, in any of the encodings of §8.1 (the only
   option for ZPL from other tools)

**Its width is its own, not the `^GF`'s.** `^GF` rows are whole bytes, so a
203 dot image is sent 208 dots wide. The embedded preview is saved at the
element's own width, so a file this designer wrote says what that was, and
the image reopens 203 wide rather than stretched across the padding. A `^GF`
with no preview - from another tool - is the whole raster it prints, at
`bytes_per_row × 8`.

**Its dots are the `^GF`'s until it is resized or replaced.** The source -
the original file, or the preview, which is a JPEG and lossy - is what a new
size is dithered from, but the bitmap the file already sends is kept as what
prints at the size it was saved, so a label that is only opened and saved
writes the same dots.

### 8.4 The clipboard

**What Copy puts on the clipboard is ZPL**, as plain text: the copied elements
written out as a label of their own, exactly as §8.1 writes one, at the size,
resolution and document font of the label they came from. So a copy reaches
another window of this program, the other frontend, a text editor or the
Printer Console (§10.6), and Paste reads it back with the parser Open uses —
which is also what lets ZPL from anywhere be pasted in. A copy carries:

- the `^FXDESIGNER_DPI` line, so a paste into a label for another head
  resolution knows what the dots were drawn for (below)
- each element's group marker, its path cut down to the groups wholly inside
  what was copied (§6.2), and a hidden element's no-print block
- `^CI`, `^CW` and `^FL`, since a field may be written in the encoding one
  names or call a letter only one defines

and leaves behind everything that belongs to the label rather than to an
element on it: `^LH` and `^LS` (an element holds its absolute position, so a
copy is written against no home at all and lands at the same absolute place),
the flips, `^PQ`, `^CV`, the printer's settings, a stored format and its
recalls, and `^IL`/`^IS`.

**Paste takes elements, and the font table, and nothing else.** A `^CW`
letter a pasted field calls, and this label neither assigns nor calls itself,
is added to it. The table is written once, at the top, so it reaches every
field on the label: a letter this label already assigns keeps its own
assignment, and one its fields call as a built-in font (`^AA`, say) is not
reassigned under them, since the label's other fields print with it. A letter
no pasted field calls is not brought at all — it could reach only this label's
own fields, and a box copied from a label with `^CWA` once turned every `^AA`
field here into that font. Every other label-level command in the pasted
text — `^DF`, `^XF`, `^IL`, `^IS`, `^PQ`, `^CV`, `^PR`, `^MD`, `^MM`, `^MN`,
`^MT`, `^LT`, `^PO`, `^PM`, `^LR` — is left out, and the status bar names what
was, after anything a save could not keep either (§8.3's list): *"Pasted 4
elements - left out ^PQ, ^B4"*. A status line rather than the load's dialog,
because nothing is lost: the text is still on the clipboard.

**A paste that meets a font letter or a field number meaning something else
here says so.** A pasted field calling a letter this label kept prints in this
label's font, not the one it was copied in: *"Pasted 1 element - kept this
label's font Z"*. A pasted `^FN` field whose number a field here already
carries under another name or other data now shares that field's data, which
is ZPL's rule for a number: *"Pasted 1 element - shared field 1 with this
label"*. It is not renumbered: the number is what the program recalling the
format sends data to, and a field copied within one label shares it on
purpose — so the same field pasted again, name and data alike, says nothing.

**A paste keeps the physical size of what it pastes.** Text whose
`^FXDESIGNER_DPI` differs from this label's is scaled by the ratio of the two,
about the label's origin — the rule §11's Rescale applies, without the prompt,
since a paste at the wrong head's dots is never what a paste means — and the
status bar says so: *"Pasted 1 element - rescaled from 300 to 203 dpi"*. Text
that records no resolution is taken dot for dot. That is not §11's rule for a
file, which assumes 203: a file is opened on its own, whereas a paste is into
a label whose resolution the person pasting already knows. A MaxiCode is the
exception either way: it has only the one size a printer prints it at, so it
is re-drawn for this label's head (§3.3) whatever the text records.

---

## 9. Printing

**File → Print…** opens the Print window (§7.3) on the label's print
settings, naming the printer in effect; its **Print** button applies them and then prints
as below. **File → Quick Print** prints as below at once, with the settings
already in force.

1. Check the label's fonts against the printer (§10.3). If the user cancels,
   stop and report "Printing cancelled".
2. Open the connection: a TCP connection to the configured address and port
   (10 s timeout), or the USB printer's node (below). On failure, show the
   error and stop.
3. Send the document's ZPL as UTF-8 bytes and close the connection.

**`^LH`, `^LS`, `^PO`, `^PM` and `^LR` are always sent explicitly in step 3,
whatever their value.** A real printer keeps these five after the job that set
them — `^XA...^XZ` does not reset them — so a label with no home or shift of its
own, that does not invert, mirror or reverse-print still sends `^LH0,0`, `^LS0`,
`^PON`, `^PMN` and `^LRN`, clearing whatever an earlier job (from this app or
elsewhere) left in effect. After another job's `^LH30,20` a ZT410 put every
field of a label that sent no `^LH` 30 dots right and 20 down, and after its
`^LS25` 25 left. A home saved at the printer is overridden the same way: what
prints is what the design shows. `^LT` is not stated, being the printer's own
adjustment (§11). A saved `.zpl` file is never sent to a printer and has no such
state to correct, so Save keeps omitting them at ZPL's own default (§8.1).

**`^CV` is sent explicitly for the same reason.** The manual: *"Once turned
on, the ^CV command remains active from format to format until turned off by
another ^CV command or the printer is turned off."* A label that does not ask
for code validation therefore sends `^CVN`, and one that does sends `^CVY`;
Save writes only the latter.

**`^CI` is stated for the same reason.** The manual: *"We recommend that a ^CI
command (or Unicode BOM) is included at the beginning of each ZPL script. This
is important when ZPL scripts with different encodings are being sent to a
single printer."* A job left on `^CI6` would print this label's `[` as `Ä`. So
a label that carries no `^CI` sends `^CI28` — the bytes sent are UTF-8, and
under it ASCII is ASCII — while one that carries a `^CI` sends that one, and
one holding non-ASCII sends `^CI28` either way (§8.1). Save writes `^CI28`
only in that last case, so an ASCII-only file stays as it was. A field that
would not print as it is under `^CI28` - a QR code or text with a `\` in it,
say - is sent with a `^CI` of its own, and `^CI28` stated again after it (§8.1).

**`^PR`, `^MD`, `^MM`, `^MN` and `^MT` are sent as the label carries them, and
not otherwise.** They are sticky at the printer too, but none has an "off" to
state: the speed, darkness, print mode and media a label does not set are the
printer's configured ones, which belong to whoever set the printer up. So Print
sends exactly what Save writes, and the Print window's **Printer's setting** is
how a label stops carrying one.

If the label carries a `^PQ`, it is sent as part of that ZPL like any other
command, and the printer prints that many copies itself — this step does not
loop the send.

Elements with `print_enabled` false are sent as `^FXDESIGNER_NOPRINT` comments
rather than as fields, so the printer ignores them.

**File → Choose Printer… chooses the printer for this session, and for later
ones only when asked.** It changes the connection and DPI that step 2 above
uses, for every print from then on; its **Save as the default printer** box,
unticked each time it opens, also writes them to settings.ini (§13), and
otherwise the next launch starts back on the persisted default. The Print
window's Change… opens the same window. If the DPI changes, it runs the
rescale prompt (§11), since a label's dot geometry has to stay consistent
with whichever printer will render it.

### A printer on USB

The printer is a network one or a USB one, chosen in Choose Printer
(§7.3), and every request follows it:
printing, the pre-print check (§10.3), Upload Template, Test Connection and the
printer's windows (§10.4-10.7). Firmware Update has its own choice (§10.8).

**A USB printer is the kernel's printer node, `/dev/usb/lpN`,** which the
`usblp` driver makes for it, and it is **remembered by its USB serial number**,
not its node. The kernel numbers the nodes in the order printers appear, so a
printer that restarts or is plugged in again can come back under another one;
the serial number goes with the printer. A printer with no serial number is
remembered by its name, the lowest node winning when two share it. The node is
looked up each time something is sent.

The **Printer** list names each USB printer present by the manufacturer and
model in its IEEE 1284 device ID, with its node, `Zebra Technologies ZTC
ZT410-203dpi ZPL (lp2)`. The printer in use stays in the list when it is not
plugged in, as `(not connected)`, so opening the window never loses it.
**Refresh** looks again. With no USB printer to choose, OK and Print say so
rather than accept USB with nothing behind it.

**A printer on the bus with no node** is listed as `(no usblp driver)`. A print
system's own USB driver - a CUPS backend - detaches `usblp` to talk to a
printer itself, and one that never attaches it again leaves the printer
plugged in and working but with no node. Attaching it again needs root, so the
error says how instead of trying: `echo <interface> | sudo tee
/sys/bus/usb/drivers/usblp/bind`, naming the printer's USB interface. On Ubuntu
this happens when a new printer is plugged in: system-config-printer's udev
hook probes it through every CUPS backend to set up a print queue, and the
desktop then reports a **missing printer driver** if CUPS has none. Nothing
here needs one - ZPL goes to the printer as it is - and a CUPS queue for the
printer would hold its port while it prints.

**The node belongs to a group** (`lp` on Debian and Ubuntu); a user outside it
is told which group to join, read from the node's own ownership. **usblp lets
one program hold a node at a time**, so a request that finds it held - by the
Status window between refreshes, or by CUPS - waits for it within its own
timeout, and then says it is in use. Before a request whose reply is read,
whatever the printer is still sending from an earlier one is thrown away:
over the network a late reply dies with its socket, but on USB it would be
read as the start of the next.

**These are reported in their own words**, not as "could not reach the
printer": not connected, no driver, no permission and in use each have
something the user can do, and the queries behind printing and the printer's
windows let them through where any other failure reads as unreachable.

### Printer wire formats

| Purpose | Payload | Reply |
|---|---|---|
| Print | the ZPL document | none |
| List fonts | `^XA^HW<d>:*.TTF^XZ`, once per drive (`R:`/`E:`/`B:`/`A:`) | object names, parsed as `<name>.TTF` (up to 8 chars of `A-Z 0-9 _ -`), kept as `<d>:<NAME>.TTF` |
| Upload font | `~DY<d>:<NAME>,A,TT,<size>,<size>,` followed by the raw font file bytes | none |
| Delete font | `^XA^ID <d>:<NAME>.TTF^FS^XZ` (no space) | none |
| Query resolution | `~HI` | model, firmware and head resolution in dots per mm |
| Fault flags | `! U1 getvar "zpl.system_status"`, else `~HQES` | error and warning flag groups, as eight hex nibbles each |
| Printer state | `~HS` | three `<STX>`-wrapped strings - see §10.7 |
| RAM | `~HM` | total, maximum and available RAM in kilobytes |
| Flash | `! U1 getvar "memory.flash_size"` / `"memory.flash_free"` | byte counts |
| Uptime | `! U1 getvar "device.uptime"` | `00 days 02 hours 45 mins 30 secs` |
| Wear | `! U1 getvar "odometer.total_print_length"` / `"odometer.headclean"` / `"odometer.headnew"`, else `~HQOD` and `~HQPH` | a distance in the printer's own units |

Reads use a 5 s timeout to first data, then a short 0.5 s timeout between
chunks, since a printer that has started answering sends the rest promptly.

**A printer that does not answer must be distinguishable from a printer that
answers "nothing".** An empty font list means the printer has no fonts; no
reply at all means it could not be asked, and the two lead to different
prompts. The same applies to the resolution query, where no answer must leave
the user's manual setting alone rather than substituting a guess.

---

## 10. Fonts

### 10.1 Which fonts can be used

Only installed **TrueType** (`.ttf`) families. OpenType, Type 1 and TrueType
collections are excluded deliberately: they cannot be uploaded to the printer,
and offering them would produce labels that print in a substitute face. Where a
family ships several faces, prefer the one styled regular / book / roman /
normal.

Font lookup by family name must be exact. Do not fall back to the platform's
"closest match" service, which always returns something and would silently
substitute a different font for a name that is not installed.

### 10.2 Printer object names

A font stored on the printer is `<device>:<NAME>.TTF`. The device is the
**Font memory** setting (§10.4.1) for a font this designer assigns, and
whatever the file said for a font a loaded label named. `<NAME>` is derived from
the font's filename: uppercased, non-ASCII dropped, every character outside
`[A-Z0-9_-]` removed, truncated to **8 characters**. Empty results become
`FONT`. Any character outside that set would corrupt the `~DY` header and every
`^A@` reference — a space in a family like "Catrina Demo" is the common case.

Truncation makes collisions easy (`DejaVuSans` and `DejaVuSans-Bold` both give
`DEJAVUSA`), so a name already in use within the same label gets a numeric
suffix instead of overwriting. The suffix is only for a *different* file: a
font file already used in the label gives its own name again, never a second,
suffixed one.

**A name map overrides deriving.** A `font_names.ini` in the extra font folder
lists `NAME = file` lines (a file relative to that folder, or absolute), read
whether or not fontconfig works:

- A mapped file's name is its mapped name, whatever else the label uses.
- A mapped name is reserved: no other file derives to it; such a file takes the
  numeric suffix instead.
- Mapping a name back to a file uses the map alone for a mapped name. If the
  mapped file is missing the name resolves to nothing — it never falls back to
  deriving, which would pick whichever face happens to truncate to it.
- A line with a name outside 1–8 of `[A-Z0-9_-]` (uppercased first), a file
  that is missing or not `.ttf`, a name already mapped, or a file already given
  a name is skipped; the first entry wins. Local Fonts lists the map, and every
  skipped line with its line number.
- When a map is loaded, the text editors offer **Printer names…** and the
  printer's font manager **Upload by name…**, choosing a face from the map by
  name. (The family chooser can't tell faces of one family apart.)

**A path a file named is written back as that file gave it.** `^A@`'s fourth
parameter is `d:f.x` — drive (`R:`, `E:`, `B:` or `A:`, defaulting to `R:`, not
`E:`) then name then extension (`.FNT` a bitmap font, `.TTF` TrueType, `.TTE`
TrueType Extension). Only the name used to be read, and `E:`/`.TTF` assumed on
the way out, so a font held anywhere but `E:`, or in any format but TrueType,
was silently rewritten into a *different object* and then saved that way; a
path naming no drive lost its font reference altogether. The whole path is
carried now, case included, so a label goes back naming the font it named. The
name is still uppercased and stripped of drive and extension for *lookup* —
that is what the renderer's font registry, the search for a local `.ttf` and
the collision check above are keyed on. Uploading is unaffected: a font this
app stores still goes to `E:` as a `.TTF` (§10.4), wherever a label says its
fonts live.

**An `^A@` with no path means the last one that gave one.** "Once a value for
`^A@` is defined, it represents that font until a new font name is specified
by `^A@`." So `^A@N,20,20` after `^A@N,30,30,E:FOO.TTF` is FOO too, and a save
writes that path on it. It does not make FOO the default for fields with no
`^A` at all - that is `^CF`'s job, and the manual gives `^A@` no such role.

A saved `.zpl` records only the object name and its path, never the font file.
On load, a mapped name is its mapped file; any other name is mapped back to
an installed `.ttf` by deriving each candidate's object name and comparing. Because truncation is lossy, several faces can match;
prefer the family's canonical face, then the shortest filename, so the base
face wins over Bold/Italic. A label saved with a bold face may therefore reopen
in the regular face of the same family — what prints is unaffected, since the
printer only has the one object.

Everything that draws a label from its ZPL finds its fonts the same way: the
Open window's preview, an `^IS` snapshot, and `Label.render()` and
`Label.save_image()` in the Python API. So text is drawn in the installed font
and at the width of its box, whether or not a window has the label open. A font
chosen in the open window is known by its file and is used first. A font that is
not installed is measured and drawn in DejaVu Sans (§3.3).

The editors' **Font** row shows the font's family, `NAME (not installed)` for a
font the label names and this machine does not have, or `Default`. **Clear**
takes a field's own font away. A field that was read from an `^A@` goes back to
font `F`, which new text is in: left as an `^A@`, it would name no font and
print in whichever one the last `^A@` named.

### 10.3 The pre-print check

Fonts are recorded when chosen and uploaded only at print time, so picking a
font never blocks on the network.

Before printing, collect the font objects the label uses — as full
`<d>:<NAME>.TTF` specs, not bare names, since the same name on two drives is
two objects and only the one a `^A@` actually names will be used. If none
(built-in fonts only), print. Otherwise ask the printer what it has and
compare. A barcode's `^A@` counts when its interpretation line prints, and not
when there is no line to print in it:

| Situation | Prompt | Buttons |
|---|---|---|
| Printer did not answer | "The printer could not be asked which fonts it has." | Cancel (default), Print Anyway |
| Fonts missing, source files known | Lists the missing `<d>:NAME.TTF` objects, naming the drive each is wanted on | Cancel, Print Anyway, **Upload & Print** (default) |
| A drive could not be read | Fonts wanted there are **not** counted missing; the prompt names the drive and says they went unchecked | as above for whatever else is missing |
| Fonts missing, source unknown (loaded from a `.zpl`) | Same, each marked "(source file unknown)" | Cancel, Print Anyway |
| Nothing missing | — | prints |

"Upload & Print" uploads each font it can to the drive its own `^A@` names —
not all to one — then prints; a failed upload aborts. A font the printer holds
on a *different* drive from the one the label names counts as missing: the
printer would not find it either, and would fall back to a substitute.

### 10.4 Printer font manager

Lists the font objects on the printer across `R:`/`E:`/`B:`/`A:`, each with its
memory type in a second column (§10.5's naming), with Upload… (choose an
installed family, then which memory to put it on), Delete (the selected
object, from the drive that row is on) and Refresh. When the printer is
unreachable it says so and disables Delete rather than showing an empty list as
if the printer had no fonts. `Z:` is not offered, for the reason Graphics does
not offer it either: `~DY` cannot write read-only factory content and `^ID`
will not delete it.

**Every manager's status line names the drives that gave nothing**, and words
an empty drive differently from one that could not be read — *"4 object(s) on
192.168.50.21 — nothing on B:; A: could not be read"*. A listing is merged from
one `^HW` per drive, so without this a drive erroring or falling silent
midway leaves a short list presented as a complete one. Empty drives go
unnamed when nothing at all was found: the count sentence has already said so,
and listing every drive after it reads as a fault rather than an empty
printer. The wording is built once in `zplcore/workflow.py` and used by both
frontends, so the two cannot drift.

Upload… opens on the **Font memory** setting (§10.4.1) but is not bound to it —
this is a manager, the same way Printer Graphics can store to any drive. A font
put somewhere other than the setting serves labels that already name that
drive, not ones this designer writes itself.

#### 10.4.1 Font memory

**Choose Printer's rows** carry a **Font memory** choice
alongside address, port and DPI: which memory a font *this app assigns* is
written to and uploaded to. It is a printer setting rather than a per-element
one because which memory a printer keeps its fonts in is a property of the
printer being deployed to, not of one field on one label — and a label that
genuinely mixes drives can only arrive by being loaded, in which case each
element already carries its own path (§10.2).

It is persisted with the other printer settings and **not** written into the
`.zpl`: a saved file already records the answer concretely in each `^A@`. A
value naming a drive outside `R:`/`E:`/`B:`/`A:` is ignored on load rather than
used, so a hand-edited settings file cannot point every upload at a drive the
printer has not got. Changing it moves every font this designer assigned in the
open label at once, and leaves loaded paths alone.

### 10.5 Printer object manager

**Printer → Objects…** lists every object stored on the printer — any of
R:/E:/B:/A:/Z:, any extension — with Store, Retrieve, Delete and Refresh,
same status handling as the font and graphic managers. Where the font and
graphic managers scope their `^HW` request to `E:*.TTF` and `*.GRF`
respectively, this one is unscoped (`d:*.*`) on purpose: the point of this
manager is to surface everything the printer is holding, including objects
neither of the other two recognizes — a saved format, firmware/config
housekeeping, a printer's own WML front-panel menu, anything another tool
put there. `Z:` is queried here but not by Graphics: it is read-only
factory content (a default WML menu, an RFID recipe file), not somewhere a
user's own graphic would ever be stored.

Like every printer window it works on the printer in effect (§9), network
or USB, so the way to a USB printer's objects is File → Choose Printer….
Its status line therefore ends, after a listing, an unreachable printer or a
USB port problem alike, with `workflow.OTHER_PRINTER` on a line of its own:
"To use another printer, choose it in File › Choose Printer…". On its own
line so it never runs on from advice that ends in a command to copy.

Each object is listed with its full `d:NAME.EXT` spec and, in a second
column, the memory type that device letter names in words — DRAM, Flash,
PCMCIA card, Compact Flash — since a bare `R:`/`E:`/`B:`/`A:` says nothing
to a user who has not memorised the letter designations. The names are the
ZPL manual's own (Table 67, *Letter Designations for Different Memory
Options*), which are the assignments a printer defaults to when reset to
factory defaults; a given unit can have different ones assigned, shown on
its printer configuration label, so this column reports what a letter means
by default rather than claiming what it must mean on that printer. `Z:` is
absent from that table and is named as read-only Zebra content, matching
the manual's own description of `Z:*.*` as copyrighted files that cannot be
transferred — the same read-only nature behind Delete being withheld for it
below. The same letter→name map labels the device choices in the
stored-graphic editors, so a memory type is named identically wherever it
is shown.

Store and Retrieve both exist here, unlike Upload in the font and graphic
managers, because both have a genuinely generic printer command behind
them. Store sends `CISDFCRC16`, which writes an arbitrary local file to the
printer's `E:` drive verbatim — the only device it supports, so its prompt
asks only for a name and extension, never a device — with CRC and checksum
both sent as `0000`, which the command documents as skipping that field's
validation entirely, rather than risk a wrong implementation of an
under-specified checksum silently failing every upload. Retrieve sends the
`file.type` Set/Get/Do command, which hands back a named object's bytes
verbatim regardless of what kind of object it is, and offers them for
saving to a local file exactly as retrieved, no decoding attempted. Neither
`~DY` nor `~DG` — the font and graphic managers' own Upload — is generic
this way; each is locked to its one format.

Object names round-trip through this manager exactly as the printer gives
them, never forced to upper case the way the font and graphic managers
force theirs: those two only ever create upper-case 8.3 objects, but a
`CISDFCRC16`-stored object is not necessarily one (the command's own manual
examples are lower case), and `file.type` retrieval is case sensitive — a
name normalised the wrong way would silently stop matching the real object.

Delete sends `^ID`, the same extension-agnostic command the font and graphic
managers already use, and asks for confirmation first, same as Graphics —
except for a `Z:` object, where Delete is unavailable: `^ID` does not reach
that device at all and silently ignores a target there, so the control is
withheld rather than let a click report nothing and change nothing.
Deleting an object that `graphic_store`'s local cache also has pixels for
(see §18) clears that cache entry too, so a `^XG`/`^IM`/`^IL` already on the
canvas cannot go on showing pixels for an object the printer no longer has.

### 10.6 Printer console

**Printer → Console…** is a free-form send/reply dialog for whatever the
type-specific managers above don't cover - one-off diagnostics like `~HS`
host status or `~HI` host identification, or an SGD `getvar`/`setvar` not
wrapped by any manager. Text is sent to the printer as typed, with no
`^XA`/`^XZ` wrapping added, so both immediate commands and full label
formats work unchanged. The one addition is a CR LF when the text does not
already end in a line feed: an SGD command is unfinished until a space or
line ending follows it, and a ZT410 holds an unfinished one until the next
send, answers it there, and discards that send and the one after it - so a
`getvar` typed without Enter showed `(no reply)`, and the `setvar` sent
next showed the getvar's answer and was never applied. A CR alone did not
finish one; ZPL ignores the line ending. The log shows the text as typed,
without it. Whatever the printer writes back is shown beneath
it in a scrollback log, or `(no reply)` if nothing came back before the
same timeout the other managers use. A reply that is not valid UTF-8 (e.g.
the bytes of a retrieved object) is shown with replacement characters
rather than failing - this is a diagnostic view, not a retrieval path;
Objects → Retrieve already exists for getting bytes back losslessly.

### 10.7 Printer status

**Printer → Status…** reports what the printer says about *itself* — the faults
it is raising, what it is working on, how much memory is left, and how its head
is wearing. It is the diagnostic counterpart to the three managers above: they
answer "is my font there", this answers "why did that not print". The host
machine is deliberately out of scope; nothing here reports the designer's own
CPU or memory, because neither explains a label.

**The fault flags are asked before `~HS`, and that order is the feature.** The
ZPL manual states that the printer *"will not send a response to the host if the
printer is in one of these conditions: MEDIA OUT • RIBBON OUT • HEAD OPEN •
REWINDER FULL • HEAD OVER-TEMPERATURE"* — the five states most worth reporting.
A panel built on `~HS` alone therefore goes blank exactly when something is
wrong. `~HQES` and the Set/Get/Do attribute `zpl.system_status` carry no such
restriction, so they are asked first and `~HS`'s silence is then presented as a
finding in its own right, with a sentence naming the five states. That sentence
claims the flags say *which* only when a flag was actually raised: **a full
rewinder has no flag in either table**, so a printer silenced by one reports
silence and all-zero flags together, and the note says so rather than sending
the user hunting for a fault the printer never reported.

**A distance is never converted or relabelled** — the odometer attributes
answer in both units at once (*"8560 INCHES, 21744 CENTIMETERS"*) and `~HQOD`
answers in whichever single unit `^MA` was set to, and either way the figure and
its unit are the printer's own, so they match what its front panel shows. Only
the punctuation is touched: the digits are grouped for reading, and because that
then makes the printer's own comma between the two halves ambiguous, the halves
are separated by a semicolon — *"8,560 INCHES; 21,744 CENTIMETERS"*.

**There is no printhead temperature anywhere in ZPL**, so none is shown. No
`getvar` reports one; `~HD`'s reply is documented only as a picture of a
terminal, with no field layout; `~HB` gives a head *voltage* and a battery
temperature, and only on mobile printers. Temperature appears solely as the
under/over **flags** of `~HS` and `~HQES`. Equally, a Zebra reports no processor
activity of any kind, so "what it is doing" is its **work state**: paused,
receive buffer full, formats queued, partial format in progress, labels
remaining in the batch, label waiting at the peeler, images held in memory —
each one field of `~HS`. Communications diagnostic mode is called out among
them, since a printer left in it (`~JD`) prints a hex dump of everything it
receives, which looks like a ruined label rather than like a mode.

**The report is split into what moves and what does not.** The specs — model,
firmware, resolution, uptime, wear — are asked once per refresh; the faults, the
work state and both memories are re-asked on an auto-refresh tick, because a
model number never changes and a head-wear figure does not move while anyone
watches.

**RAM and Flash are one section, and each is drawn as a bar.** They answer the
same question — how much room is left — and both move for the same reason: the
manual notes a downloaded graphic, font or saved bitmap comes out of RAM, and
Flash is where a font uploaded from this app actually lands (§10.4.1), so it is
the one that drops when someone uses Printer → Fonts. **The bar shows what is
*used* while its text says what is free**, which is the pair a disk gauge shows
and the pair someone deciding whether a font will fit needs. The fraction is
computed in the core, like the fault marks, so the two frontends cannot draw
disagreeing bars; a reading with no fraction has no bar. RAM is measured against
what the manual calls the maximum available to the user rather than against what
is installed, since firmware holds some of the latter back permanently and a bar
drawn against it would never fill and would read as healthier than the printer
is — what is installed is still shown as a plain row, being the figure on the
printer's own configuration label. The `^HW` fallback below carries no bar at
all: that footer gives what is free but never the total it is free out of, and a
bar drawn against a guessed denominator would be an invented figure rather than
a reported one.

**Where a figure can be had two ways, the Set/Get/Do attribute is asked first**,
and not because it is newer. `~HQ` is supported on the Xi4/RXi4, ZM/RZ, S4M and
G-Series; `zpl.system_status` and the odometer attributes on the ZT, ZD, ZQ, QLn
and iMZ ranges — two nearly disjoint generations, so neither is the other's
natural fallback. What breaks the tie is the cost of being wrong: an attribute a
printer has not got is refused with `?` *at once*, whereas an unsupported `~HQ`
sub-command is documented as *ignored*, which cannot be told from a slow printer
until the read times out. So the cheap-to-refuse form is tried first and the
`~HQ` form sent only if it gave nothing, and a printer of either generation
fills the panel without spending a timeout to discover which it is. The choice
is never cached: it would have to be keyed per address to be safe, and a cache
keyed on the wrong printer would defeat the session-printer change this window
deliberately follows. Free space is read the same way for the same reason —
`^HW`'s `bytes free` footer is the only *per-drive* figure ZPL offers, but it
must be sent per device and an unfitted drive answers nothing, so probing all
five would spend three timeouts per refresh on a typical printer;
`memory.flash_*` is asked instead, with a single `^HW E:` as the fallback.

**Three outcomes are kept distinct**, as everywhere else in this layer: a
connection that fails outright is "could not be reached" and costs one attempt,
not one timeout per command; a command that answers nothing is named in the
status line (*"— no answer to ~HS"*) while the rest of the report still stands;
and a printer that answers "no faults" is reported as healthy, never as silent.
A refresh that reaches nothing leaves the readings already on screen alone
rather than clearing them — a panel that empties itself when a printer is
unplugged loses the reading that would have explained why.

**Auto-refresh** is a checkbox and an interval, 2–300 s, default 5 s, not
persisted (§13): it is a property of a diagnostic session, not a setting. A tick
that arrives while a call is still out is **skipped, not queued**, so a printer
slower than the interval cannot build a backlog. Closing the window stops the
timer before abandoning the call in flight. **Copy** puts the whole report on the
clipboard as text rendered by the core, so both frontends copy identical text.

**`~JD`, `~WC`, `~WQ` and `^WD` are never sent** from this window: the first
puts the printer into communications diagnostics mode, and the other three print
a label instead of replying. A test asserts no payload contains them.

### 10.8 Firmware update

**Printer → Firmware Update…** shows the firmware version the printer reports in
`~HI` and sends it a new firmware file. The file is sent exactly as downloaded,
with no command wrapped around it; the printer flashes it and restarts, so
nothing comes back, and success means every byte was taken. The bar shows the
share sent, the time elapsed and an estimate of the time left. **Update** asks
every time, naming the file, its size and where it is going, because an
interrupted flash can leave a printer unusable. Cancel stops sending and says
the printer may hold part of the file.

**Connection** chooses where the printer is: the session's network printer
(`address:port`), or any USB printer this machine has, `/dev/usb/lpN`, named by
the manufacturer and model in its IEEE 1284 device ID. USB is the way in to a
printer whose network is not running: a Zebra in *forced download mode* -
powered on with a key held, to replace firmware the running printer will not
take - listens on USB, serial and parallel only. Changing the connection asks
the version again. The window opens on the session's printer: the USB one,
found by its serial number, when that is the one in use and it is plugged in.
**Refresh** lists the USB printers again first, keeping the chosen one by path, because the kernel numbers the nodes in the order printers
appear and a printer restarting into that mode can come back under another
number.

A USB printer node belongs to a group (`lp` on Debian and Ubuntu). A user
outside it is told which group to join, read from the node's own ownership,
as soon as the version is asked rather than only when an upload fails.

Either way, the printer may stop taking data for up to 60 s - it does while it
erases flash - before the upload is called stalled. A printer that goes away
only after every byte has been taken is restarting, not failing; one that goes
away earlier is a failure. On USB the upload also waits for the printer to take
the last write before closing the port, since closing would cut it off, so a
stall there is a failure even at 100%.

Whether to take a file is the printer's decision, and only its own display shows
it: a printer that refuses one says "Download failed" and goes on accepting and
discarding the rest, so this window sends to the end and reports it sent. A ZT410
running a special build did exactly that with a standard V75 file, then took the
same file over USB in forced download mode. **Help**, or F1, opens the
Firmware Update help page (§6.8): the connections, unpacking the `.zpl` from Zebra's zip,
forced download mode step by step with each model's buttons, and the `lp`
group. Help is left out of the busy row's blocked buttons, since it is most
wanted while an upload is going wrong.

---

## 11. Print resolution

The printer's resolution is a persisted setting (203, 300 or 600 dpi, default
203). It is editable from Label Size as well as from the printer rows of
Choose Printer, which offer the same choice: label size is entered in inches
but stored in dots, so the resolution is half of what the size means, and
having to leave for another dialog to change that half is how a label ends up
the wrong physical size. It can also be detected: the Test Connection button
opens the connection (§9) and then
asks the printer, mapping the reported dots per mm (6, 8, 12, 24) to dpi (152,
203, 300, 600) and filling the field in. A printer that does not answer, or
reports a resolution the application does not support, leaves the manual
setting untouched.

Label size is entered in **inches** and converted to dots with the current
resolution.

When a file is opened whose recorded `^FXDESIGNER_DPI` differs from the
printer's setting — or when the resolution is changed under an open design,
from either dialog — offer three choices:

| Choice | Result |
|---|---|
| Rescale (default) | Multiply the whole design by `printer_dpi / file_dpi`, preserving physical size |
| Keep Dots | Leave the dots alone; the label prints at a different physical size, which the prompt states in inches |
| Cancel | Leave the dots alone. It does not abandon the dialog the change came from — the resolution is still adopted and the design still stamped with it |

Rescaling multiplies positions, sizes, label dimensions, font height and width,
frame thickness and barcode module width, rounding to whole dots; text widths
are then recomputed from font metrics rather than scaled, and images re-dither
from their source at the new size. A MaxiCode is not scaled at all: whichever
choice is made, it is re-drawn at the new resolution at the one size a printer
prints it (§3.3), and an undo across the change brings it back at the new one. It is the one rule for scaling an element
that resizing a group (§5) applies too, there with a factor per axis and about
the group's anchor rather than the label's origin.

**A label with nothing on it is rescaled without asking.** There are no dots
to protect, and keeping them would make it another size on paper: 4 x 6 inches
at 203 dpi is 2.7 x 4.1 at 300. It is still a blank label of the same size, so
this is no unsaved change and no undo entry, and undo never goes back to the
old dots of the blank label itself.

**A file with no recorded resolution is assumed to be 203 dpi**, not the
printer's current setting. Adopting the printer's setting would stamp a guess
into the file on the next save — permanently mislabelling a 203 dpi label as
whatever printer happened to open it. When the assumption differs from the
printer, the prompt must say the resolution was assumed rather than read.

**From Label Size, the prompt governs the elements only.** The label itself
takes the size typed in that dialog, at the resolution chosen beside it, under
every answer — that size is the whole content of the dialog the user accepted,
so it wins over the one a rescale produced. The resolution is settled first, so
the prompt describes the design on the canvas rather than the one about to
replace it, and is skipped entirely when the resolution did not change.

**A rescale on load is an unsaved change.** Parsing a file is not an edit, but
a rescale is an answer the user gave, and it moves every element away from what
the file holds. Clearing the unsaved flag after it discarded that answer on
close without a word, and because the file went on recording the resolution it
was drawn for, **the same prompt returned on every subsequent open** — there
was no way to make it stop other than noticing that a save was needed. Keeping
the dots leaves the elements exactly as the file has them, so that answer
leaves nothing unsaved.

**A `^FN` field is a variable field, not an empty one.** `^FN#"a"` numbers a
field whose data the printer supplies at print time, optionally naming it with a
prompt in double quotes. In a stored format `^FN` stands where `^FD` would; in
the call that recalls one, `^FN` and `^FD` appear together to supply the data.
Field numbers are **document-scoped and shared** — ZPL's rule is that a field
carrying both `^FN` and `^FD` supplies its data to every other field with the
same number — so the values live on the document rather than on the elements.

Because that data can be declared *after* the field that uses it, the values are
collected in a pass of their own before any element is built. A recall call is
nothing but such declarations.

| Written | Opens as | Saves as |
|---|---|---|
| `^FN1^FS` | a field showing `«FN1»` | `^FN1^FS` |
| `^FN1"Ship to"^FS` | a field showing `«Ship to»` | `^FN1"Ship to"^FS` |
| `^FN1"Ship to"^FDAcme^FS` | a field showing `Acme` | `^FN1"Ship to"^FDAcme^FS` |
| `^FVtext^FS` | a field showing `text` | `^FVtext^FS` |
| `^SN001,1,Y^FS` | a field showing `001«+1»` | `^FD^SN001,1,Y^FS` |
| `^FDab^SN5,1,N^FS` | a field showing `5«+1»` | `^FDab^SN5,1,N^FS` |

**A serial number is its `^SN`'s starting value**, in text and in a bar code
alike: a printer prints that over any `^FD` ahead of it, so it is what the
canvas, the preview, the bars and the editors' rows show
(`DesignElement.own_data`, `printed_data`). With no start given it is 1. Without
leading zeros asked for, those of the number that counts, the last run of digits
in the value, print as spaces - `001` as two spaces and `1`, `007AB` as two and
`7AB` - but a run of more than the 12 digits a printer counts keeps them
(`fields.serial_printed`).
The preview is of the first label and the canvas marks the step. A `^FD` such a
field has too stays as the file spells it until the number itself is edited or
filled in (`Label.serial`, an ID, `Label.set_data`), which changes the `^SN`, and
the `^FD` with it where there is something in it (`set_own_data`).

**A prompt holds no `^`, `~` or `"`: setting one turns each into a space**,
whatever sets it - an editor's Field Name, `Label.set_prompt`, a file - as
setting an element's ID does its carets (§8.2). ZPL has no escape for a
prompt: `^FH` serves field data only (`^FD`, `^FV`, `^SN`), and the manual
gives the prompt's characters as alphanumeric. Written as typed, a `^` ended
the `^FN` - `Ship ^ To` reopened with no name at all, and `Ship^To` ran `^TO`,
Transfer Object - a `~` started a command, and a `"` closed the quotes, so
`Ship "A" To` came back as `Ship `.

**`^FV` is written back as `^FV`.** The manual: "`^FV` fields are always
cleared after the label is printed. `^FD` fields are not cleared." Rewriting
one as the other turned a field that clears itself into one that persists,
which changed what the second label of a run printed - the manual's own `^FV`
example depends on that clearing - and did so without a word, since `^FV` is a
command the model holds. Each field, and each `^FN#` pair in a recall call,
remembers which of the two it was given.

**A pair's `^FH` stays with it.** A `^FH` ahead of the pair's `^FN`, or
between it and the `^FD`, is the pair's own: the value is read as a field's
data is (§8.3), drawn on the canvas and in the preview decoded under it, and
written back with it, as `^FN1^FH_^FD…`. Dropping it saved `^FN1^FH^FDa_5Eb`
as `^FN1^FDa_5Eb`, which prints the escape as the three characters `_5E`.
Data set later - `Label.fill`, `--field` - keeps the pair's indicator, as a
field keeps its own `^FH` when its text changes, and a field that a stored
format fills from such a pair takes the pair's `^FH` along with the value,
since the escapes mean nothing under another indicator or none.

Requiring `^FD` before building an element discarded **every text field in a
stored format**, and a `^FN` barcode field was handed the value `123456789` — a
string that appears nowhere in the file — by a fallback meant for a barcode the
user has just created. The designer invented label content and then wrote it to
disk. An element's own text holds only a literal the file actually gave; what
the canvas draws is derived, so a prompt can never be written back as data.

**`^DF` is written immediately after `^XA`**, because ZPL stores everything
following it rather than printing it — anything emitted in between would be left
out of the format being saved. **An `^XF` recall call round-trips as data**: the
references and the `^FN`/`^FD` pairs are re-emitted, and nothing is drawn,
because the geometry it fills lives on the printer. Opening one used to empty
the file.

**`^IM`/`^XG`/`^IL`/`^IS` are the graphic counterpart of `^DF`/`^XF`.** `^IS`
saves everything a format has drawn so far as a named image; `^XG` and `^IM`
recall one inside a field, positioned by `^FO` like any other field (`^XG` also
takes a magnification factor, 1 to 10 on each axis; `^IM` is "identical to
^XG... except there are no sizing parameters", so it is always 1,1); `^IL`
recalls one at the very start of a format, always at `^FO0,0`, for the fields
after it to overlay. A ZT410 put it there whatever `^LH` and `^LS` said, and
the same when the `^IL` came later in the format.

Unlike `^DF`/`^XF`, resolution here is real, not only round-tripped:
`zplcore.graphic_store` keeps an in-memory registry, keyed on name and
extension (**not** on the `R:`/`E:`/`B:`/`A:` device prefix — see §18), for as
long as the process runs. Parsing a file that carries `^IS` captures a real
image into that registry; a later `^XG`/`^IM`/`^IL` — in the same file, or a
different one parsed afterwards in the same running app — resolves it back.
The lookup is live, not cached, so an element already on screen updates the
next time it is drawn once some other file's `^IS` fills the name in.

Resolution never changes what a save writes: an `^XG`/`^IM` field always writes
back the command and the name it named, never the resolved pixels — inlining
them would turn a small reference into a large embedded image, and drop the
device path a real printer still needs to look the object up by.

| Written | Opens as | Saves as |
|---|---|---|
| `^FO50,50^XGR:LOGO.GRF,2,2^FS` | a graphic field, magnified 2× if this session has `R:LOGO.GRF`, else a placeholder naming it | `^FO50,50^XGR:LOGO.GRF,2,2^FS` |
| `^FO50,50^IMR:LOGO.GRF^FS` | the same, unmagnified | `^FO50,50^IMR:LOGO.GRF^FS` |
| `^ILR:LOGO.GRF` | the document's `image_load`; drawn as a background at 0,0 if resolved | `^ILR:LOGO.GRF`, right after `^XA` |
| `^ISR:LOGO.GRF,Y^FS` | recorded on the document; captures everything drawn before it into the store | `^ISR:LOGO.GRF,Y^FS`, after the elements it captured |

**A stored graphic's box is the size it prints** once this session has the
graphic: its own width and height in dots times `^XG`'s magnifications, or
times 1 for `^IM`. It follows a change of magnification or command in the
editor, a graphic stored, retrieved or deleted through Printer ▸ Graphics or
Objects (`Document.sync_stored_graphics`), and an undo, since what the session
has stored is not part of a snapshot. The box is not written to the file, so
none of that is a change to the label: no undo entry, nothing unsaved. Both
canvases draw the graphic dot for dot - each dot magnified as the printer
repeats it, never smoothed. Until the session has the graphic, the box is a
placeholder (200 × 200 for a new one) that stands in for it while the label is
laid out.

A `+ Graphic` button creates an `^XG`/`^IM` reference the same way `+ Time` and
`+ Serial` create theirs; double-clicking one opens an editor for its command,
device, name, extension and magnification. `^IL` and `^IS` have no creation
dialog of their own, the same as `^DF`/`^XF` — they round-trip a file that
already carries them rather than being authored from a blank document.

**Printer → Graphics…** talks to the real printer, the same way Settings →
Printer Fonts… already does for fonts — not `graphic_store`'s local memory,
though it keeps that in step as a convenience (see below). Every request
goes to whichever printer is actually in effect this session (the Print
window's printer, which moves without touching the persisted default, §9) —
never the persisted default itself.

- **View** queries the printer live via `^HW`, one request per device
  (`R:`/`E:`/`B:`/`A:`, since graphics — unlike fonts, always `E:` — can live
  in any of them), scoped to `*.GRF` — the canonical ZPL graphic extension,
  and the one Store writes — the same way `query_printer_fonts` is scoped to
  `E:*.TTF`. An unscoped `*.*` was tried first and rejected: a printer's own
  memory holds plenty that is not a graphic at all — fonts, firmware/config
  objects, whatever else came from the factory or another tool — and it made
  the dialog list all of it. The `.GRF` filter is applied twice, once in the
  request and again on the reply, so a printer model that ignores the
  pattern and answers with its whole directory anyway is still filtered
  correctly. Reachability is judged by the first device queried, the same
  rule `query_printer_fonts` already uses for its one query; a later device
  answering nothing is not treated as the printer going away.
- **Store…** builds a `~DG` payload — the same 1-bit, Floyd-Steinberg
  dithered, hex-encoded bitmap `^GF` fields already carry — from a PNG/JPG
  picked off disk and a chosen device/name/extension, and uploads it for
  real.
- **Retrieve…** fetches an object's real bytes back via `^HG` (Host
  Graphic), read the same request/read-reply way `^HW`'s listing already is.
  Confirmed against real hardware: the reply is not a self-contained image
  file — it is the same shape a `~DG` upload writes (name, total bytes,
  bytes per row, then the bitmap itself ASCII-hex encoded), just missing
  the device and extension a `~DG` carries. `graphics.decode_data()` reads
  that data half the same way it already does for `^GF` fields. If a reply
  does not start this way, PIL is tried on it directly as a fallback, in
  case some other firmware genuinely answers with a self-contained image;
  a reply that fits neither raises with its length and a hex preview
  rather than a bare decode error. The fetched image is then offered as a
  file to save.
- **Delete** sends `^ID...^FS`, the same shape `delete_printer_font` already
  uses, and asks for confirmation first, since — unlike everything else this
  designer does to a stored graphic — it cannot be undone from here.

Store and Retrieve also mirror a successful result into `graphic_store`'s
local, in-session cache, purely so an already-placed `^XG`/`^IM`/`^IL`
element updates on screen without a second round trip to the printer — the
same way uploading a font also registers it locally for the canvas to draw
with. An object the printer already had before this session opened is
listed by View but shows no thumbnail until Retrieved. Two real devices can
genuinely hold distinctly-named objects (a real `R:LOGO.GRF` and a real
`E:LOGO.GRF`); View's list keeps both distinct, but the *locally cached
pixels* for one can still overwrite the other's if both are Retrieved in one
session, since `graphic_store.key()` does not distinguish device (see §18).
None of this touches the Document: nothing about it is written to the saved
ZPL, and it never marks the file as having unsaved changes.

**`^LH` and `^LS` are folded into coordinates; `^LT` is not.** An element
holds the **absolute** dot position it will print at, so the canvas, dragging,
clamping and alignment need to know nothing about either command. A save
subtracts the offset again, so a file carrying one comes back exactly as it went
in.

| Written | Element holds | Saves as |
|---|---|---|
| `^LH100,100` + `^FO50,50` | 150, 150 | `^LH100,100` + `^FO50,50` |
| `^LS30` + `^FO50,50` | 20, 50 | `^LS30` + `^FO50,50` |
| `^LT10` + `^FO50,50` | 50, 50 | `^LT10` + `^FO50,50` |

`^LS` subtracts where `^LH` adds — it *"shifts all field positions to the
left"*. For the fields after a `^POI` it adds: the label is turned end for end
once they are placed, and the shift is to the left of what comes out. A ZT410 put
`^FO50,50` at 75 under `^LS25` and `^POI`, and at 25 without the `^POI` or after
a `^PON`; `^PM` makes no difference. **`^LT` is carried but never applied**: it is media registration, ±120
dot rows of fine-tuning for print creeping up or down the roll, which modern
printers set at the printer. It says nothing about where a field sits within the
label, so folding it in would move the design on screen to describe a printer
adjustment. It is read and written back so a save cannot delete it.

`^LH` *"affects only fields that come after it"*, so it is read as a running
origin, the way `^CF` and `^BY` are. The document keeps the first one to write
back, fitted so that no element has to be written at a negative `^FO` — `^FO`'s
range starts at 0, and a format that moves its home part-way through leaves the
fields before it behind the new origin. Reducing the home costs nothing: printed
position is `home + ^FO`, so re-splitting the same absolute coordinate a
different way lands in exactly the same place.

**A value left out keeps the last one.** Each of these commands' values is the
number it starts with, whatever follows it, and one left out, or that starts
with no number, changes nothing. A ZT410 drew `^FO50,50` so:

| Written | Home or shift in force |
|---|---|
| `^LH30,20` … `^LH` | 30, 20 |
| `^LH30,20` … `^LH,50` | 30, 50 |
| `^LH30,20` … `^LH50` | 50, 20 |
| `^LH30,20` … `^LH-10,5` | 30, 5: a home has no negative |
| `^LS25` … `^LS` | 25 |

`^PO`, `^PM` and `^LR` with no letter, or one they do not know, leave the switch
as it is too. So a comment that names one is harmless: `^FX` runs only to the
next caret, and prose mentioning `^LH` arrives as a `^LH` carrying words, which
once took the place of the format's real home as `(0, 0)`.

**`^PO`, `^PM` and `^LR` describe how the finished label is laid down** and
round-trip unchanged. They are editable from the Print window (§7.3), because
they apply to the whole label rather than to any field on it.

**`^LR` is an `^FR` on every field after it**, which is how the preview and both
canvases draw it (`Document.reverses`): under each field's own ink, never the
finished image. A field with an `^FR` of its own is turned over once, not
twice. The document has one switch for the label, written ahead of its fields,
so a file whose `^LR` covers only some of them opens with an `^FR` on each of
those instead (`parser._settle_reverse`), which prints the same. A ZT410's
picture of five such labels - the switch on throughout, from the second field,
until the second, after the last, and along with `^FR` - matched the preview to
the dot.

**`^FO`/`^FT`'s third parameter says which edge the origin names.** `z` is
`0` left, `1` right, `2` auto; left is ZPL's default. The manual's Field
Interactions chart (Table 45, Normal Orientation) is the authority: with
`^FPH`, the field-direction default, the origin sits at the top left of a left
justified field and at the **top right** of a right justified one, which
extends leftward from it. `^FT` is the same at the baseline.

An element holds its **left edge** whatever the justification — so the canvas,
dragging, clamping and alignment never have to know this exists — and the
width goes back on when the `^FO` is written, the way `^FT`'s baseline offset
already does:

| Written | Element holds | Saves as |
|---|---|---|
| `^FO300,50` + a 150-dot field | left 300 | `^FO300,50` |
| `^FO300,50,1` + a 150-dot field | left 150 | `^FO300,50,1` |
| `^FO300,50,0` | left 300 | `^FO300,50` — trimmed, being the default |

`^FW<r>,<z>` sets the default for every field after it, a running value like
its orientation. Since `^FW` is resolved into each field rather than written
back, an inherited justification is folded onto that field's own `^FO`, exactly
as an inherited orientation is folded onto its `^A`.

**`^FP` moves the point the origin names.** Top to bottom (`^FPV`) it is
the column's top-left, or top-right when right justified: the `^FPH` rule,
applied to the column. Right to left (`^FPR`) it follows the characters
rather than the box. Left justified, it is the top-left of the first
character's cell, wherever the turn has put that character: the right end
upright, the bottom at `R`, and the box's own top-left at `I` and `B`, where
the first character lands anyway. Right justified, it is the top-right of the
cell at the box's left end (`N`, `I`) or bottom (`R`, `B`). An element still
holds its box's top-left, and one function (`geometry.field_anchor`) both
folds the anchor out on the way in and puts it back on the way out, so the two
cannot disagree. `^FT` names the first character's baseline, which is the
same offset from the top as a row's. `^FP` belongs to one field only: the
next field starts again at `H` with no gap. In a field that is not text it
formats nothing and is not kept.

| Written | Element holds | Saves as |
|---|---|---|
| `^FO300,50^FPR` + four 20-dot characters | left 240 | `^FO300,50` |
| `^FO300,50,1^FPR` + four 20-dot characters | left 280 | `^FO300,50,1` |
| `^FO100,300^FPR^AFR` + four 20-dot characters | top 240 | `^FO100,300` |

**The point the origin names is what a field is pinned by**, so editing a
right justified field's text grows it leftward rather than moving the `^FO`
the file named, and so does a right to left one's - clamped at the label edge
like any other move, since `^FO`'s range starts at 0. Changing the direction
in the editor leaves the box where it is on the canvas; the `^FO` follows it. A field
whose *origin* leaves it overhanging the left edge is left overhanging: that is
what the printer does, and moving it would change what prints.

**Barcodes cannot rescale exactly.** Module width is a whole number of dots, so
a module of 2 becomes 3 rather than 2.96 going from 203 to 300 dpi — a width
error of up to half a dot per module. Positions and heights scale exactly, the
position being the point the file names: an `^FT`'s baseline as an `^FO`'s
corner.

---

## 12. Undo and redo

A single linear history of document snapshots. A snapshot holds the label size,
every element with all its properties, and which elements are selected — as
indices, since restoring replaces every element object and a group selection has
to come back as the group.

- **One entry per user action.** A drag or a resize is one entry, recorded when
  the mouse is released — not one per motion event.
- Every document change is undoable: adding, deleting, cutting, pasting,
  duplicating, moving, resizing, reordering, aligning, grouping and
  ungrouping, editing an element in the Properties panel, toggling Print
  This Element, and changing the label size (including the element clamping
  that a smaller label causes).
- **A burst of edits in the Properties panel is one entry** (§7.1), like a
  held arrow key: recorded when the focus leaves the panel, on Enter, after a
  second without a change, when the selection changes, or before any command,
  click on the canvas or undo — so it is never folded into the next action.
  Escape throws a burst away instead of recording it.
- Changing the **selection** is not a document change and is not undoable: a
  click, a shift-click, a rubber band, Select All, Deselect All and Invert
  Selection record no entry. An align that moves nothing records none either,
  and neither does Copy, which changes only the clipboard, or a paste that
  found nothing to build.
- Performing a new action after undoing discards the redo branch.
- History is capped at 50 entries, oldest discarded.
- Loading a file clears the history — undo never crosses a file boundary.
- Undo and redo both mark the document modified.
- Undo and redo controls are disabled when their stack is empty.
- **Undo, redo and loading a file leave nothing editing an element the
  document no longer has.** Restoring a snapshot replaces every element
  object, and the Properties panel rebuilds its rows on the restored
  selection; deleting or cutting an element empties the rows it was showing.

The Print window's rows other than the printer *are* part of the document:
one visit that changes any of them is one history entry, and a visit that
changes none — Print pressed on the window as it opened — records nothing and
leaves the file unmodified.

Changes that are *not* part of the document — printer address, port,
resolution, the zoom, the grid — are not undoable. This holds for a resolution changed through Label Size too:
one visit to that dialog is one history entry, and undoing it restores the label
size and the element positions a rescale moved, but not the resolution the
document is stamped with.

---

## 13. Persisted settings

An INI file at the platform's user config directory, `linuxzpl/settings.ini`.
Some Linux environments refuse writes there outright; when that happens the
file is written to the project's own directory instead, as `settings.ini`,
and read back from there the same way on the next start.

```ini
[printer]
connection = network
address = 192.168.50.21
port = 9100
usb_serial = 18J181107685
usb_name = Zebra Technologies ZTC ZT410-203dpi ZPL
dpi = 203
font_device = E

[fonts]
extra_dir = /home/you/fonts

[label]
width_in = 4.00
height_in = 6.00

[window]
x = 401
y = 952
width = 1201
height = 844

[docks]
floating = no
shown = yes
width = 400
floating_geometry = 1210,180,400,640
state = AAAA/wAAAAD9AAAAAQAAAAEAAAGkAAADAPwCAAAAAfsAAAAU…

[recent]
file1 = /home/you/labels/shipping.zpl
file2 = /home/you/labels/100%% off.zpl

[grid]
unit = in
spacing = 0.1
major_every = 10
shown = no
snap = no
snap_elements = no
rulers = no
```

| Section | Written | Used by |
|---|---|---|
| `[printer]` | when Choose Printer is accepted with Save as the default printer ticked, or Label Size is accepted | printing, font queries, every inch↔dot conversion. `connection` is `network` or `usb`; `address` and `port` are the network printer, `usb_serial` and `usb_name` the USB one (§9), and both are kept whichever is chosen. A file without `connection` reads as the network printer it names, and `usb` with no serial or name falls back to network. `font_device` is the font memory (§10.4.1), ignored unless it names a drive the program knows |
| `[fonts]` | with `[printer]`, and when the extra font folder changes | `extra_dir`, a folder searched for fonts beside the installed ones, and where `font_names.ini` is read from; empty for none |
| `[label]` | when Label Size is accepted | the label at startup and on File > New |
| `[window]` | on quit | where the window opens (§2) |
| `[docks]` | with the rest of the file | where the Properties panel is (§7.1). The GTK frontend writes `floating`, `shown` (docked), `width` (docked, in pixels) and `floating_geometry` (`x,y,width,height`); the Qt frontend keeps its own toolkit's saved window state in `state`, which also holds the panel's side. Each reads only its own keys. |
| `[recent]` | whenever a file is opened or saved, an entry is dropped, or the list is cleared | File > Open Recent (§6.1) |
| `[grid]` | the moment Rulers, Show Grid, Snap to Grid, Snap to Elements or Grid Settings changes it | the grid (§5): `unit` (`in`, `mm` or `dots`), `spacing` in that unit, `major_every`, `shown`, `snap` (Snap to Grid), `snap_elements` (Snap to Elements) and `rulers` (Rulers). |

**A printer chosen for this session** (§9) deliberately never writes
`[printer]` — only Choose Printer with Save as the default printer ticked,
and Label Size, do.

Writing re-reads the file first, so a section another version wrote survives.

**`[grid]` is read like `[recent]`** - from the first file with the section -
and written the same way, at once. Each value stands alone: one that cannot
be read, or a spacing outside its unit's range, falls back to its default
without taking the others with it, and an unknown unit brings back the default
unit and its spacing. Out of range is treated as damage rather than clamped,
since clamping would quietly turn a typing slip into a grid nobody chose.

**`[recent]` is written at once, not on quit,** and read again each time the
File menu opens, so two windows - either frontend - share one list and a crash
loses none of it. Each change re-reads the list before editing it, so a file
another window added in the meantime is kept. The entries are `file1` upward
in order; `%` is stored doubled, since the file is read with interpolation. A
list that cannot be written is not reported: the open or save it followed has
already succeeded. Of the two places the file can be (above), the list is read
from the first that has a `[recent]` section - the one the last write landed
in - so a stale list in the fallback cannot hide a newer one.

**The label size is stored in inches, not dots.** Dots only mean a physical size
once a resolution is fixed, and the resolution beside them is exactly what can
change between sessions — a size remembered as 812 × 1218 dots would silently
become a 2.7 × 4.1 inch label the day the printer became a 300 dpi one. Two
decimals is the dialog's own precision, so the file round-trips what was typed.

**Opening a file does not change the remembered size.** Opening someone else's
2 × 3 label must not redefine what File > New gives you from then on; only
accepting the Label Size dialog does.

A missing or corrupt file must never block startup; fall back to the defaults
above. A label size outside the range the dialog allows (0.5–25 inches) is
treated as corrupt and falls back too.

---

## 14. Keyboard shortcuts

| Shortcut | Action |
|---|---|
| Ctrl+N | New |
| Ctrl+O | Open |
| Ctrl+S | Save |
| Ctrl+Shift+S | Save As |
| Ctrl+P | Print… (the Print window) |
| Ctrl+Shift+P | Quick Print |
| Ctrl+Q | Quit |
| Ctrl+Z | Undo |
| Ctrl+Shift+Z, Ctrl+Y | Redo |
| Ctrl+X | Cut |
| Ctrl+C | Copy |
| Ctrl+V | Paste |
| Delete | Delete selected element |
| Ctrl+A | Select All |
| Ctrl+Shift+A | Deselect All |
| Ctrl+G | Group |
| Ctrl+Shift+G | Ungroup |
| Ctrl+] | Bring Forward |
| Ctrl+Shift+] | Bring to Front |
| Ctrl+[ | Send Backward |
| Ctrl+Shift+[ | Send to Back |
| Alt+Enter | Properties |
| Ctrl++, Ctrl+= | Zoom In |
| Ctrl+- | Zoom Out |
| Ctrl+0 | Fit Label |
| Ctrl+9 | Fit Width |
| Ctrl+1 | Actual Size (1:1) |
| Ctrl+R | Rulers |
| Ctrl+' | Show Grid |
| Ctrl+Shift+' | Snap to Grid |
| F1 | Help Contents; in a window, that window's help page; in the Properties panel, the page about what it shows |

Three notes for a port:

- Shortcuts are global to the window, not only active while a menu is open —
  which is why Page Up / Home were avoided for the z-order actions: they would
  be taken away from scrolling the canvas. For the same reason Ctrl+A, Ctrl+X,
  Ctrl+C and Ctrl+V mean the main window must never hold a text entry of its
  own: the bindings would take select-all, cut, copy and paste of its text
  away from it. The element editors are windows of their own and keep theirs.
  The Properties panel (§7.1) is the exception: while one of its text or
  number boxes has the focus, the box is offered every key first - Delete
  deletes a character, Ctrl+A selects its text, Ctrl+C, Ctrl+V and Ctrl+X
  work on it - and only a key it leaves goes on to the window's bindings. A
  Qt line edit claims its own keys of itself; the GTK window offers the key
  to the focused box before its accelerators, and the floating panel's
  window shares the designer's bindings by the same rule. A key that does
  reach a binding ends the panel's burst of edits first (§12). Ctrl+Z is the
  document's undo in GTK, whose entries have no undo of their own, and the
  box's own in Qt.
  Cut, Copy and Paste are bound to those three keys alone, not also to the
  Shift+Delete, Ctrl+Insert and Shift+Insert some toolkits add, so that both
  frontends take the same keys.
- A shortcut is subject to the same enable/disable rules as its menu item. Ctrl+Y
  does nothing when there is nothing to redo, and Delete does nothing with no
  selection; neither is an error. The rules are applied while the menu is open
  and released when it closes (§6.2), so it is the command itself that decides
  there is nothing to do.
- On toolkits that report the *shifted* key symbol, `Ctrl+Shift+]` arrives as
  `}` and will not match a binding declared on `]`; both forms may need
  registering, and `Ctrl+Shift+'` arrives as `"` the same way. `Ctrl++` has
  the same problem from the other side — it needs Shift on most layouts — so
  `Ctrl+=` is registered alongside it.

---

## 15. Status and errors

A status bar reports the last significant action: `Ready`, `Loaded: <file>`,
`Saved: <file>`, `Save failed`, `Error loading file`, `Undo`, `Redo`,
`Printing cancelled`, `Rescaled from <old> to <new> dpi`,
`Label size set to <w>x<h>`, `Printer set to <printer>` (`<address>:<port>`,
or a USB printer's name and `(USB)`),
`Copied <n> elements`, `Cut <n> elements`, `Duplicated <n> elements`,
`Pasted <n> elements` with what the paste rescaled, the fonts it kept and
field numbers it shared, and what it left out (§8.4),
`Nothing to paste`, and progress while uploading a font. The paste line and
the element count in all four are worded in the core, so the two frontends
say the same thing.

Failures are reported in a modal error dialog with the actual underlying
message — never a swallowed exception or a placeholder.

---

## 16. Reference: defaults and limits

| | Value |
|---|---|
| Default label | the size last chosen in Label Settings, 4 × 6 inches until one is, at the configured dpi |
| Default printer | `192.168.50.21:9100`, 203 dpi |
| Supported resolutions | 203, 300, 600 dpi |
| Text | `^AF`, 26 dot height, 26 dot width - font F once down and twice across, so it prints at the size it says - `"New Text"` |
| Text dialog limits | font height and width 8–32000 dots, character gap 0–9999 dots, wrap width 1–32000, max lines 1–9999, line spacing −9999–9999, indent 0–9999 |
| Frame | 200 × 150 dots, 2 dot thickness |
| Frame dialog limits | width and height 1–32000, thickness 1 to `min(w,h)/2` rounded up |
| Circle | 150 dot diameter, 2 dot thickness, black |
| Circle dialog limits | diameter 3–4095, thickness 1 to `diameter/2` rounded up |
| Ellipse | 200 × 150 dots, 2 dot thickness, black |
| Ellipse dialog limits | width and height 3–4095, thickness 1 to `min(w,h)/2` rounded up |
| Diagonal line | 200 × 150 dots, 4 dot thickness, black, leaning right |
| Diagonal line dialog limits | width and height 3–32000, thickness 1 to the width |
| Graphic symbol | `A` (®), 48 × 48 dots, upright |
| Graphic symbol dialog limits | height and width 1–32000 |
| Barcode | Code 128, `"123456789"`, 100 dot bar height, module width 2, value printed below |
| Barcode dialog limits | bar height 1–32000 dots (PDF417 and MicroPDF417 rows 1–9999), module width 1–100 (QR Code and Aztec 1–10), interpretation line height 6–200, ratio 2.0–3.0 |
| Image | JPEG/PNG in its own shape, 200 dots on its longer side, proportions locked; a PDF page at its actual size, locked |
| Minimum element size when resizing | 20 dots on each side the handle moves, or that side's size at the press if less; typed values go lower |
| Resize handle size and hit radius | 8 **screen pixels** — `8 / scale` dots, so it neither shrinks out of reach when zoomed out nor covers the element when zoomed in; where the radius puts two handles in reach, the nearer wins |
| Resize drag origin | the box the element had at the press — a resize snaps to a derived size, so a delta measured from the previous motion event would be lost |
| Zoom range | 5% to 800%, along a fixed ladder of steps |
| Window opening size | the monitor's work area × 0.9, capped at 1200 × 900, minimum 480 × 360 |
| Double-click interval | 500 ms |
| Paste and Duplicate step | 1/10 inch down and right - 20 dots at 203 dpi, 30 at 300, 60 at 600 |
| Undo depth | 50 |
| Printer font object name | 8 characters, `[A-Z0-9_-]`, stored on `E:` |
| Print timeout | 10 s |
| Query timeout | 5 s, then 0.5 s between chunks |
| Status auto-refresh | 2-300 s, default 5 s, not persisted |
| Font upload timeout | 30 s |

---

## 17. Platform services a port must supply

| Service | Used for | Notes |
|---|---|---|
| Font enumeration | Listing installed TrueType families with their file paths | Must give exact family → file mapping, not fuzzy matching |
| Font metrics | Measuring string advance width at a given em size | Required for correct text width; a port without it cannot honour §3.3 |
| Font rasterising | Drawing text on the canvas in the chosen face | |
| Image decoding and resampling | JPEG/PNG loading, high-quality resize | |
| Drawing a PDF page | Measuring a page and drawing part of it 1-bit at a given size | Optional; this designer runs poppler-utils by default, and a program using the core may supply another engine. Without one a PDF can't be used, and says so |
| Dithering | Floyd–Steinberg to 1-bit | Must match what is sent to the printer, or the canvas stops being a proof |
| JPEG encoding | The embedded preview | |
| Vector drawing | Canvas rendering with a uniform scale transform, translucency and alpha compositing | |
| TCP sockets | All printer communication | Plain sockets; no printing subsystem is involved |
| Registering a font at runtime | So a chosen font can be drawn before it is installed anywhere | Optional; without it the canvas may fall back to a default face |
| Starting a program apart from this one | Showing the help in Yelp or LinuxZPL's own viewer, and the viewer's Print in a PDF viewer (§6.8) | Optional; with neither viewer able to start, the help opens inside the designer, and Print's message gives the PDF's path |

---

## 18. Known deviations

Behaviours in the current implementation that a port should treat as decisions
rather than requirements:

- **Canvas text is truncated to the first 20 characters for display**, while
  the element box and the printed output use the whole string. A longer text
  element therefore shows less on screen than it prints. Text in a block is
  drawn whole, wrapped, whether or not a font file is available, and so is
  text in a bitmap font or with a `^FP` direction or gap, which is laid out a
  character at a time.
- **A bitmap font is drawn in a screen face, not in its own bitmap.** Its
  cells, the gap between them and its baseline are the printer's (§3.3); the
  glyph in each cell is a screen face squeezed to it, so the letters' shapes
  differ from the print while their places and sizes do not.
- **Fonts `E` and `H` at 300 dpi were read off a ZT410**, in its memory. The
  manual gives their bigger cells there (42 × 20 and 34 × 22) but one gap and
  baseline per font, which match the 203 dpi cells. The printer left 6 dots
  after a character of either and stood `E` 31 dots down and `H` 30, all twice
  that at twice the size; `A` to `D`, `F` and `G` printed as they do at 203. At
  600 dpi the manual gives the same two cells, and the same gap and baseline are
  assumed there.
- **Where text stands was read off a 203 dpi ZT410**, the same way as font
  `0`'s widths below. Liberation Sans, Carlito, FreeSerif and font `0` all
  stood `3 × font_height / 4` down, rounded down, at 21 to 89 dots; font `0` and
  Liberation Sans did at `N`, `R`, `I` and `B`, from `^FO` and `^FT`, and on
  each line of a `^FB`; and the bitmap fonts `A` to `H` stood on Table 33's
  baselines. Placed by `^FT`, a bitmap font stood one dot lower than that,
  which this app does not follow. `P` to `V` print at fixed sizes of their own,
  and stood within 2 dots of 3/4 at those.
- **Font `0` is drawn in a stand-in, at the printer's own widths** (§3.3).
  The printer's face, CG Triumvirate Bold Condensed, is not one a Linux system
  carries, so the letters' shapes differ from the print. Their widths do not:
  they were read off a 203 dpi ZT410, which drew each character into its own
  memory (`^IS`) and handed the picture back dot for dot (`^HG`) - ASCII at 17
  sizes from 10 to 133 dots, and 175 accented letters and symbols at four. One
  whole number of 54ths fits each at every size, and gives the width of seven
  words and the line breaks of eight `^FB` blocks exactly. Sixty-eight others,
  nearly all from Latin Extended-A, printed as nothing with a space's width; those, and any not asked for, are drawn and measured
  as the stand-in has them. Other head densities and firmware have not been
  measured.
- **Twenty-six symbologies** (§3.3). Code 49, Codablock
  and the GS1 DataBar family proper are still not offered, and no
  symbology's value is validated against its own character set or length - the UPC and EAN family fits whatever it is
  given rather than rejecting it (§3.3), and Code 39 and Code 93 leave an
  out-of-set character out rather than refusing the barcode, as a printer does.
- **A number UPC-E can't shorten is refused, where a `^B9` prints one.** The
  printer makes six digits out of whichever ones its rules would have kept,
  which read back as another product's number. The canvas shows the placeholder
  below and says so. A `^BR` prints nothing for one.
- **A `.` in a UPC's or an EAN's data starts an extension**, on a ZT410: it
  prints what comes after it beside the symbol. The manual does not say so, and
  here a `.` is a 0 like any other character that is no digit.
- **A symbol that cannot be built draws a placeholder and keeps its
  footprint.** Data too long for any QR version, or the `qrcode` package
  missing from the machine, leaves the element where it is at the size of the
  smallest symbol its symbology has, with the reason on `symbol_error`. A
  printer prints no symbol in the same case. Refusing to open the label
  instead would lose every other field on it. The canvas draws the symbol's
  area pale red, crossed corner to corner in red, rather than blank label;
  an interpretation line is still drawn. Red is never ink, so the placeholder
  cannot be taken for something that prints. The preview leaves the symbol
  out. The reason is shown, not only kept: under the Properties panel's
  title (§7.1) and in a tooltip on the placeholder (§5). Data too long for
  any QR version names the level it was tried at, and adds that a lower one
  holds more, rather than `qrcode`'s own "Invalid version (was 41, expected
  1 to 40)".
- **`^BR` draws six of its twelve types.** Types 7 to 10 are UPC-A, UPC-E,
  EAN-13 and EAN-8, and 11 and 12 are GS1-128 - Code 128 with an FNC1 in
  front, which is what makes a reader take the digits as application
  identifiers. Types 1 to 6, the GS1 DataBar family proper, are **not
  drawn**: their data characters are ranked combinations of element widths,
  and while the number of combinations in each group can be derived from the
  group boundaries, the order the standard ranks them in cannot - so an
  implementation written without the standard in hand is right for most
  values and wrong for some, which is worse than drawing nothing. Such a
  field says which type is missing and keeps the footprint it prints at -
  96 modules by 33, 96 by 13, 50 by 13, 50 by 69 and 74 by 10 for types 1 to
  5, the stacked ones taller with a separator of 2 - but for an Expanded
  one, whose width its data decides. Its data, including the composite half,
  round-trips unchanged.
- **`^BR`'s composite component is carried, not drawn.** The field data is
  the linear value, a `|`, and a component that would print above it as a
  MicroPDF417 or PDF417. Only the linear part is drawn; the rest survives a
  save untouched. A ZT410 given the type 7 example draws it: 99 modules
  wide, starting 4 modules past the `^FO` - three modules left of the linear
  symbol's own edge - over a separator, the two together pushing the linear
  symbol 12 modules down the label. So a label that depends on where a
  composite sits should be checked on the printer.
- **A bar code or box that would start off the label is drawn there.** A
  ZT410 slides one back until it starts at the label's left or top edge, as a
  right justified one longer than the room to its left does. Text it leaves
  where it is, and cuts off. The canvas and the preview cut off everything.
- **`^B0` and `^BO` are one symbology.** The manual lists Aztec twice under
  both spellings; a file that used `^BO` reads the same and comes back as
  `^B0`, the one this designer writes.
- **An Aztec Rune (`^B0`'s `d` of 300) is carried but not drawn.** It holds a
  number from 0 to 255 rather than a message, which is a different thing from
  every other symbology here, and nothing on a label has a use for it.
- **An Aztec takes the fewest bits that carry its data**
  (`aztec._encode_text`), through the five character modes and runs of bytes,
  with a byte, its Latin-1 one, for an accented letter. Which of two equally
  short ways it takes and which size that comes to are a ZT410's, read off
  3,500 symbols drawn into its memory at 203 dpi under `^CI28`; those drawn here
  have the same codewords (`tests/fixtures/aztec_words.json`). The size is not
  the standard's to say: compact symbols first and then full-range ones from
  four layers, each up to the capacity less the percentage asked for, counted
  before the stuffing. With no percentage it is 23% and 17.3 bits, the same at
  every size up to 32 layers. Three kinds are a placeholder:
  - a character outside Latin-1, such as `€`. The printer left each one out;
  - a correction smaller than what the stuffing adds, which takes a very low
    percentage (one message in 3,000 at 5%, none at 10%). The printer drew a
    symbol with codewords missing;
  - data too long for a size asked for outright, where it did the same.
- **MaxiCode's dots are drawn from the standard's geometry, in whole dots.**
  ISO/IEC 16023's nominal 28.14 mm width (Zebra gives 1.11 in) holds thirty
  modules and a blank one either side, so a pitch is a thirty-second of it: 7
  dots at 203 dpi, with rows nested 6 apart. Each hexagon is a dot narrower than
  its pitch, so neighbours stay apart, and the bullseye's light centre, three
  dark rings and the bands between them follow §4.11.4 of the standard. A ZT410
  at 203 dpi drew every hexagon in the same dots, and its rings within half a
  dot of these - some 180 dots of 12,700. It left a blank dot above the symbol and
  to its left, and right justified it by the 224 dots of the nominal width.
  One at 300 dpi laid it out 10 by 9 dots by the same rule. Its hexagon is not
  the standard's in those dots but one that steps out a dot a row at either end
  (`_HEXAGONS`), and is drawn so; the rings came within 88 dots of 20,200. 600
  dpi, 21 by 18, is the same rule with the standard's hexagon, and was not read
  off a printer.
- **MaxiCode's module map and code sets are ISO/IEC 16023's own**
  (`zplcore/maxicode_map.py` and `zplcore/maxicode.py`), transcribed from two
  independent implementations that agree on all 990 modules and all 256
  characters. There is no formula for either.
- **MaxiCode's code sets are chosen as a printer chooses them**, left to right
  and not by a shortest path: nine digits go in one number wherever they
  start, a run of up to three characters of another set is shifted for - one
  only, from capitals to small letters - and a longer one latched. A ZT410 put
  the same codewords in 116 symbols read back from its memory
  (`tests/fixtures/maxicode_words.json`), UPS messages, accents and control
  characters among them. It also drew what is not drawn here: a message too
  long for its mode, cut short at the last codeword that fits, and one with a
  character MaxiCode does not have, such as `€`, without it, where this says
  what is wrong with the data; and in mode 5, which it does not seem to have, a
  bullseye with nothing round it. For a message under 6 characters in modes 4
  and 6 it drew nothing, and nor does this, which says so.
- **MaxiCode's structured append is carried and drawn**: symbol `n` of `t`
  opens its own message with a PAD and one codeword saying which it is, as
  the standard specifies. A symbol that is one of one says nothing of the
  kind.
- **`^B7`'s `h` is each row's height in dots, as printed.** The manual gives
  it both as "bar code height for individual rows (in dots)" and as "this
  number multiplied by the module equals the height of the individual rows".
  This designer followed the second until a printer drew `^BY2^B7N,4,1,3`
  in rows 4 dots tall, not 8 (`tests/fixtures/new_commands.zpl`) - which is
  also the only reading under which the manual's own `^FM` example, rows 5
  tall and 83 of them at `^BY2`, does not overlap itself. A rescale scales
  it as any height.
- **PDF417's low-level pattern table is ISO/IEC 15438's own** (2787 values,
  `zplcore/pdf417_patterns.py`). There is no other set of them, and no
  formula that generates them; the tests check every one against the
  standard's own structural rules rather than taking the table on trust.
- **The shape of a `^B7` that names neither columns nor rows, and the size of
  a `^B7`, `^BF` or `^BX` that leaves it to `^BY`'s height, are a ZT410's** at
  203 dpi, not the manual's words. It chose 1 column up to 20 codewords, 2 up
  to 42, 3 up to 72 and so on to 16 up to 928, checked at 347 counts and at
  fifteen truncated; `h`, the module width and `^BY` had no part in it. The
  manual has `^BX` round the height it divides to the nearest and `^BF` take
  `^BY`'s height for each row; the printer rounded every one down, at 24
  heights from 1 to 65 dots, and divided `^BF`'s among its rows too. The preview
  used to draw such a `^BX` at `^BY`'s module width, whatever the height.
- **`^BF`'s `h` is each row's height in dots, as printed.** The manual's
  drawing of its own example has modules 6 dots wide and rows 8 dots tall
  for `^BY6^BFN,8`, and the new_commands label printed `h` 8, 10, 4 and 12
  as rows that tall. Data too long for the mode `^BF` names printed nothing.
- **How PDF417 and MicroPDF417 compact a message was read off a ZT410** at
  203 dpi (§3.3): 1149 `^BF` symbols and 431 `^B7` ones it drew into its
  memory, read back codeword by codeword, padding included, and every one of
  them the codewords this writes but for two sorts. A MicroPDF417 whose
  message is wrapped as ISO/IEC 15434's format 05 or 06 (`[)>`, RS, `05` or
  `06`, GS, …, RS, EOT) is written with a single codeword for the wrapper,
  and others for each GS inside it, which makes it shorter: 15 codewords
  where this writes 28 for one, so this can refuse a size a printer finds
  room in.
- **What a QR code loses under `^CI28` was read off a ZT410** (§8.1), 34 of
  them sent as printing sends them and each read back whole. A ZT410 leaves
  every `\` and `~` out of one whose data is all ASCII, doubled or written as
  `^FH`'s escapes too, and out of one in byte mode by hand (`QM,B0005`) with a
  comma in it most other punctuation past `:` as well; under `^CI0`, `^CI13`
  and `^CI27`, or with a character outside ASCII in the data, it leaves out
  nothing. No other symbology changed with the `^CI`.
- **Where a `\` prints as `¢` was read off the same ZT410** (§8.1): in text
  under `^CI28` and `^CI0`, in every font but `E` and `H`, and in a bar code's
  line of text under every `^CI` there is. What is written round such a field
  has it print a `\`, and nothing else in it changes, checked in 15 fonts,
  blocks, turned text and a recalled format; the fields and the label after it are as they were. Other head
  densities were not. Remapping takes firmware x.14 or later, as `^CI28` does.
- **A `\` still prints as `¢` in two places, and the canvas and the preview
  show it as a `\`.** Neither is fixed yet:
  - **text that also holds a character outside ASCII**, `café\dir`: the `é` needs
    `^CI28` and the `\` needs the remap of `^CI0`;
  - **a serial number's text (`^SN`) and a clock's (`^FC`)**, which have the `¢`
    under every `^CI` and remap tried.

  Two ways round it did print a `\` on the ZT410, and neither is built. Written
  as `^FH`'s `_1F`, the place the printer's own backslash has, it prints under
  `^CI28` beside an `é`, in a serial number and in a clock's text - but only in
  font `0` and fonts `P` to `V`; fonts `A` to `H` and a downloaded font print
  nothing there. Or the field can go under `^CI27` with the letter as its own
  byte there, `_E9` for `é`, tried in font `0` only; that reaches just the 1252
  characters, Western Europe's, and not the serial number or the clock.
- **What a `^CI` of its own does not cover** (§8.1). A save of an ASCII label
  states no `^CI`, so a program that sends the file itself, to a printer an
  earlier job left under `^CI28` or `^CI0`, prints its `\` as `¢` and may lose
  characters from its QR codes. And a stored format's data goes by the `^CI` in
  force when it arrives, which is the recalling program's to choose where that
  is not this one.
- **A `^FB` whose data ends partway through a backslash code can lock a printer
  up**, and none is written (§3.3). Two do on a ZT410, firmware V75.20.21: a
  backslash with nothing after it, and `\#` without the character that is part
  of it - it takes `\#` and the next one, and prints neither. Its data light
  went on blinking slowly, its web page and `ping` still answered, and it took no
  label until it was restarted, in any font, width and number of lines. A line
  ending after the backslash is no help, as a printer passes over those. `a\`,
  `ab\`, `a\&\` and `\\\` printed, where `a \`, `\&\` and `\` alone did not; what
  tells them apart is not known, so all are left out. Every other character
  after a backslash at the end is safe, and so are a `\` at the end of a `^TB`,
  of text in no block and of a bar code's data. Two are not in reach of this:
  data that a recall call sends to a `^FB` in a stored format, which locks it
  too, since what kind of field it fills is not known here and the backslash may
  be one that prints; and a label another program sends.
- **A `\` and a space at the start of a `^FB`'s line lose the word after them**
  on a ZT410: `\ bcd ef` printed `ef`. It is drawn whole here. Nothing typed
  into a text box writes one.
- **Where a `^FB` breaks at a soft hyphen was read off a ZT410** at 203 dpi, in
  300 blocks in font `D` and font `0` (`tests/fixtures/soft_hyphens.json`), and
  is what §3.3 does. The manual gives a backslash before a letter or a digit as
  one; the printer took it before a `-` or a `.` too. What a downloaded font has
  for one after a word broken by letters was not read. Nothing typed into a text
  box writes one, and editing a block's text drops those a file had.
- **An `^FM` series' control block is a printer's, and so is its file ID.**
  Both series on the new_commands label carried the file ID `0, 0, 36`, and so
  did two more drawn into a ZT410's memory with other data, so it neither
  counts nor follows the data. What the printer does with a pair that is
  neither two numbers nor `e`, read here as `e`, has not been printed.
- **How a TLC39 is laid out was read off a ZT410 at 203 dpi** (§3.3), not
  from the manual, whose drawing (p.135) has the Code 39 on top and the
  MicroPDF417 under it, and whose text does not account for the narrow piece
  beside it, a lone Code 39 `T`. 928 of them drawn into its memory - each of
  w1, r1, h1, w2 and h2 by itself, w1 1 to 7 and w2 1 to 7, every ratio at w1 1
  to 4, bars 5 to 5170 dots tall, a serial number of every length, up to 150 characters of
  data, every turn, `^FO` and `^FT` - are these dots for dot, except as
  follows. Right justified, a printer moves the MicroPDF417 along by 35 dots
  for every dot w1 is wider than w2, which looks like a slip of its own and is
  not drawn. With a MicroPDF417 it cannot fit, a printer prints the Code 39
  and `T` without it. A TLC39 with no comma after its ECI number has no `T`.
- **`tests/fixtures/new_commands.zpl` is the label that settled the entries
  above, and `^TB`'s (below).** Printed on a 203 dpi printer on 2026-09-29,
  sent through the console as it is, and scanned at 300 ppi; every symbol on
  it was read back codeword by codeword, each one's error correction checking
  out, and measured against rules along its top and down its left. It holds
  four MicroPDF417s at `h` 8, 10, 4 and 12 and data too long for mode 0; a
  PDF417 cut into more pieces than its three origins, with an X placed by a
  bare `^FT` after it; a MicroPDF417 cut into two; a PDF417 whose data fits
  one symbol; the manual's TLC39; and a text block for each `^TB` case. The
  core tests' "printed:" checks say what each printed as. It also showed
  `^B7`'s rows `h` dots tall, not `h` modules (above).
- **`^BX` draws ECC 200 whatever quality it is asked for.** Levels 0 to 140
  use convolutional coding, were meant for closed systems where one party
  controls both the printing and the reading, and no reader made this century
  decodes them; 200 is what the manual recommends "for new applications". The
  parameter round-trips, as does `format_id`, which only applies to the
  levels that are not drawn.
- **`^BX`'s encodation is the look-ahead of ISO 16022's Annex P, as a printer
  applies it** (`datamatrix._next_scheme`), and so is what each scheme does at
  the end of the message. It was read off a ZT410 at 203 dpi, 2,900 messages
  drawn into its memory: digits, both cases, punctuation, accents, FNC1s, squares,
  rectangles, forced sizes, and up to 500 characters. The symbols drawn here have
  the same codewords (`tests/fixtures/datamatrix_words.json`), and so are the
  same size. Three things in it are not in the standard: EDIFACT is chosen three
  quarters of a codeword ahead rather than a whole one, one character always
  goes in ASCII after it, and it can be entered and left again at once. Two more
  the printer does are not followed:
  - where a symbol ends in EDIFACT, or in digits after it, that one character in
    ASCII is the first of the *next* Data Matrix on the label, if it has not
    been spent. Both carry the same data;
  - an accented letter that is the last character of a message, straight after a
    run in C40 or Text, is written without going back to ASCII, and the printed
    symbol reads as something else. It is drawn as it should be.
- **A Data Matrix with a character outside Latin-1 is a placeholder**, such as
  `€` or `Ł`. A ZT410 left each one out and put a NUL at the end of the data for
  it.
- **`^BX`'s structured append and code page escapes are read and dropped.**
  `_2` and `_5NNN` change what a reader reports rather than what is drawn,
  and neither is simulated. `_1` to `_3`, `__`, `_dNNN` and the `_X` control
  shifts are all honoured, in a field whose `^BX` names the `_`.
- **The USPS Intelligent Mail barcode's bars come from reportlab.** The
  conversion from twenty digits of tracking and up to eleven of routing to
  sixty-five four-state bars is a 102-bit integer, an eleven-bit cyclic
  redundancy check, ten codewords and a table of thirteen-bit characters;
  reportlab already carries it. A machine without reportlab draws no symbol
  and says so, as one without `qrcode` does for a QR code.
- **`^BJ` Standard 2 of 5 is drawn with the IATA start and stop.** The
  manual prints neither pattern and describes `^BI` and `^BJ` in words that
  fit either; the only other reading of "Standard 2 of 5" is the Matrix
  variant, whose start carries a wide *space*, and `^BJ` is explicit that
  "all of the information is contained in the bars".
- **`^BP` Plessey and `^B1` Code 11 are drawn as a printer draws them, not as
  BWIPP does.** BWIPP's Plessey has proportions of its own where the printer's
  has `^BY`'s ratio, and its Code 11 has one width of wide element where the
  printer's has two (§3.3). The bits and the characters are the same.
- **Industrial and Standard 2 of 5, Code 11, MSI and Plessey are not read
  back by the test decoder**, which does not know them. Each was checked
  against BWIPP, the reference implementation, when it was written - see
  `tests/test_decode.py` - and then bar for bar against a ZT410's.
- **How wide a bar code's bars are was read off a ZT410 at 203 dpi**, in the
  same way as where they go (below): nine symbologies at 18 combinations of
  module width and ratio, Interleaved 2 of 5 at 66 more, and the postal codes
  at module widths 1 to 10 and heights of 5 to 83 dots. Another resolution is
  not checked, and the postal codes' spacing may follow it.
- **What a decoder calls a UPC or a Codabar is the decoder's, not the
  symbol's.** zxing-cpp 2.2.1 names a UPC-A `UPCA` and gives its twelve
  digits, hands a UPC-E back in its compressed eight-digit form, and reports
  Codabar's data without the start and stop it carries; 3.1.1 uses the
  EAN-13 spelling, expands a UPC-E into the UPC-A it stands for, and keeps
  the pair. `tests/test_decode.py` accepts either, and the symbols
  themselves are settled where a spelling cannot reach: `^BU`, both `^B9`
  zero-suppression rules, both `^BK` start and stop pairs and `^BR` types 7
  and 8 were captured off a ZT410 at 203 dpi - stored with `^IS`, fetched
  back with `^HG` - and are the printer's own bars, run for run, in
  `tests/test_core.py`'s `printed:` checks. The five linear ones landed on
  their `^FO` to the dot and as tall as the command asked.
- **Where a QR code goes was read off a ZT410 at 203 dpi**, drawn into its
  memory: at every turn, justified left and right, by `^FO` and `^FT`, at 1 to
  7 dots a module, 21 to 77 modules a side and `^BY` heights of 1 to 100
  (§8.3). Every one was the size it is drawn here.
- **`^BQ`'s model 1 is carried but drawn as model 2.** Model 2 is what the
  manual recommends, what every reader expects, and the only one the encoder
  builds. The parameter round-trips, so a printer still does what the file
  asked.
- **`^BQ`'s Kanji character mode is drawn in byte mode.** `K` declares
  Shift-JIS text under JIS X 0208; this designer's labels are UTF-8 and it
  has no Shift-JIS table, so the data is encoded as bytes. A scanner reads
  the same characters back from a UTF-8 reader; one expecting Shift-JIS will
  not. The switch round-trips.
- **A `^BQ` character mode the data cannot be written in falls back to one
  that can.** `N` in front of letters would otherwise refuse the symbol; it
  is drawn in the most compact mode that holds the data instead, which is
  bigger than the file asked for but visible, where a missing barcode is not.
- **Code 39's Full ASCII Mode is not simulated.** The `+$`/`-$` escapes a
  scanner configured for it would read specially are drawn as the literal `+`,
  `$` and `-` characters they are - Code 39 itself has no such mode; it is a
  convention some scanners apply to the decoded text, one this designer has
  no way to know a given printer's scanner follows.
- **How a Code 128 reads its data was read out of a ZT410's bars**, 3,227
  symbols of them in all four modes, with and without a check digit
  (`tests/fixtures/code128_words.json` has 1,634 of them). The manual leaves out
  how the printer picks a subset, says nothing of mode `A`'s backslash escapes
  or of the `~` and `^` that mode `N` passes over, and is wrong about which end
  mode `U` fills with zeros. The `^CI` makes no difference to any of it. 14 are
  still drawn otherwise, all of them mode `D` data no label has a use for: two
  FNC1s at the start, an identifier in square brackets, and control characters
  mixed with digits and an FNC1. In some of those the printer's own bars are
  wrong. Characters past ASCII were not tried and are left out.
- **Where a bar code and its line of text go was read off a ZT410 at 203 dpi**,
  which drew them into its memory (`^IS`) to be read back dot for dot; no
  label was printed. ZPL documents neither. The line's cell started 6 dots
  under the bars, or ended 8 above them, in font 0 at 20, 30 and 60 dots, in
  fonts A, D and F and in a downloaded one, at module widths 1 to 4 and with
  every symbology that has a line. Another resolution is not checked: its own
  font A is taken to be magnified by the module width there too, its guard
  bars to be 13 dots longer, and font E to start for the whole UPC/EAN family
  at the width the manual gives for `^BU`. `^FO` and `^FT` were read at every
  turn, justified left and right, with the line below and above.
- **Where a field goes was read off the same ZT410** for every kind of bar code,
  boxes, circles, ellipses, lines and images, by `^FO` and `^FT`, left and
  right justified, at every turn, and what is drawn agrees to the dot but for
  these:
  - it printed right justified text, `^GS` symbols and `^GF` images as if left
    justified, though not a `^FB` or `^TB` block, a box or an `^XG`, and no
    `^PA`, `^CI` or `^FW` changed that. The manual's charts have text justified,
    and another 203 dpi printer printed it that way
    (`tests/fixtures/ft_turned.zpl`), so it is drawn as the manual says;
  - it put an `^IM` at the multiple of 8 dots at or left of its `x`; it is drawn
    at `x`;
  - a turned Code 128 that would have started above the label's top edge was
    moved down onto the label, where it is drawn cut off.
- **Where a block's lines break was read off a ZT410** at 203 dpi, as the
  placing of text was (below): some 4,400 `^FB`s and `^TB`s of the letter H, in
  fonts `0`, A, D and F, more than half of them written at random - long words,
  runs of spaces, `\&`, `^FP`'s gap, every justification, indents - and their
  lines break and lie as §3.3 says (`tests/fixtures/block_lines.json` has about
  a thousand). What still differs is in blocks with little room beside their
  indent. There a word that fits the block but not beside the indent runs on
  past the edge: the printer goes on over whatever is beside the block, and
  puts the line off the label altogether when it is centred, where it is cut
  off at the block here. And where there is not room for two characters, some
  lines hold a letter or a hyphen more or less.
- **Fonts `P` to `V` were read off a ZT410 at 203 dpi** (§3.3), drawn into its
  memory and read back dot for dot; nothing was printed. At every
  magnification of all seven: 547 character widths, all but three what this
  has and those a dot off, at eight and ten times `S` and four times `V`; and
  every baseline, frame depth and row of a column
  (`tests/fixtures/font0_sizes.json`). 54 fields in them, plain, in blocks,
  in columns and with a gap, are where this puts them at every turn by `^FO`
  and `^FT` (`tests/fixtures/placed_text.json`). The manual gives their
  matrices alone, the same at every resolution, and these sizes are used at
  every resolution too, which has not been checked. One thing is not
  modelled: in a `^FB` whose letters get narrower line by line, a printer
  breaks and justifies each line by the width the one before was drawn at,
  where this goes by the first line's throughout. That takes letters of about
  100 dots wide or more - `P` at six times, `R` and `S` at nine, `U` at ten,
  `V` at eight.
- **Circles and ellipses are drawn to the exact size asked for**, where a
  ZT410's reach a dot past it or stop a dot short on some sides: a `^GC30` in
  its memory had ink 31 dots wide and 29 high, from the row under its `^FO`.
- **A bar code under a `^BY0` is drawn, and saved, with one dot modules.** The
  manual's range starts at 1, and a ZT410 prints no bars for a 0, except for
  the symbologies that take no width from `^BY`.
- **A `^TB`'s lines are up to a tenth further apart in some large bitmap
  fonts** than the cell's height they are drawn at. It was seen where the width
  is magnified an even number of times.
- **A `^TB` is drawn as a printer printed the new_commands label, in font 0
  at 30 dots.** It cut the last line off at
  the block's height rather than dropping it; broke a word too long for the
  block where it ran out of room; printed `\&` as `¢&` - no break, and its
  backslash, in font 0 under `^CI28`, as a cent sign, which this app draws and
  now has printed as a backslash (§8.1); dropped an unknown `<...>` and kept the spaces either side of
  it; and justified, turned and treated a soft hyphen and a no-break space as
  §3.3 says. On paper its lines measured 38.3 dots apart; a ZT410's memory has
  them at 38, 76 and 113, and at 1.26 of the height from 20 dots to 60.

  The manual also names `^FN` as a source of the justification, which has
  none; it is read from `^FO` and `^FT` only. It gives `^TB` only on firmware
  V60.14, V50.14 or later, and what an older printer does with one is not
  modelled.
- **The preview applies `^PO` and `^PM`; the editing canvas does not.** The
  preview answers "what will print", so it turns the finished label end for end
  and mirrors it. The canvas answers "what am I editing", and editing through a
  mirror is hostile: every pointer event would have to be inverse-transformed,
  and dragging right on an inverted label would move the element left. Pointer
  input is therefore untouched by either flag.
- **`^PQ`'s pause count, RFID replicates, override-pause flag and
  cut-on-error flag are edited in the Print window but not otherwise acted
  on.** The printer pauses, replicates and cuts; the canvas and the preview
  show one label as they always did.
- **`^CV` round-trips but is not simulated.** It asks the printer to check
  each barcode's data as it prints — character set, check digit, length — and
  to print `INVALID - X` in reverse image in place of a bad one. Nothing here
  checks a barcode or draws that message: the canvas and the preview show the
  symbol as they always did, and the printer does the checking. A ZT410 did
  less of it than the manual says: of 36 codes, good and bad, `^CVY` changed the
  four whose data was the wrong length. It is the
  Print window's Check barcode data tick. A `^CV` toggled part-way through a format — which a printer would
  honour from that point on, and which no generator writes — is written back
  as the one state the format ended on, at the top.
- **`^CI`'s national sets and remap pairs are carried, not simulated.** Under
  `^CI6` a printer prints `[` as `Ä`, and under `^CI0,21,36` a `$` as `€`; the
  canvas and the preview show the `[` and the `$`. The command round-trips so
  the printer goes on doing what the file asked. Once the label holds
  anything outside ASCII the file's `^CI` is replaced by `^CI28` (§8.1) — the
  one honest declaration of UTF-8 bytes — so adding an `é` to a `^CI6` label
  turns its `[` back into a `[`. A `^CI` changed part-way through a format,
  which a printer would honour from that field on, is written back as the
  first one, at the top.
- **A file of several labels opens as one.** There is one document to a
  window, so all of them are merged onto it and a save writes the merged
  label. The user is warned as the file opens (§8.3).
- **A file with no `^CI` and bytes that are not UTF-8 is assumed to be CP850.**
  That is the printer's own power-up reading of it, and the right one for a
  file whose accents were typed against `^CI0`; a CP1252 file that relied on
  a `^JUS`-saved printer setting instead of its own `^CI27` opens with the
  wrong accents (`0xE9` is `Ú` in CP850). The notice on open (§8.3) is there
  so that is seen before a save converts it. There is no encoding chooser.
- **`^CW` is carried, not resolved, and nothing looks for its font.** A letter
  `^CW` assigns draws like any built-in letter — in the document font, as
  §3.3 has every field without a TrueType face of its own drawn — not the
  downloaded font it names, and the
  pre-print check (§10.3) does not ask the printer for `^CW`'s objects, so a
  missing one prints in a substitute without a prompt. A letter re-assigned
  mid-format, which a printer would honour from that field on, is written
  back as its last assignment, at the top. A barcode's interpretation-line
  `^A` under an alias is unaffected: the letter round-trips.
- **`^FL` is carried, not simulated, and Print unlinks nothing.** No glyph
  fallback is drawn — a character the base font lacks shows in the document
  font, as every character does. The links are sticky at the printer
  like `^CV`, but there is no "off" to state: a link left behind by an earlier
  job only adds glyphs, so the print path sends the label's own `^FL`s and
  nothing more. A ZT410 listed a link it was given (`^HT`) and yet drew the
  same dots with it as without, so what one changes on paper is not known.
- **`^PR`, `^MD`, `^MM`, `^MN` and `^MT` are edited in the Print window, not
  simulated or checked.** The preview draws at no particular speed or
  darkness and does not stretch for `^MNV`; a value the printer would reject,
  or one this model of printer does not support, is written back as it came.
  A setting changed part-way through a format — which a printer would honour
  from that point on — is written back as its last value, at the top. Print
  resets none of them for a label that does not carry them (§9).
- **The canvas shows a `^FN` placeholder; the preview does not.** The canvas
  answers "what am I editing", so an unfilled variable field draws its prompt or
  its number rather than becoming invisible. The preview answers "what will
  print", and an unfilled `^FN` prints nothing until the printer substitutes for
  it, so it draws no ink. This is the one place the two deliberately disagree.
- **What a serial number prints was read off a ZT410**, the first label of each
  and not the ones after it (§11). Captured were 47 spellings, in text, blocks,
  Code 128, Code 39, EAN-13, QR code and Data Matrix, and a stored format's
  `^FN` field with a `^SN`, which prints the `^SN` whatever data the recall gives
  it. One is not followed: a `^FD` *after* the `^SN` prints instead of it. The
  preview of such a file draws that, but the design shows the starting value, and
  a save, which writes the `^SN` last, prints it.
- **A `^BC` with no height and no `^BY` to inherit one from is drawn 100 dots
  tall.** ZPL's power-up default is 10, which a printer would honour and which
  would make such a barcode a hairline on the canvas. A `^BY` that does give a
  height is always obeyed; this is the fallback when nothing in the file has
  said anything at all.
- **A `^FW` written inside a field is seen by the commands after it, not by
  the field's default font.** An `^A` or barcode command that follows it in
  the same field resolves against it, as a printer does; a field with no `^A`
  takes the value in force at its `^FO`. The canvas and the preview agree on
  this; a `^FW` between a `^FO` and its data is not something generators emit.
- **Auto justification (`z` = 2) is carried but resolved as left.** ZPL calls
  it *"script dependent"*; for the Latin scripts this designer writes it is
  left, and the parameter round-trips unchanged either way. A right-to-left
  script would want it resolved as right, which needs a script this model has
  no notion of.
- **Where `^FPR` places a field is read off the manual's charts, and only
  its commonest case has been tested on a printer.** Left justified and
  upright, the chart is clear, the origin being the first character's
  top-left, and a 203 dpi printer agrees: `^FO700,120^FPR` put the first
  character's left edge at x = 699. Right justified, its crosshair falls in
  the middle of the last character, so the rule used - the right edge of the
  cell at the left end - mirrors the left justified one rather than reading
  the drawing literally. The turned cells (Tables 46-48) follow the same rule
  through the turn. `^FT` with a turned `^FPR` names the point on the
  baseline where the first character's cell starts, in the field's own frame
  and turned with it, as every turned `^FT` text field does - which is where
  Table 46 draws its crosshair.
- **Where a field whose `^FT` leaves a coordinate out goes has been printed
  for upright text, an `^FO` box and a line turned to R; the rest is read off
  the manual.** A 203 dpi printer, sent `tests/fixtures/ft_chain_rules.zpl`
  from the console, measured in dots off a 300 ppi scan:
  - after `^FO50,40` text, `^FT` started at its right end on its baseline:
    the next word's first letter at x = 97.0, on the same baseline to a dot;
  - after `^FO300,120^GB60,60,4`, `^FT` put its baseline on the box's top
    edge, its first letter at x = 301.4 - not past the box, and not after
    the text before the box either. Page 200 says the position following the
    last formatted field; page 199's table says the last formatted *text*
    field, and neither is quite what a printer does (§8.3): a box placed by
    `^FO` leaves the pen where it was put;
  - `^FT400` kept the baseline before it, and `^FT,420` took x from where the
    line before it ended: its first letter at 139.0, that line's ink ending
    at 138.3;
  - `^FT^A0R` after an `^FT^A0R` line carried on down the label, letter
    pitch unbroken.

  A second label printed a `^GS`: after `^FT50,250^GSN,48,48^FDA`, an
  `^FT^A0N,40,40^FDX` with both coordinates left out printed its X from
  x = 102.2 on the same baseline - past the symbol's 48 dot cell and the 4 dot
  gap after it, as after every symbol. It was drawn from 99 before, the pen
  taken to stop at the cell's end. A fourth label,
  `tests/fixtures/gs_turned_sizes.zpl`, turned the symbol to R, I and B: the
  X after each carried on along the symbol's run the same 52 dots, down the
  label at R, leftward at I and up at B, within 2 dots of the preview.

  A ZT410 at 203 dpi then drew the rest into its memory: after a bitmap font's
  line the pen is past the gap after the last character, as after a symbol;
  after a block it is at the end of the block's width, on the line an `^FT`
  names for it; and after `^FPV` and `^FPR` it does not go past the last
  character but stops at its own cell, so the next field prints over it. All
  are followed, at every turn. So is where every kind of bar code, box and image
  leaves it, by `^FO` and `^FT`, justified left and right, and a block right
  justified: 500 fields, each to the dot.

  Not followed: that printer puts right justified text and `^GF` images as if
  left justified (below), and the pen past them. They are drawn justified, as
  the manual says, and the pen is taken to end with them.
- **Where a field turned by `^A` and placed by `^FT` goes has been printed
  at every turn.** `^FT100,500^A0R,40,40^FDROTATED^FS` printed its first
  character from y = 502.5 and its ink from x = 97.7 to 129.5, running down:
  the baseline runs down the label at `x`, and the run starts at `y` (§8).
  The preview draws that ink at x = 98 to 129 from y = 503. The canvas draws
  it at x = 96 to 127 from y = 507, starting a few dots along the run as it
  does upright. Taking the baseline offset down the label as for upright
  text, as both did before, drew it 30 dots higher.

  `tests/fixtures/ft_turned.zpl` then went to the same 203 dpi printer, with
  tick marks at each `^FT`'s own coordinates, and was measured off a 300 ppi
  scan. At N, R, I and B, left and right justified, every baseline printed
  within a dot of its ticks. Every run started, or ended when right
  justified, at its ticks less the glyph's side bearing: about 3 dots for L
  and F, 1 for T. So I starts at its right end and B at its bottom, as
  Tables 47 and 48 draw. A field following a line at I carried on leftward
  along its baseline, and one following a line at B up the label, 2.7 and
  3.4 dots after it. The preview puts each of those baselines and ends within
  2 dots of the print.

  A turned field keeps its box's top-left, not its `^FT` point, when its
  text is edited or it is turned, since both editors reset the box before it
  is re-measured. At I and B the point sits at the far end of the run, so an
  edit moves it, and any turn moves it. A field that was following the one
  before it (§8) therefore stops following, and is written where it is
  drawn, which prints the same. A `^GS` turned and placed by `^FT` turns the
  same way, though the charts show text only: the fourth label printed
  `^FT250,150^GSR,48,48`'s cell from x = 249.6 and y = 149.6 down, and at I
  and B the cell hung below the line and stood left of it, each within 2 dots
  of the preview. Keeping the offset down the label, as this did before, drew
  each 48 dots away.
- **Where text, `^GS` symbols and blocks go was read off a ZT410** at 203 dpi,
  drawn into its memory (`^IS`) and read back dot for dot; nothing was printed.
  Its fields - fonts A to H in up to three sizes, font 0 in seven, `P` to `V`
  in several, `^GS` in four, `^FP`'s
  directions and gap, and blocks of one to three lines - by `^FO` and `^FT` at
  every turn, and right justified for blocks, are where this puts them to the
  dot (`tests/fixtures/placed_text.json`, §8). Not read: right justified text
  outside a block, which that printer does not justify at all (above); a font
  file; and any other resolution. One case differs: a turned `^FPV` whose text starts
  with a space is up to 14 dots off, since the printer's frame counts that
  space by its width and the column by a row.
- **`^FPV`'s gap is drawn, though not every printer adds it.** A ZT410 at 203
  dpi with firmware V75.20.21 puts the gap between a column's characters, as
  the manual has it and as this draws it. One at 300 dpi with V75.20.18
  stacked the same column with none. Which of the two makes the difference is
  not known; the gap along a row they both add.
- **A direction inside a `^FB` is carried, not drawn.** The manual does not
  say what `^FB` does with `^FPV` or `^FPR`, so such a block round-trips its
  `^FP` but is wrapped, drawn and placed left to right. The gap is drawn: it
  widens every line of the block.
- **`^FR` inverts whatever is already on the label under the field's own ink
  shape — glyph outlines, bar rectangles, the frame's, circle's or ellipse's own
  border or fill, a diagonal line's run, a graphic symbol's strokes, an
  image's black dots — and touches nothing outside it, confirmed against a real printer.**
  Inverting blank (white) label gives black, so a reversed field with
  nothing already printed under it prints its own ink normally, the same as
  an unreversed field; only where it overlaps something already filled in
  (a solid `^GB` box, say) does it come out as a genuine white cutout. Both
  canvases do this live, with `QPainter.CompositionMode_Difference` /
  `cairo.OPERATOR_DIFFERENCE`; the offline preview does the equivalent by
  cropping, inverting and pasting back under a mask of the field's own ink.
  Two ZT410s, at 203 and at 300 dpi, gave exactly that for every kind of field,
  under `^FR` and under `^LR` alike; a field that has both is inverted once.
  Two residual approximations: `^GB`'s, `^GC`'s, `^GD`'s and `^GE`'s `Colour` is ignored
  whenever `Reverse` is ticked, as a ZT410 ignored a white `^GB`'s; for the other
  three that is inferred, since `^FR` replaces the field's normal print outright
  and leaves nothing for `Colour` to modulate — and the font-less `^FB` fallback
  (no TrueType file at all) inverts per line's bounding box rather than per
  glyph.
- **Diagonal lines were read off a ZT410 at 203 dpi**, 80 of them in eight
  sizes, five thicknesses and both directions, and are drawn on the same dots
  (§3.3). They used to be drawn inside the box, from an inference, with ends up
  to the thickness out.
- **Circles, ellipses and rounded boxes were read off a ZT410** at 203 dpi, and
  at 300 dpi for circles, drawn into its memory and read back. Its borders are
  what §3.3 draws: `max(3, t + 1)` dots for `^GC` and `^GE`, from a thickness of
  1 to one that fills the shape, `max(2, t)` for a `^GB` with rounded corners,
  and `t` for one without. An ellipse's hole is an ellipse inset by that on
  every side, not a border of one depth all the way round. Within a dot or two
  its curves differ from these: a circle covers rows 1 to `d - 1` of its box and
  one column past it when `d` is even, and an ellipse stops a dot inside its box
  all round. The size asked for is drawn. On a very flat ellipse the ends come
  up short and thick: `^GE300,40,5` starts 4 dots in, with a border of 7 at the
  ends of its long axis and 6 at the others, and at a thickness of 12, 20 and
  13. Those are not drawn.
- **`^GS`'s five symbols are the designer's own drawings, in the cells a
  printer printed its own in.** There is no file for the resident GS font, so
  ®, ©, ™ and the UL and CSA marks are strokes on its 24 × 24 grid, drawn to
  read as the manual's picture of them (`zplcore/graphic_symbols.py`). Their
  shapes and stroke weights are an approximation, and they are drawn smooth
  where a printer prints whole dots. Their size and spacing are not: a
  203 dpi printer, sent `^GSN,30,30`, `^GSN,60,60` and `^GSN,90,90` with
  `^FDABCDE` from the console, printed a 24 dot cell at ×1, ×3 and ×4 - a
  bitmap font, magnified in whole steps as fonts A–H are, with visible
  staircases at ×4 - and each symbol started 26 dots per step on from the last,
  104.2 apart at ×4. At the cell's top left, ® and © were 15 across, ™ 19 × 10,
  the UL mark the full 24 and the CSA mark 22 across and 24 down, all per step.
  The drawings fill those boxes to within a dot per step; at ×4 the preview's
  CSA is 87 across where the print's was 87.3. Before, each symbol was a cell
  `w` by `h`, drawn across all of it: at `h` = 30 a ® was drawn 28 dots across
  where 15 printed, and at 90 the UL mark 83 where 96 printed, and two symbols
  sat `w` apart - 60 at `w` = 60, where they printed 77.8. A second label
  printed `^GSN,24,72^FDABCDE` with each cell three times across and once
  down, the ® 44.7 × 14.9 and each symbol 77.7 on from the last, so an `h`
  and a `w` that round to different magnifications stretch the cell as a
  bitmap font's are. The same label settled where `^FT` puts a symbol, and
  it is not Table 33's *"3 x HEIGHT/4"*: `^FT50,250^GSN,48,48^FDA` printed
  the ®'s top at y = 203.2 and the X after it on a baseline of 250.4, so the
  whole 48 dot cell stands on the baseline - 47.3 measured - where three
  quarters, which this read before, drew it 12 dots lower. A fourth label,
  `tests/fixtures/gs_turned_sizes.zpl`, showed it is the magnified cell that
  stands there, not `h`: `^GSN,40,40`, `,30,30` and `,60,60` under `^FT`
  each printed level with `^GSN,48,48`, `,24,24` and `,72,72` beside them,
  to a dot. Not printed, and not printable on the 203 dpi printer these
  labels go to: the same 24 dot cell at 300 and 600 dpi, as fonts A–D, F and
  G keep theirs. A character that is not `A` to `E` keeps its cell and draws
  nothing, the manual's "default to a space".
- **One size decides the other, in every case a printer was given.** The
  manual: *"If you specify only the height or width value, the
  standard matrix for that font automatically determines the other value"*,
  and for `^CF`, *"defining only the height or width forces the magnification
  to be proportional"*. On a 203 dpi printer, sent from the console as written:
  `^ADN,36` printed 90.7 dots wide with an H every 24 - font D doubled both
  ways, where reading `^CF`'s power-up width of 5 gives 46 and an H every 12;
  `^ADN,54` after `^CFD,36,20` printed 136 wide, an H every 36, tripled both
  ways with `^CF`'s 20 taking no part; and a field under `^CF0,89`, after that
  same `^CFD,36,20`, printed to the dot as `^A0N,89,89` - 203.7 x 65. Before,
  this read the first two at `^CF`'s width and wrote the third as
  `^A0N,89,20`, so opening such a file and printing it changed the label.
  A second label, each line against one spelling its sizes out, printed the
  pairs within a dot of each other: `^A0N,40` after `^CF0,40,20` as
  `^A0N,40,40` (90 wide - `^CF`'s 20 takes no part in font 0 either);
  `^ADN,,20` as `^ADN,36,20`, a width alone deciding the height; and
  `^GSN,,60` as `^GSN,60,60`, one size keeping a symbol square. A third
  label printed an `^A` size of 0 as a size left out, as the manual says - *"If
  the value is not given or a 0 (zero) is entered, the height or width is
  determined by the standard font matrix"*. After `^CF0,60,60`, `^A0N,40,0`
  and `^A0N,0,40` printed as `^A0N,40,40`, an H every 24; `^ADN,36,0` and
  `^ADN,0,20` as `^ADN,36,20`; and `^A0N,0,0` and `^ADN,0,0` at `^CF`'s 60,60,
  140 x 45 with an H every 37 and 275 wide with an H every 72. Before, this
  took the 0 as written: `^A0N,40,0` was a box one dot wide and `^A0N,0,0`
  drew nothing. A fourth label printed `^GS`'s 0 the same way: after
  `^CF0,72,72`, `^GSN,0,48` and `^GSN,48,0` each came out as the
  `^GSN,48,48` beside it, and `^GSN,0,0` as `^GSN,72,72`, where taking the 0
  as given had drawn a squashed, a narrowed and a one-step symbol. A 0 in
  `^CF` itself has not been printed, and is still taken as given. A text
  field read from any of these is ratio-locked (§3.3) and written back with
  the height alone, which these labels show prints as the sizes spelled out.
  For `^A@` that was checked separately, on a ZT410 at 203 dpi (V75.20.21)
  with its raster captured by `^IS` and `^HG` rather than printed:
  `^A@N,40,,E:LIBSANR.TTF` came out dot for dot as `^A@N,40,40,E:LIBSANR.TTF`,
  and so did the pair at 80 and the pair after `^CF0,40,15`, while
  `^A@N,40,20` did not; `^AFN,36` matched `^AFN,36,13` and `^A0N,40` matched
  `^A0N,40,40` the same way.
- **A label made smaller can squash a group.** Shrinking the label (§7) clamps
  every element into the new bounds one by one, so two members that both hit
  the edge end up closer together than they were — the label changed, not the
  group, and a multi-selection behaves the same way. A drag or an align keeps
  the shape; only the label size does not.
- **A group resizes freely, never proportionally.** Each axis scales on its
  own, as a single element's does; there is no Shift-held proportional drag.
  And a group scale rounds each member to whole dots, so a group scaled up and
  back down again is not always the group it was.
- **A group cannot be split by grouping, and Ungroup dissolves only the
  outermost level.** Group always wraps whole top-level groups, so two members
  picked directly out of a group cannot be sub-grouped in place — ungroup
  first, or build the nest from the inside out. Remove from Group lifts the
  selected unit one level and no further; an inner group cannot be dissolved
  in place (lift it out, then Ungroup it), and lifting the only loose member
  out of a nest can leave two group ids over the same pair — legal, and two
  Ungroups clear it. The z-order commands on a directly picked member move
  its whole top-level group, since a group has one depth.
- **A paste goes through ZPL, and a duplicate does not.** Copy writes ZPL and
  Paste parses it (§8.4), so a pasted element is what a save and a reopen
  would give back, not the object copied: an image with no source file left
  on disk comes back from its embedded JPEG preview, one generation further
  from the original - with the copy's own dots, until it is resized, when
  the preview is what it is dithered from;
  and a field printing in the document's font arrives naming that font as its
  own, so it keeps printing in it on a label whose document font is another.
  Duplicate copies the elements themselves and loses neither. A copy made in
  one of the two frontends pastes into the other the same way.
- **Duplicate and Paste make a copy loose rather than a member of the group it
  was copied from.** A duplicate of a directly picked member does not join the
  group around it (§6.2): joining would mean choosing a place for it inside
  the group's run and moving the group's outline under the user. Group it
  afterwards, or duplicate the whole group.
- **A `^CW` letter a paste adds stays when the paste is undone.** The font
  table is not in the undo snapshot (it has no editor), so undoing the paste
  takes the elements away and leaves the letter assigned. Nothing calls it
  then, and a printer given it only assigns a letter no field uses.
- **A paste can squash a copy from a larger label.** The copies move as one
  box and stop at the edge; a member still hanging over it is cut down one by
  one, as a label made smaller cuts its elements down.
- **`^XG`/`^IM`/`^IL` resolve a stored graphic in `graphic_store` (the local,
  in-session cache) by name and extension only — the `R:`/`E:`/`B:`/`A:`
  device prefix is preserved for round-tripping but does not distinguish
  objects there.** A real printer has separate storage areas and can hold
  `R:LOGO.GRF` and `E:LOGO.GRF` as two different images at once; **Printer →
  Graphics…**'s View correctly keeps the two distinct, since it lists what
  the real printer reports, device and all. But Retrieving both into the
  local cache in the same session *can* now produce the collision this used
  to be impossible to reach: the second Retrieve's pixels overwrite the
  first's under the shared, device-blind key — see `zplcore/graphic_store.py`.
  Nothing about `^IS`/`^XG`/`^IM`/`^IL` themselves changed to cause this;
  it is Printer → Graphics… bridging session-local memory to a real
  multi-device printer for the first time.
- **A stored graphic resolves only for as long as the app keeps running, and
  only if this same run has already parsed the `^IS` that saved it, or
  Stored/Retrieved it via Printer → Graphics….** There is no on-disk
  persistence, no merging of data across separately opened files — the same
  limit `^DF`/`^XF` already has. Opening a file with `^XG`/`^IM`/`^IL` cold
  shows a placeholder naming what it is waiting for rather than failing or
  inventing an image; opening **Printer → Graphics…** and using Retrieve
  resolves it for real, straight from the printer, without needing a
  matching `^IS` to have been parsed at all.
- **`^DG` (Download Graphic), `^HG` (Host Graphic) and `^ID` (Object Delete)
  are not parsed from ZPL *files*.** A file that relies on any of them to
  seed, fetch or remove a stored object still opens with the graphic it names
  unresolved or unremoved — this app never sees the command, only the
  `^XG`/`^IM`/`^IL` that assumed it had already run. **Printer → Graphics…**
  performs the real exchanges instead — `~DG` for Store, `^HG` for Retrieve,
  `^ID` for Delete — directly against the printer, just never triggered by
  opening a file.
- **Which memory a font goes to is one printer setting, not a choice per text
  element.** Font memory (§10.4.1) decides where every font this designer
  assigns is written and uploaded; there is no per-element control, because a
  label that genuinely mixes drives can only arrive by being loaded and those
  elements already carry their own paths. An element's own path always wins
  over the setting, so changing it moves the assigned fonts and leaves the
  loaded ones where their file put them. The setting is not saved in the
  `.zpl`: it describes the printer, not the label, and the saved `^A@` already
  says where each font is wanted.
- **A font read from a file can be reported missing but never uploaded.** It
  has no local source (§10.2), so `Upload & Print` can only send the fonts this
  machine can still find, whatever drive they are wanted on. Reassigning such
  an element's font in the designer drops the carried path and the new font
  follows the setting like any other.
- **`^CC`, `^CT` and `^CD` are honoured by rewriting, not by parsing
  (§8.3), and a save drops them.** What that cannot express: a literal `,`
  inside a *parameter* while the delimiter is moved (`^A@N;40;40;E:A,B.TTF`)
  has no spelling in standard ZPL and is read as a delimiter after the
  rewrite; a `^FH` written after its `^FD`, against the manual, is not seen
  by the escape and the field's own indicator is not used; a `~DG` binary
  payload is scanned as text, so a redefinition spelled inside its bytes
  would be taken at its word (`~DG` is reported as unsupported regardless).
  And the saved file no longer changes the printer's control characters -
  a label that used `^CC` to leave a printer reconfigured will not, once
  saved from here.
