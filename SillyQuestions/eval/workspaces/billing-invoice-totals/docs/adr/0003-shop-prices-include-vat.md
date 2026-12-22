# ADR 0003: Shop prices include VAT

Status: accepted (2023-04-12)

## Context

The shop sells to consumers. Consumer prices must be displayed including VAT, so the catalogue, the cart and the
order API store and transmit gross prices. Every `unit_price` / `price` field in these sources is a gross price.
The ERP extracts the VAT from each document line, and our documents must match the ERP to the cent.

## Decision

- Treat every price as a gross price. Never add VAT on top of it.
- Per line: `gross = quantity * unit price`; `vat = gross * rate / (100 + rate)`, rounded to the nearest cent;
  `net = gross - vat`.
- Document totals are the sums of the rounded line values. Do not extract the VAT again from the totals or from
  per-rate subtotals: that differs from the ERP by a cent on some documents.
- This applies to every money document we produce: invoices, credit notes, refunds and quotes.

## Consequences

Line values and totals always add up exactly (`net + vat == gross`), and audits compare documents line by line.
