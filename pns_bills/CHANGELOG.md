# Changelog

What changes for people who use this module, one section per published version, newest first. The heading is the git tag.

## owl1-1.1.26_owl2-1.1.26_owl3-1.1.26 (2026-12-27)

- People outside billing now see their own billables in the Billable tab of Scans. Until now only people in billing could open it, so whoever sent tickets from the phone without that permission saw none. Each one still sees only the ones they sent or paid, and cannot change them.

## owl1-1.1.25_owl2-1.1.25_owl3-1.1.25 (2026-12-26)

- Every Odoo version: the Tools button of the billables list is drawn by pns_base, in the same place as in the other modules. It opens the same tools.

## owl1-1.1.23_owl2-1.1.23_owl3-1.1.23 (2026-12-21)

- Each person sees only the billables they sent or paid. Accounting managers, who manage billables in Scans, still see them all. Until now anyone in billing saw and could change everybody's tickets.

## owl1-1.1.22_owl2-1.1.22_owl3-1.1.22 (2026-12-21)

- Scans gets a Billable tab next to the list of every scan, with the billables' own columns (kind, subkind, issuer, amounts) to filter and group by. Only people who can read billables see it.

## owl1-1.1.21_owl2-1.1.21_owl3-1.1.21 (2026-12-21)

- The billable's fields are named what their labels say: `kind` (Kind) and `subkind` (Subkind), so the AI that reads the model finds them by either. The update moves every billable's old concept into `kind`; nothing is lost.

## owl1-1.1.20_owl2-1.1.20_owl3-1.1.20 (2026-12-20)

- In Odoo the billable's Concept is now called Kind, as on the phone, so it reads Kind and Subtype everywhere.

## owl1-1.1.19_owl2-1.1.19_owl3-1.1.19 (2026-12-20)

- Each billable now carries a Subtype: the photo reader names what was bought within the concept — for a fuel receipt, diesel or petrol — when the paper makes it plain, and leaves it empty when it does not.
- The phone shows the subtype: a column next to the kind in the ticket pile, and a labelled row on the opened ticket.

## owl1-1.1.17_owl2-1.1.17_owl3-1.1.17 (2026-12-14)

- Odoo 15 installs the Odoo 14 version of the module with its own manifest (assets in the manifest), so its screens work there.

## owl1-1.1.16_owl2-1.1.16_owl3-1.1.16 (2026-12-11)

- A file the AI cannot read, or a re-read that fails, now stays in Scans with the reason instead of being lost.

## owl1-1.1.15_owl2-1.1.15_owl3-1.1.15 (2026-12-11)

- A contact created from a ticket no longer gets a source set by this module: it comes with an empty source.

## owl1-1.1.14_owl2-1.1.14_owl3-1.1.14 (2026-12-11)

- Now runs on Odoo 20 too (the owl3 stack), the same as on Odoo 16 to 19.

## owl1-1.1.13_owl2-1.1.13 (2026-12-11)

- Security: the file assistant only reads and deletes what the person using it uploaded, linking a payment checks write access before acting, and only Accounting or the system create a billable.

## owl1-1.1.12_owl2-1.1.12 (2026-12-11)

- First release, for Odoo 14.0 to 19.0.
- Take the photo of a receipt with the Secretary walkie on the phone; the AI reads it and it lands in Accounting as a billable, with its photos.
- The reading runs on your company's own AI provider: each receipt costs the tokens of its reading, with no fee per document.
- The accountant makes a draft vendor bill from each row: vendor found by tax id, date, reference, lines and the closest purchase tax.
- Card-terminal slips go onto the receipt they paid, and a supplier PDF or picture becomes a billable from the Tools menu.
