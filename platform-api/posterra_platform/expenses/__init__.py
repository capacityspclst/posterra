"""AI spend on corporate cards and expense reports.

Posterra reads card transactions and expense lines from the expense or card
system (SAP Concur, Ramp, Brex, or a CSV export from any other), keeps only the
lines charged to AI vendors, and puts them next to the rest of the AI estate and
AI usage: who paid which AI vendor, how much, and on whose card or report.
Everything else in the export is dropped when it is read and never stored.
"""
