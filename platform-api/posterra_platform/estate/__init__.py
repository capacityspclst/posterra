"""AI estate: every AI app, assistant and API people use, sanctioned or not.

Signals come from Entra ID (enterprise apps, consent grants, sign-ins) and from
proxy or firewall logs an admin imports. Each finding is matched to the
catalog (catalog.py), scored for risk, and given a decision: sanction, onboard
(move it behind a Posterra gateway key), block or ignore.
"""
