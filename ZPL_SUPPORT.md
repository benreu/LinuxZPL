# ZPL support

Which ZPL commands LinuxZPL handles, and where what you see can differ from
what prints. For the reasons and the measurements behind a note, see
[FUNCTIONAL_SPEC.md](FUNCTIONAL_SPEC.md), above all section 18.

| Support | Means |
|---|---|
| **Yes** | Read, shown as it prints, and saved. |
| **Mostly** | The same, but for the difference described beside it. |
| **Kept** | Read and saved, but not shown on the design. |
| **No** | Left out. Opening the file names the command, and saving or printing from LinuxZPL leaves it out. |

`tests/test_zpl_support.py` compares these tables with the program, so a
command can't be added or removed without this file saying so.

## Check these first

- **A backslash can print as `¢`.** It does in text that also has a character
  outside ASCII, such as `café\dir`, and in serial number (`^SN`) and clock
  (`^FC`) text. The design shows a `\`.
- **A file with several labels opens as one.** Everything in all of them lands
  on a single label, with one size and one number of copies, and saving writes
  that label in place of the separate ones. A warning says so when the file
  opens. To keep them separate, close it without saving and give each label a
  file of its own.
- **Other units are not converted.** After `^MU` (millimeters or inches),
  numbers are still read as dots, so the label opens at the wrong size. `^JM`,
  which can halve the resolution, is not applied either. Both are named when the
  file opens.
- **Some bar codes are not drawn.** GS1 DataBar (`^BR` types 1 to 6) is kept
  and still prints, but shows as a crossed-out box. Code 49 (`^B4`) and CODABLOCK
  (`^BB`) are left out altogether.
- **Most of this was checked on one kind of printer**, a Zebra ZT410 at
  203 dpi. Some of it was also checked at 300 dpi, and nothing at 600 dpi.

## The label

| Command | Name | Support | Good to know |
|---|---|---|---|
| `^XA` `^XZ` | Start and end of a label | Mostly | Several labels in one file open as one (above). |
| `^PW` `^LL` | Label width and length | Yes | |
| `^LH` | Label home | Yes | A label that changes it part way opens with every field where it prints, and is saved with one home. |
| `^LS` | Label shift | Yes | |
| `^LT` | Label top | Kept | It adjusts the printer, so the design isn't moved. |
| `^PO` `^PM` | Turn the label over, mirror it | Yes | Set in the Print window. The preview shows them; the design stays upright so it can be edited. |
| `^LR` | Reverse the whole label | Yes | If it covers only some fields, each of those is saved with `^FR` instead. |
| `^FX` | Comment | Yes | Yours are kept. LinuxZPL adds a few of its own, starting `^FXDESIGNER_`, which printers ignore. |
| `^CC` `^CT` `^CD` | Change the `^`, `~` or `,` character | Mostly | Read correctly, in the `~` spelling too. Saving goes back to the standard characters, so the file no longer changes the printer's. |

## Placing a field

| Command | Name | Support | Good to know |
|---|---|---|---|
| `^FO` | Field origin | Mostly | Automatic justification (`2`) is treated as left. Right-justified text is drawn as Zebra's manual describes; one ZT410 printed it left-justified, another printer as drawn. |
| `^FT` | Field typeset | Yes | A coordinate left out follows the field before it, on the design as on the printer. |
| `^FM` | Several origins | Yes | For PDF417 and MicroPDF417 only. Before any other bar code it is ignored, as on a printer, and not saved. |
| `^FW` | Default rotation and justification | Yes | Saved as each field's own rotation, not as `^FW`. |
| `^FR` | Reverse a field | Yes | A reversed shape ignores its color. |
| `^FS` | End of a field | Yes | |

## Field data

| Command | Name | Support | Good to know |
|---|---|---|---|
| `^FD` | Field data | Mostly | A backslash can print as `¢` (above). |
| `^FV` | Variable data | Yes | |
| `^FH` | Hexadecimal escapes | Yes | A `^` or `~` in the data is saved as an escape, since a printer would take it for a command. |
| `^FN` | Numbered field | Yes | With no data yet, the design shows its name or number, and the preview leaves it blank, as it would print. |
| `^SN` | Serial number | Mostly | Shows the first label's number. If the file has a `^FD` after the `^SN`, a printer prints that data; the design shows the serial number, and saving makes it print. |
| `^SF` | Serialized field | Kept | The field shows its starting data. Nothing shows that it counts, and there is no control to edit it. |
| `^FC` | Date and time | Mostly | Shows the codes, such as `%d/%m/%Y`, not a date. |
| `^CI` | Character set | Mostly | Saved as `^CI28` (UTF-8) once the label has a character outside ASCII. The national sets aren't imitated: under `^CI6` a `[` shows as `[`, though it prints as `Ä`. If a label changes it part way, only the first is kept. |

## Text

| Command | Name | Support | Good to know |
|---|---|---|---|
| `^A` | The printer's own fonts | Mostly | Sizes and positions are the printer's. The letter shapes are not, as those fonts aren't available on a computer. |
| `^A@` | Downloaded font | Mostly | Drawn in the font itself if it is installed on this computer, and otherwise in a substitute at an estimated width. Printing checks that the printer has it. |
| `^CF` | Default font | Yes | Saved as each field's own font, not as `^CF`. |
| `^FB` | Field block | Mostly | Lines break where a printer breaks them, except in very narrow blocks. A backslash code cut short at the very end of the data (`\` or `\#`) is left out, because it can lock a printer up. In bar code fields the command is dropped without a warning. |
| `^TB` | Text block | Mostly | In some large bitmap fonts, lines print up to a tenth further apart than shown. In bar code fields the command is dropped without a warning. |
| `^FP` | Direction and spacing | Mostly | Not every printer adds the gap to vertical text. Inside a `^FB`, vertical and right-to-left text is drawn left to right. In bar code fields the command is dropped without a warning. |
| `^CW` | Give a font a letter | Kept | Text using that letter is drawn in a substitute, and printing doesn't check that the printer has the font. |
| `^FL` | Link fonts | Kept | |

## Shapes and images

| Command | Name | Support | Good to know |
|---|---|---|---|
| `^GB` | Box or line | Yes | |
| `^GC` | Circle | Mostly | A printer's can be a dot larger or smaller on some sides. |
| `^GE` | Ellipse | Mostly | The same, and the ends of a very flat one print a few dots short. |
| `^GD` | Diagonal line | Yes | |
| `^GS` | Symbols: ®, ©, ™, UL, CSA | Mostly | The right size and place, but LinuxZPL's own drawings. |
| `^GF` | Image | Mostly | `^GFA` is read as plain, run-length, `:B64:` or `:Z64:` data, and saved as plain. The binary kinds, `^GFB` and `^GFC`, can't be read: opening the file says so, and the image is lost on saving. |

## Bar codes

These apply to all of them:

- **Data is not checked for you.** Most kinds fit or skip bad data the way a
  printer does, instead of refusing it.
- **A symbol that can't be made shows as a red crossed-out box**, with the
  reason in the Properties panel. The box itself never prints.
- **Changing the printer resolution can't be exact.** Bars are whole dots wide, so
  2 dots at 203 dpi become 3 at 300 dpi.
- **A bar code starting off the label's left or top edge is cut off here**,
  where a ZT410 moves it onto the label.

| Command | Name | Support | Good to know |
|---|---|---|---|
| `^BY` | Bar code defaults | Yes | A width of 0 is taken as 1. |
| `^BC` | Code 128 | Mostly | Characters outside ASCII are left out. With no height given anywhere it is drawn 100 dots tall, not the printer's 10, and saved that way. A few unusual mode `D` (GS1) messages are encoded differently. |
| `^B3` | Code 39 | Yes | Full ASCII pairs such as `+A` are shown as typed. |
| `^BA` | Code 93 | Yes | |
| `^BK` | Codabar | Yes | |
| `^B1` | Code 11 | Yes | |
| `^BM` | MSI | Yes | |
| `^BP` | Plessey | Yes | |
| `^BL` | LOGMARS | Yes | |
| `^B2` | Interleaved 2 of 5 | Yes | |
| `^BI` | Industrial 2 of 5 | Yes | |
| `^BJ` | Standard 2 of 5 | Yes | |
| `^BE` `^B8` | EAN-13, EAN-8 | Mostly | A ZT410 takes a `.` in the data as the start of an extension; here it counts as a 0. |
| `^BU` | UPC-A | Mostly | The same. |
| `^B9` | UPC-E | Mostly | The same, and a number UPC-E can't shorten is refused, where a printer prints another product's number. |
| `^BS` | UPC/EAN extension | Yes | |
| `^BZ` | Postnet, PLANET, Intelligent Mail | Mostly | Intelligent Mail needs the `reportlab` Python package. Type 2 is reserved and draws nothing. |
| `^B5` | Planet Code | Yes | |
| `^BQ` | QR Code | Mostly | Model 1 is drawn as model 2, and Kanji mode as plain bytes. Both settings are saved. |
| `^BX` | Data Matrix | Mostly | Always drawn as ECC 200, whatever quality is asked for. Characters outside Latin-1, such as `€`, are refused. |
| `^B7` | PDF417 | Yes | |
| `^BF` | MicroPDF417 | Mostly | Messages in ISO 15434 format 05 or 06 take more room than on a printer, so one can be refused that a printer would fit. |
| `^BT` | TLC39 | Mostly | When the second symbol doesn't fit, a printer prints the Code 39 alone; here nothing is drawn. |
| `^B0` `^BO` | Aztec | Mostly | Runes (size 300) are kept but not drawn. Characters outside Latin-1 are refused. `^BO` is saved as `^B0`, which is the same code. |
| `^BD` | UPS MaxiCode | Mostly | A message too long for its mode is refused, where a printer cuts it short. |
| `^BR` | GS1 DataBar | Mostly | Types 7 to 12 (UPC, EAN and GS1-128) are drawn. Types 1 to 6, the DataBar symbols themselves, are kept but not drawn, and so is the composite part after a `\|`. |

## Stored formats and graphics

| Command | Name | Support | Good to know |
|---|---|---|---|
| `^DF` | Store a format | Yes | |
| `^XF` | Recall a format | Kept | The stored format is on the printer, so there is nothing to show. Its field values are saved. |
| `^IS` | Store the label as a graphic | Yes | |
| `^XG` `^IM` | Recall a graphic | Mostly | Shown once LinuxZPL has the picture: from an `^IS` opened since the program started, or from **Printer → Graphics…**. Until then a box names it. A graphic of the same name on two drives counts as one. A ZT410 moves an `^IM` left to a multiple of 8 dots. |
| `^IL` | Load a graphic behind the label | Mostly | The same as `^XG`. |

## Print settings

All but `^CV` are left to the printer when the label doesn't set them. If a
label sets one twice, the last is kept.

| Command | Name | Support | Good to know |
|---|---|---|---|
| `^PQ` | Number of copies | Kept | Set in the Print window, with its pause and cut options. |
| `^CV` | Check bar code data | Kept | Set in the Print window. The printer does the checking. |
| `^PR` `^MD` | Speed, darkness | Kept | Set in the Print window. |
| `^MM` `^MN` `^MT` | Print mode, media tracking, media type | Kept | Set in the Print window. |

## Not supported

Opening a file names each of these it finds, and saving or printing from
LinuxZPL leaves them out. To send one to the printer as it is, use
**Printer → Console…**.

**These can change what prints**, so check a label that uses one:

| Commands | What they do |
|---|---|
| `^MU` | Give sizes in millimeters or inches |
| `^JM` | Halve the dots per millimeter |
| `^PA` | Shape and order text such as Arabic |
| `^SE` | Choose an encoding table |
| `^CM` | Swap the letters of the printer's memory drives |
| `^SL` `^SO` `^ST` | Set the clock's language, offset and time |
| `^MC` | Keep the last label's image for the next |
| `^B4` `^BB` | Code 49 and CODABLOCK bar codes |

**These don't change the design:**

| Commands | What they do |
|---|---|
| `~DB` `~DE` `~DG` `~DN` `~DS` `~DT` `~DU` `~DY` | Send fonts, graphics and encodings. **Printer → Fonts…** and **Graphics…** do this for you. |
| `^ID` `^TO` `~EG` `^LF` `^HT` `^HW` `^HG` `^HY` `^HF` `^HZ` `^WD` | List, copy, fetch and delete what is stored. **Printer → Objects…** covers most of it. |
| `^HH` `^HV` `~HB` `~HD` `~HI` `~HM` `~HQ` `~HS` `~HU` `~WC` | Report the printer's state. **Printer → Status…** shows the main parts. |
| `^CN` `^CO` `^CP` `^MF` `^ML` `^MP` `^PF` `^PH` `~PH` `~PL` `^PN` `^PP` `~PP` `~PR` `~PS` `^SP` `~SD` `~TA` `^XB` `^XS` | Feed, cut, pause and fine-tune printing |
| `~JA` `^JB` `~JB` `~JC` `~JD` `~JE` `~JF` `~JG` `^JH` `^JI` `~JI` `^JJ` `~JL` `~JN` `~JO` `~JP` `~JQ` `~JR` `^JS` `~JS` `^JT` `^JU` `^JW` `~JX` `^JZ` | Calibrate, reset and configure the printer |
| `^KD` `^KL` `^KN` `^KP` `^KV` `~KB` `^MA` `^MI` `^MW` `~RO` `^SC` `^SI` `^SQ` `^SR` `^SS` `^SX` `^SZ` `^ZZ` | Other printer settings, maintenance and alerts |
| `^HL` `~HL` `^HR` `^RA` `^RB` `^RE` `^RF` `^RI` `^RL` `^RM` `^RN` `^RQ` `^RR` `^RS` `^RT` `^RU` `~RV` `^RW` `^RZ` `^WF` `^WT` `^WV` | RFID tags |
| `^KC` `^NC` `~NC` `^ND` `^NI` `^NN` `^NP` `~NR` `^NS` `^NT` `~NT` `^NW` `^WA` `^WE` `^WI` `^WL` `~WL` `^WP` `~WQ` `^WR` `~WR` `^WS` `^WX` | Network and wireless |

## What saving changes

LinuxZPL writes a file afresh instead of editing the old text, so a saved file can
look different and print the same:

- defaults set once for many fields (`^CF`, `^FW`, `^BY`) are written on each
  field;
- the sizes and origins a file leaves out are filled in, except where leaving
  them out matters, as with `^FT`;
- images are written uncompressed;
- text is written as UTF-8.
