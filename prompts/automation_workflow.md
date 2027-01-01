# Automation workflow — daily ISP billing check

1. Export `subscribers.csv`, `payments.csv`, and `handovers.csv` from your
   notebook, spreadsheet, or billing panel at the end of each day.
2. Run the audit in strict mode so automation notices critical leaks:

   ```bash
   python -m isp_line_guard audit \
     --subscribers subscribers.csv \
     --payments payments.csv \
     --handovers handovers.csv \
     --lang bn --csv-out action-list.csv --strict
   ```

3. Exit code `2` means at least one critical issue: expired-but-active lines,
   paid-but-suspended lines, duplicate TrxIDs, unknown-subscriber payments,
   never-billed connections, long-unpaid lines, or collector shortfalls.
4. A human reviews the action list, restores wrongly cut lines first, then
   sends the reminder drafts. Suspension stays a human decision.
5. Weekly, compare collection rate and revenue at risk with last week, and
   settle reseller commission from the reseller summary.
6. Keep the CSV exports private: they contain customer phone numbers even
   though every report this tool prints masks them.
