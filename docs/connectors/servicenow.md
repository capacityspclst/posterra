# ServiceNow

Incidents, catalog requests and knowledge: "my VPN keeps dropping" (search knowledge, then open an incident if asked), "what's the status of INC0010001", "order a new monitor for me".

## In ServiceNow

1. Create an integration user (for example `posterra.integration`) with only the roles the actions need: `itil` for incidents and requested items, `catalog` to order catalog items, and `knowledge` for articles. Tick **Web service access only**.
2. Pick a sign-in method:
   - **OAuth client credentials** (recommended, Washington DC release or later): in **System OAuth > Application Registry**, create an OAuth API endpoint for external clients. Turn on the client credentials grant and set the integration user as the OAuth application user. Note the client ID and secret.
   - **Basic**: the integration user's name and password.

## In Posterra

1. Enter the **Instance URL** (`https://<company>.service-now.com`) and the credentials.
2. Optional: set the **Assignment group** for incidents agents open.
3. Optional: set **Tables the generic query may read**. The *Query a table* action refuses every other table.

Incidents an agent opens record the integration user as the opener. Pass the person's email as `caller` so ServiceNow records who it's for.

*Order a catalog item* orders an item through the Service Catalog API for the person you name, so the item's own approvals and fulfilment run in ServiceNow. *Get a requested item* and *Update a requested item* follow and close the resulting RITM.

Posterra also uses a ServiceNow connection for its own **coding-tools key requests**: each request is a catalog request or an incident, and Posterra closes it when an admin decides. It calls the connection as itself, so those actions don't need to be turned on for agents. See [Coding tools](../coding-tools.md#itsm-servicenow).
