# Posterra theme

The chart ships the Posterra look as plain files, so a rebrand is a file swap and
needs no rebuild.

| File | Used by | Change it to rebrand? |
|---|---|---|
| `posterra-theme.css` | Studio and the admin console | **Yes, this is the theme.** All colors, radius and fonts, light (`:root`) and dark (`.dark`). |
| `posterra-mark.svg`, `posterra-mark-dark.svg` | Studio favicon, console header | Yes, the logo. |
| `studio.css` | Studio only | No. It maps Langflow's own CSS variables onto the tokens and holds no colors. |

Chosen theme: **Indigo Thread** (Direction A, with Direction B's voice and
Direction C's node-type colors). Source: `posterra-theme/` in the project files.

## How it is applied

- **Studio (Langflow):** an init container copies Langflow's built frontend,
  adds these files under `/posterra/`, and patches `index.html` (title, favicon,
  stylesheets loaded after Langflow's). Langflow serves the patched copy via
  `LANGFLOW_FRONTEND_PATH`. No Langflow code changes.
- **Admin console:** the console reads the same `posterra-theme.css` at runtime
  from `/theme/posterra-theme.css`, and its components only use the tokens.

## Overriding without editing the chart

Put your own files in a ConfigMap with the same keys and set
`theme.existingConfigMap`. It must hold the same four keys.
