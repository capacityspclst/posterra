"""Sign in to a fresh Posterra install the way a person does, and check who we are.

Opens the console, follows the redirect to the Keycloak login page, submits the
username and password, follows the redirects back, then reads /api/me.

    python3 scripts/ci/sign_in.py https://console.posterra.example posterra-admin PASSWORD_FILE [VERSION]

Exits non-zero with a reason when any step fails. Uses only the standard
library, and the system's trusted certificate authorities.
"""

from __future__ import annotations

import http.cookiejar
import json
import sys
import urllib.parse
import urllib.request
from html.parser import HTMLParser


class LoginForm(HTMLParser):
    """The first POST form that has a password field."""

    def __init__(self) -> None:
        super().__init__()
        self.forms: list[dict] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        """Collect each form and its input fields."""
        a = {k: v or "" for k, v in attrs}
        if tag == "form":
            self.forms.append({"action": a.get("action", ""), "method": a.get("method", "get").lower(), "fields": {}})
        elif tag == "input" and self.forms and a.get("name"):
            self.forms[-1]["fields"][a["name"]] = (a.get("type", "text").lower(), a.get("value", ""))

    def login(self) -> dict | None:
        """The first POST form with a password field, or None."""
        for f in self.forms:
            if f["method"] == "post" and any(t == "password" for t, _ in f["fields"].values()):
                return f
        return None


def main() -> None:
    """Sign in to the console through Keycloak as the admin, like a browser, and check
    /api/me says admin and, if given, the expected version. Exits with a message on
    any failure.
    """
    console, username, password_file = sys.argv[1].rstrip("/"), sys.argv[2], sys.argv[3]
    version = sys.argv[4] if len(sys.argv) > 4 else ""
    with open(password_file) as f:
        password = f.read().strip()

    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
    opener.addheaders = [("User-Agent", "posterra-install-check")]

    page = opener.open(f"{console}/", timeout=30)
    form = LoginForm()
    form.feed(page.read().decode("utf-8", "replace"))
    login = form.login()
    if not login:
        sys.exit(f"No sign-in form at {page.geturl()}")
    if not urllib.parse.urlsplit(page.geturl()).netloc.startswith("auth."):
        sys.exit(f"The console sent us to {page.geturl()}, not to the sign-in page")

    fields = {name: value for name, (kind, value) in login["fields"].items() if kind == "hidden"}
    fields.update(username=username, password=password)
    action = urllib.parse.urljoin(page.geturl(), login["action"])
    back = opener.open(action, data=urllib.parse.urlencode(fields).encode(), timeout=30)
    if urllib.parse.urlsplit(back.geturl()).netloc != urllib.parse.urlsplit(console).netloc:
        ended = urllib.parse.urlsplit(back.geturl())
        sys.exit(f"Sign-in ended at {ended.netloc}{ended.path}, not the console: wrong password, or a required action")

    me = json.load(opener.open(f"{console}/api/me", timeout=30))
    print(f"Signed in as {me['username']} (admin: {me['is_admin']}), Posterra {me['version']}")
    if me["username"] != username or not me["is_admin"]:
        sys.exit("Signed in, but not as the platform admin")
    if version and me["version"] != version:
        sys.exit(f"The console runs Posterra {me['version']}, expected {version}")


if __name__ == "__main__":
    main()
