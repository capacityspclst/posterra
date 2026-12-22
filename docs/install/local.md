# Install on a laptop or workstation

This installs Posterra on one machine, using k3d (Kubernetes running inside Docker) and models from Ollama on the same machine. Nothing is exposed to your network: the URLs only work on this machine.

**Time:** 20 to 40 minutes, most of it downloading images and models.

## Step 1. Check the machine

| | Minimum | Recommended |
|---|---|---|
| Memory | 16 GB | 32 GB |
| Free disk | 40 GB | 80 GB |
| CPU | 4 cores | 8 cores |
| OS | macOS 13+ (Intel or Apple Silicon), or a recent 64-bit Linux | |

Port **80** must be free. Check with:

```bash
# macOS and Linux: nothing should be listed
sudo lsof -iTCP:80 -sTCP:LISTEN
```

If something is listening (a local web server, another Kubernetes, AirPlay Receiver on some Macs), stop it first.

On Windows, use a Linux distribution under WSL2 with Docker Desktop's WSL integration turned on, and run every command inside WSL. This setup has not been tested as much as macOS and Linux.

## Step 2. Install the tools

You need five tools: Docker, k3d, kubectl, Helm and Ollama, plus git.

**macOS** (with [Homebrew](https://brew.sh)):

```bash
brew install --cask docker      # Docker Desktop; open it once so it starts
brew install k3d kubectl helm git
brew install ollama
```

**Ubuntu or Debian:**

```bash
# Docker Engine: https://docs.docker.com/engine/install/ubuntu/
sudo usermod -aG docker $USER    # then log out and back in

curl -s https://raw.githubusercontent.com/k3d-io/k3d/main/install.sh | bash
sudo snap install kubectl --classic
sudo snap install helm --classic
curl -fsSL https://ollama.com/install.sh | sh
```

Check that everything is there:

```bash
docker info --format '{{.ServerVersion}}'   # prints a version, not an error
k3d version
kubectl version --client
helm version --short
ollama --version
```

**Docker Desktop memory (macOS and Windows).** Docker Desktop gives containers only part of your memory by default. Open **Settings → Resources** and give it at least **12 GB** (16 GB is better). Ollama runs outside Docker, so leave the rest for it.

## Step 3. Make Ollama reachable from the cluster (Linux only)

On macOS, skip this step.

On Linux, Ollama listens on `127.0.0.1` only, which the cluster cannot reach. Make it listen on all addresses, then block the port from your network:

```bash
sudo systemctl edit ollama
```

Add these lines in the editor that opens, then save:

```ini
[Service]
Environment="OLLAMA_HOST=0.0.0.0:11434"
```

```bash
sudo systemctl restart ollama
# Keep Ollama private: replace eth0 with your network interface (ip -br link)
sudo ufw deny in on eth0 to any port 11434
```

## Step 4. Get Posterra

```bash
git clone https://github.com/capacityspclst/posterra
cd posterra
```

To install a specific release instead of the latest code, check out its tag, for example `git checkout v0.4.0`.

## Step 5. Install

```bash
make up
```

`make up` runs `deploy/local/bootstrap.sh`, which:

1. Picks the `personal` profile.
2. Pulls the three starter models into Ollama: `qwen2.5:7b`, `llama3.2:3b` and `nomic-embed-text` (about 7 GB).
3. Creates a k3d cluster called `posterra`, with its data in `~/.posterra/storage`.
4. Builds the console image from your checkout and loads it into the cluster.
5. Installs the Helm chart and waits until every pod is ready.
6. Prints URLs and credential retrieval commands. New personal clusters bind ingress to 127.0.0.1. Set K3D_HTTP_BIND to a specific LAN address before creating the cluster to share access. Existing cluster bindings are preserved.

The end of the output looks like this. Retrieve the password privately when signing in.

```text
Posterra is up
  Studio (builders):       http://studio.posterra.localtest.me
  Admin console:           http://console.posterra.localtest.me
  Gateway admin (LiteLLM): http://gateway.posterra.localtest.me/ui   (break-glass)
  Traces (Langfuse):       http://traces.posterra.localtest.me
  Sign-in (Keycloak):      http://auth.posterra.localtest.me/realms/posterra/account

  Retrieve posterra-admin-password privately: kubectl -n posterra get secret posterra-secrets -o jsonpath='{.data.posterra-admin-password}' | base64 -d
```

If you lose them, read them back at any time:

```bash
kubectl -n posterra get secret posterra-secrets -o jsonpath='{.data.posterra-admin-password}' | base64 -d; echo
kubectl -n posterra get secret posterra-secrets -o jsonpath='{.data.posterra-builder-password}' | base64 -d; echo
```

## Step 6. Check it works

```bash
make status   # every pod Running and READY, for example 1/1
make test     # signs in, opens Studio, calls a real model through the gateway
```

`make test` ends with `Phase: Succeeded` for each test. The first model call can take a minute while Ollama loads the model.

## Step 7. Sign in

Open **http://console.posterra.localtest.me** and sign in as `posterra-admin` with the password from step 5. You land on **Home**.

Continue with [First steps](first-steps.md).

## Smaller machines

On a 16 GB machine, turn off the trace store and use the small model for everything:

```bash
cat > ~/posterra-small.yaml <<'YAML'
langfuse:
  enabled: false
observability:
  tier: off
models:
  aliases:
    - { name: agent-default, provider: ollama, type: chat, model: llama3.2:3b }
    - { name: agent-fast,    provider: ollama, type: chat, model: llama3.2:3b }
    - { name: embed-default, provider: ollama, type: embedding, model: nomic-embed-text }
YAML
EXTRA_VALUES=~/posterra-small.yaml make up
```

Model aliases in the values only seed the gateway on the first install. After that, change models on the console's **Models** page.

## Stopping and starting

```bash
k3d cluster stop posterra    # frees memory, keeps everything
k3d cluster start posterra   # back in a minute or two
```

To remove Posterra, see [Upgrade, back up and remove](upgrade-and-remove.md).
