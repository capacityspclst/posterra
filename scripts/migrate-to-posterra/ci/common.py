"""Shared pieces of the migration test (R3): a console client that signs in the way a
browser does, and helpers that run code and SQL inside the cluster.

Standard library only on the runner. Code that talks to services inside the cluster
runs in the Platform API pod, which has Python and httpx.
"""

from __future__ import annotations

import base64
import http.cookiejar
import json
import os
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
from html.parser import HTMLParser
from pathlib import Path
from typing import Any


class Forms(HTMLParser):
    """The forms on a page and their input fields."""

    def __init__(self) -> None:
        super().__init__()
        self.forms: list[dict[str, Any]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = {k: v or "" for k, v in attrs}
        if tag == "form":
            self.forms.append({"action": a.get("action", ""), "fields": {}})
        elif tag == "input" and self.forms and a.get("name"):
            self.forms[-1]["fields"][a["name"]] = (a.get("type", "text").lower(), a.get("value", ""))

    def with_field(self, name: str) -> dict[str, Any] | None:
        return next((f for f in self.forms if name in f["fields"]), None)


class Console:
    """A signed-in console session (oauth2-proxy and Keycloak, like a browser)."""

    def __init__(self, url: str) -> None:
        self.url = url.rstrip("/")
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
        self.opener.addheaders = [("User-Agent", "posterra-migration-test")]

    def _form(self, page: Any, name: str) -> tuple[str, dict[str, str]] | None:
        forms = Forms()
        forms.feed(page.read().decode("utf-8", "replace"))
        form = forms.with_field(name)
        if not form:
            return None
        hidden = {k: v for k, (kind, v) in form["fields"].items() if kind == "hidden"}
        return urllib.parse.urljoin(page.geturl(), form["action"]), hidden

    def sign_in(self, username: str, password: str, new_password: str = "") -> str:
        """Sign in; when Keycloak asks for a new password (a temporary one was given),
        set new_password. Returns the sign-in page's address (its host and path).
        """
        page = self.opener.open(f"{self.url}/", timeout=60)
        signin = urllib.parse.urlsplit(page.geturl())
        form = self._form(page, "password")
        if not form:
            raise SystemExit(f"no sign-in form at {page.geturl()}")
        action, fields = form
        fields.update(username=username, password=password)
        back = self.opener.open(action, data=urllib.parse.urlencode(fields).encode(), timeout=60)
        if urllib.parse.urlsplit(back.geturl()).netloc != urllib.parse.urlsplit(self.url).netloc:
            update = self._form(back, "password-new")
            if not update or not new_password:
                raise SystemExit(f"{username}: sign-in refused at {urllib.parse.urlsplit(back.geturl()).path}")
            action, fields = update
            fields.update({"password-new": new_password, "password-confirm": new_password})
            back = self.opener.open(action, data=urllib.parse.urlencode(fields).encode(), timeout=60)
            if urllib.parse.urlsplit(back.geturl()).netloc != urllib.parse.urlsplit(self.url).netloc:
                raise SystemExit(f"{username}: setting the new password did not finish")
        return signin.netloc + signin.path

    def call(self, method: str, path: str, body: Any = None) -> tuple[int, Any]:
        """An API call: (status, JSON body or text)."""
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(f"{self.url}{path}", data=data, method=method)
        req.add_header("Content-Type", "application/json")
        try:
            with self.opener.open(req, timeout=120) as r:
                raw, status = r.read(), r.status
        except urllib.error.HTTPError as e:
            raw, status = e.read(), e.code
        try:
            return status, json.loads(raw)
        except ValueError:
            return status, raw.decode("utf-8", "replace")

    def ok(self, method: str, path: str, body: Any = None) -> Any:
        status, out = self.call(method, path, body)
        if status >= 300:
            raise SystemExit(f"{method} {path}: {status} {str(out)[:400]}")
        return out


def chat(gateway: str, key: str, model: str, text: str) -> str:
    """One chat completion through the public gateway address with a gateway key."""
    body = {"model": model, "messages": [{"role": "user", "content": text}], "max_tokens": 40}
    req = urllib.request.Request(
        f"{gateway.rstrip('/')}/v1/chat/completions",
        data=json.dumps(body).encode(),
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
    )
    for attempt in range(4):
        try:
            with urllib.request.urlopen(req, timeout=300) as r:
                return json.load(r)["choices"][0]["message"]["content"]
        except urllib.error.HTTPError as e:
            # Right after a move the model may still be loading: the proxy gives up first.
            if e.code in (502, 504) and attempt < 3:
                time.sleep(20)
                continue
            raise SystemExit(f"gateway call with an existing key: {e.code} {e.read()[:300]!r}") from e
    raise AssertionError("unreachable")


def kubectl(ns: str, *args: str, input: str | None = None) -> str:
    r = subprocess.run(["kubectl", "-n", ns, *args], input=input, capture_output=True, text=True)
    if r.returncode != 0:
        raise SystemExit(f"kubectl {' '.join(args[:3])}: {(r.stderr or r.stdout).strip()[:600]}")
    return r.stdout


def secret(ns: str, release: str, key: str) -> str:
    data = json.loads(kubectl(ns, "get", "secret", f"{release}-secrets", "-o", "json"))["data"]
    return base64.b64decode(data[key]).decode()


def in_cluster(ns: str, release: str, script: str, **env: str) -> Any:
    """Run Python in the Platform API pod; its last output line is JSON."""
    # Settings (passwords among them) go on standard input, never on the command line.
    boot = "import json, os, sys; os.environ.update(json.loads(sys.stdin.readline())); exec(sys.stdin.read())"
    args = ["exec", "-i", f"deploy/{release}-platform-api", "-c", "platform-api", "--", "python", "-c", boot]
    out = kubectl(ns, *args, input=json.dumps(env) + "\n" + script)
    return json.loads(out.strip().splitlines()[-1])


def sql(ns: str, release: str, db: str, query: str) -> str:
    return kubectl(
        ns,
        "exec",
        "-i",
        f"{release}-postgres-0",
        "--",
        "sh",
        "-c",
        f'psql -v ON_ERROR_STOP=1 -U "${{POSTGRES_USER:-postgres}}" -d {db} -At',
        input=query,
    ).strip()


# Langflow, as its superuser, inside the cluster: run flows by id and report the answer.
LANGFLOW = r"""
import json, os, httpx
import time
c = httpx.Client(base_url=os.environ["LF"], timeout=600)
for _ in range(4):  # Langflow allows 5 sign-ins a minute
    r = c.post("/api/v1/login", data={"username": "admin", "password": os.environ["PW"]})
    if r.status_code != 429:
        break
    time.sleep(30)
r.raise_for_status()
H = {"Authorization": "Bearer " + r.json()["access_token"]}
out = {}
run = json.loads(os.environ.get("RUN") or "{}")
if os.environ.get("CREATE"):
    for name, data in json.loads(open("/tmp/migration-flows.json").read()).items():
        r = c.post("/api/v1/flows/", headers=H, json={"name": name, "data": data})
        r.raise_for_status()
        out.setdefault("created", {})[name] = r.json()["id"]
    run.update({n: out["created"][n] for n in json.loads(os.environ.get("RUN_CREATED") or "[]")})
key = c.post("/api/v1/api_key/", headers=H, json={"name": "migration-test"}).json()
try:
    for name, fid in run.items():
        r = c.post(f"/api/v1/run/{fid}", headers={"x-api-key": key["api_key"]}, params={"stream": "false"},
                   json={"input_value": "Subject: invoice overdue. Please pay by Friday.", "input_type": "chat",
                         "output_type": "chat"})
        if r.status_code >= 300:
            out.setdefault("ran", {})[name] = f"FAILED {r.status_code} {r.text[:300]}"
        else:
            out.setdefault("ran", {})[name] = r.json()["outputs"][0]["outputs"][0]["results"]["message"]["text"][:200]
finally:
    c.delete(f"/api/v1/api_key/{key['id']}", headers=H)
print(json.dumps(out))
"""


def langflow(
    ns: str, release: str, run: dict[str, str], create: dict[str, Any] | None = None, run_created: list[str] = ()
) -> dict[str, Any]:
    """Run flows (name -> id) as the Studio superuser; with create, first save those
    flows (name -> flow data) and also run the ones named in run_created. One sign-in.
    Returns {"created": {name: id}, "ran": {name: answer}}.
    """
    pod = kubectl(ns, "get", "pod", "-l", "app.kubernetes.io/component=platform-api", "-o", "name").split()[0]
    if create:
        kubectl(
            ns,
            "exec",
            "-i",
            pod,
            "-c",
            "platform-api",
            "--",
            "sh",
            "-c",
            "cat > /tmp/migration-flows.json",
            input=json.dumps(create),
        )
    out = in_cluster(
        ns,
        release,
        LANGFLOW,
        LF=f"http://{release}-langflow:7860",
        PW=secret(ns, release, "langflow-superuser-password"),
        RUN=json.dumps(run),
        CREATE="1" if create else "",
        RUN_CREATED=json.dumps(list(run_created)),
    )
    return out


def private(path: Path, data: Any) -> None:
    """Write JSON only the owner can read (it holds passwords and a key)."""
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(data, f)
