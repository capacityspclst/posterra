# Install on an NVIDIA DGX Spark

The DGX Spark (GB10, arm64, 128 GB of memory shared by CPU and GPU) runs Posterra in one of two ways. Pick the one that matches your Spark:

| Your Spark | Profile | Models | Needs sudo |
|---|---|---|---|
| The GPU is free | `dgx-spark` | Posterra runs its own models as GPU pods | Once, to install k3s |
| The GPU already runs a vLLM server in Docker, used by other tools | `dgx-spark-shared` | Posterra uses that server, plus a small CPU model | No |

Both start the same way.

## Before you start (both ways)

1. **Sign in to the Spark** over SSH or at its desktop, as a normal user who can run `docker` (try `docker ps`).
2. **Install kubectl and Helm** if they are missing:

   ```bash
   sudo snap install kubectl --classic
   sudo snap install helm --classic
   ```

3. **Decide how people will reach Posterra.** On the Spark itself, the default `posterra.localtest.me` URLs work. To use Posterra from other machines, use the Spark's IP address with [sslip.io](https://sslip.io), a public DNS name that maps `100-64-0-10.sslip.io` to `100.64.0.10`. A Tailscale address keeps Posterra off your office network. Find it with `tailscale ip -4` (or `ip -br addr` for the LAN address).

   In the commands below, replace `100.64.0.10` and `100-64-0-10` with your address.

4. **Get Posterra:**

   ```bash
   git clone https://github.com/capacityspclst/posterra
   cd posterra
   git config user.email you@example.com   # only if you will commit from here
   ```

## A Spark with a free GPU

Check that the GPU is free: `nvidia-smi` should list no large processes.

```bash
POSTERRA_BASE_DOMAIN=100-64-0-10.sslip.io ./deploy/local/bootstrap.sh
```

The script detects the Spark and picks `dgx-spark`. It then:

1. Asks for your password once and installs k3s with the NVIDIA runtime (`deploy/local/k3s-gpu.sh`).
2. Installs the NVIDIA device plugin with four time slices, so the vLLM and Ollama pods share the GPU.
3. Installs Posterra. The first install downloads about 80 GB of models, so allow **one to two hours**. Follow progress in a second terminal:

   ```bash
   export KUBECONFIG=~/.kube/posterra-k3s.yaml
   kubectl -n posterra logs -f deploy/posterra-vllm
   ```

The models it serves:

| Alias | Model | Runs on |
|---|---|---|
| `agent-default` | gpt-oss-20b | vLLM pod on the GPU |
| `agent-reasoning` | gpt-oss:120b | Ollama pod on the GPU |
| `agent-fast` | qwen3:8b | Ollama pod on the GPU |
| `embed-default` | bge-m3 | Ollama pod on the GPU |

From now on, every `kubectl` and `make` command on this Spark needs `export KUBECONFIG=~/.kube/posterra-k3s.yaml` first (add it to `~/.bashrc`).

Continue at [Check it works](#check-it-works).

## A Spark that already runs vLLM

### 1. Find the vLLM server

```bash
docker ps --format '{{.Names}}\t{{.Ports}}' | grep -i vllm
```

Note the container name (for example `llm-stack-vllm-1`) and its port (usually `8000`). Then find its Docker network and the name of the model it serves:

```bash
docker inspect llm-stack-vllm-1 --format '{{range $k, $v := .NetworkSettings.Networks}}{{$k}}{{"\n"}}{{end}}'
curl -s http://localhost:8000/v1/models | grep -o '"id":"[^"]*"'
```

### 2. Point Posterra at it

If your server is not `llm-stack-vllm-1:8000` serving `gpt-oss-120b`, make a values file with your names:

```bash
cat > ~/posterra-spark.yaml <<'YAML'
models:
  vllm:
    hostUrl: http://<container-name>:<port>/v1
  aliases:
    - { name: agent-default,   provider: vllm,   type: chat,      model: <served model id> }
    - { name: agent-reasoning, provider: vllm,   type: chat,      model: <served model id> }
    - { name: agent-fast,      provider: ollama, type: chat,      model: qwen3:8b }
    - { name: embed-default,   provider: ollama, type: embedding, model: bge-m3 }
YAML
```

### 3. Check the memory

The vLLM server keeps most of the 128 GB. Posterra needs about **9 GB** for the platform, plus up to **7 GB** while the CPU model (`qwen3:8b`) is loaded.

```bash
free -g    # the "available" column should show 16 or more
```

If it shows less, stop other containers you don't need before installing.

### 4. Install

```bash
PROFILE=dgx-spark-shared \
K3D_NETWORK=<vllm docker network> \
K3D_HTTP_BIND=100.64.0.10 K3D_HTTPS=0 \
POSTERRA_BASE_DOMAIN=100-64-0-10.sslip.io \
PULL_MODELS=0 \
EXTRA_VALUES=~/posterra-spark.yaml \
  ./deploy/local/bootstrap.sh
```

What each setting does:

| Setting | Why |
|---|---|
| `PROFILE=dgx-spark-shared` | Uses the shared profile instead of the GPU profile |
| `K3D_NETWORK` | Joins the cluster to the vLLM container's network, so the gateway can call it by name. **Only read when the cluster is created**, so get it right on the first install |
| `K3D_HTTP_BIND` | Publishes port 80 on that address only, so only people who can reach it (for example over Tailscale) see Posterra |
| `K3D_HTTPS=0` | Doesn't publish port 443 |
| `POSTERRA_BASE_DOMAIN` | Makes the URLs work from other machines |
| `PULL_MODELS=0` | Ollama runs inside the cluster in this profile, so nothing is pulled on the host |
| `EXTRA_VALUES` | Your values file from step 2. Leave it out if you didn't need one |

The install takes 20 to 40 minutes the first time. It needs no sudo.

## Check it works

```bash
kubectl -n posterra get pods    # about 21 pods Running and READY
helm test posterra -n posterra --logs
```

Bootstrap prints the URLs and credential retrieval commands. To retrieve the admin password privately:

```bash
kubectl -n posterra get secret posterra-secrets -o jsonpath='{.data.posterra-admin-password}' | base64 -d; echo
```

Open `http://console.100-64-0-10.sslip.io` from any machine that can reach the address, and sign in as `posterra-admin`.

Continue with [First steps](first-steps.md).

## Upgrading a Spark

Pull the new code and run the same command again:

```bash
git pull
PROFILE=dgx-spark-shared POSTERRA_BASE_DOMAIN=100-64-0-10.sslip.io PULL_MODELS=0 ./deploy/local/bootstrap.sh
```

An upgrade takes 1 to 3 minutes. `K3D_NETWORK` and `K3D_HTTP_BIND` are not needed again, because the cluster already exists. The base domain is kept automatically, but passing it is harmless. Check `free -g` before upgrading a shared Spark. More in [Upgrade, back up and remove](upgrade-and-remove.md).
