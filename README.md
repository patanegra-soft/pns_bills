# pns_bills — Billables

> **PATANEGRA Soft** (https://patanegra.com). Part of **Patanegra Soft Suite**.
> Apache License 2.0 — see [LICENSE](LICENSE) and [NOTICE](NOTICE).

One tree, every Odoo version we test, the same tests. Shared code lives in
`common/`; each stack holds what differs between Odoo generations.

The accountant's tray of supplier paper. Whoever spends hands in the ticket
(a photo from the phone, a PDF or a picture), the AI reads it, and the
accountant makes the bill from the row, one ticket at a time. The reading
runs on the AI providers your company already configured: each receipt costs
the tokens of its reading, with no fee per document.

Apps sheet: `common/static/description/index.html`.

| Path | Contents |
| :--- | :--- |
| `common/` | Models, rights, views, the reading context and the Apps sheet, shared by every stack |
| `stacks/owl1/pns_bills/` | Odoo 14 and 15 |
| `stacks/owl2/pns_bills/` | Odoo 16 to 19 |
| `stacks/owl3/pns_bills/` | Odoo 20 and later |

## What it does

- **The tray.** *Accounting → Vendors → Billable*: one row per ticket, with
  what was read and its photos.
- **From the phone.** The ticket pile of the Secretary walkie files here.
  Secretary does not name this module: `bill.ticket` plugs in as a capture
  kind (`secretary.capture.mixin`).
- **From a file.** *Tools → Create from PDF or picture* reads a supplier
  invoice with the same context. A PDF with text is read from its text; a
  scanned one is drawn page by page, which needs a renderer on the server
  (see *Server packages*). Without one, the tool says so instead of making
  an empty row.
- **Create bill.** A draft vendor bill: the vendor found by tax id, the date,
  the reference, the lines and the closest purchase tax. The accountant
  posts it; the row keeps the link.
- **Card slips.** *Link payments* puts the card-terminal slip on the ticket
  it paid: same cents, same day, a clock within the minutes set in Settings
  and the same place. When two place names differ only in their wording, a
  provider with the Decision role answers yes or no; no provider is no.
- **Tidy up.** *Read again*, *Who paid* and *Merge documents*.
- **Scans.** Each ticket has its row in Scans (`pns_scan`), with what was
  handed in and what was read.

## Configure

*Settings*, Secretary block, **Billables**: the prefix of the expense
accounts the bill form offers, how many recent accounts it shows, and the
minutes allowed between a ticket and its card slip.

What the AI reads from a ticket is the context `bill_ticket_reading`
(`common/ai/contexts/`), loaded on install and on each update.

## Install

`pns_bills` depends on `mail`, `account`, `pns_base`, `pns_ai_mcp`,
`pns_scan` and `pns_secretary`.

- From `main`: `./install_flat.sh 19.0 <dir>` builds the flat module of a
  series, ready for the addons path.
- Or clone the flat branch of your series: `git clone -b 19.0 …`.

Then give the Secretary agent a provider that reads pictures, in the AI
engine, and take the photo of a ticket from the walkie.

### Server packages

None is an Odoo dependency: the module installs without them. They only
matter for PDFs.

| For | Package | Why |
| :--- | :--- | :--- |
| Drawing pages **and** reading more fonts | `PyMuPDF` (pip, `import fitz`) | A wheel with MuPDF inside, no system package. On Odoo 14 (Python 3.9) pin `PyMuPDF==1.24.14`, the last series with a 3.9 wheel. |
| Alternatives | `poppler-utils` (`pdftoppm`) or Ghostscript (`gs`) to draw; `pdfminer.six` for the text | Only if PyMuPDF cannot go in. |

Readers in order: PyMuPDF, pdfminer, PyPDF2 for the text; PyMuPDF, pdftoppm,
gs to draw. The pictures inside the file are used only when nothing can draw.

## Odoo versions

| Series | Stack | Status |
| :--- | :--- | :--- |
| 14.0 | `owl1` | Tested. Flat branch published. |
| 15.0 | `owl1` | Tested. Flat branch published. |
| 16.0 | `owl2` | Tested. Flat branch published. |
| 17.0 | `owl2` | Tested. Flat branch published. |
| 18.0 | `owl2` | Tested. Flat branch published. |
| 19.0 | `owl2` | Tested. Flat branch published. |
| 20.0 | `owl3` | Tested. Flat branch published. |
| 13.0 and older | — | Not supported. |

Patanegra Soft Suite starts where its AI can run. Odoo 13 has no OWL, which
the AI chat is built on. Odoo 8 to 10 run on Python 2, and Odoo 11 and 12 on
Python 3.5; the AI engine needs Python 3.7.

## Tests

| Where you are | What runs |
| :--- | :--- |
| `main` (multi-version tree) | `python -m pytest unit_tests`, with no Odoo. The tests that read Secretary's sources skip unless `pns_secretary` is cloned next to this repo. |
| A flat branch (`14.0` … `20.0`) | The module installs with `odoo-bin -d <db> -i pns_bills --test-enable --test-tags /pns_bills --stop-after-init`. It has no Odoo tests of its own yet; the unit tests live on `main`. |

## License, marks, training

Apache-2.0. PATANEGRA Soft™ and PATANEGRA Soft Suite™ are trademarks of
PATANEGRA Soft SL; this license does not grant them.

TDM / AI training is allowed (TDMRep `tdm-reservation = 0`). See NOTICE.

## Security

See [SECURITY.md](SECURITY.md). Bugs, ideas and questions: [CONTRIBUTING.md](CONTRIBUTING.md).
