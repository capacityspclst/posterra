"""AI usage outside the Posterra gateway, next to what goes through it.

Sources (db.UsageSource) are read three ways:

- pulled from a provider's organisation usage and cost API (pull.py), which
  catches API keys bought outside Posterra;
- pushed as OpenTelemetry GenAI spans by another gateway or app (otlp.py),
  for example Kong AI Gateway, Portkey, Azure API Management or an SDK;
- imported from a usage export (csv_import.py).

Everything becomes daily rows (db.UsageRow), compared with Posterra's own record
of gateway calls on the console's AI usage page (store.py).
"""
