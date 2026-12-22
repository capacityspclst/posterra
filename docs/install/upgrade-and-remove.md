# Upgrade, back up and remove

## Upgrade

Posterra upgrades in place. Your data, passwords, users, agents and keys are kept.

1. **Read the release notes** in [CHANGELOG.md](../../CHANGELOG.md), or on the console's **Releases** page. Anything you must do is under **Upgrade notes**.
2. **Get the new version:**

   ```bash
   cd posterra
   git fetch --tags
   git checkout v0.5.0      # or: git pull, for the latest code on main
   ```

3. **Run the install again**, with the same settings you used the first time:

   | Installed with | Upgrade with |
   |---|---|
   | Laptop | `make up` |
   | DGX Spark | the same `./deploy/local/bootstrap.sh` command, with the same `PROFILE` and `EXTRA_VALUES` |
   | Kubernetes | the same `helm upgrade --install` with the new `--version` (see [step 6 of the Kubernetes guide](kubernetes.md#step-6-install)). The chart brings the matching image. If you copy images into your own registry, copy the new one first |

   The script rebuilds the console image, and Helm restarts only the pods that changed. An upgrade usually takes 1 to 5 minutes.

4. **Check:** `helm list -n posterra` shows a higher revision, `kubectl -n posterra get pods` shows every pod ready, and the account menu in the console shows the new version under **What's new**.

To go back, run `helm rollback posterra -n posterra`, which returns to the previous revision.

### Upgrading from 0.7 or earlier (the old `loom` names)

Up to 0.7.2, an install used the old internal name `loom`: namespace and Helm release `loom`, the `loom` sign-in realm, groups such as `loom-builders`, and the account `loom-admin`. From 0.8 everything is called `posterra`, so the usual `helm upgrade` doesn't apply once. Move the install with the migration instead. It runs on the same cluster, takes a few minutes, and keeps every user, password, key, agent, flow and record:

```bash
python3 scripts/migrate-to-posterra/migrate.py plan                             # what would happen; changes nothing
python3 scripts/migrate-to-posterra/migrate.py run --chart deploy/helm/posterra --yes
# sign in, check your agents and keys, then:
python3 scripts/migrate-to-posterra/migrate.py finish --yes                     # removes the old namespace
```

- `run` backs everything up first and stops at the first failed step. Until `finish`, `migrate.py undo --yes --backup-dir <dir>` puts the old install back exactly as it was.
- `loom-admin` becomes `posterra-admin`, with the same password. Everyone signs in once more afterwards, because the sign-in address changes.
- The audit trail, prompts and spend history keep the old names they were written with. Old metrics in Prometheus start fresh, and old traces age out.

[rename-to-posterra.md](../rename-to-posterra.md) explains each step and how it was tested.

### Things that don't change on upgrade

- **Gateway models.** Model aliases in the values only seed the gateway on the first install. Change models in the console afterwards.
- **Keycloak realm settings.** Keycloak imports the realm only when it doesn't exist yet. Settings you change in the values later, such as turning on Entra ID, must be made in Keycloak's admin console as well. See the [Entra ID runbook](../runbooks/entra-id.md).
- **Passwords.** Generated passwords are created once and kept.

## Back up

Everything Posterra stores is in PostgreSQL and in the volumes of the `posterra` namespace.

**Laptop and Spark (k3d):** all volumes live in `~/.posterra/storage`. Stop the cluster and copy the folder:

```bash
k3d cluster stop posterra
sudo tar czf ~/posterra-backup-$(date +%F).tgz -C ~/.posterra storage
k3d cluster start posterra
```

Also save the passwords, which live in the cluster, not in that folder:

```bash
kubectl -n posterra get secret posterra-secrets -o yaml > ~/posterra-secrets-$(date +%F).yaml
chmod 600 ~/posterra-secrets-*.yaml
```

**DGX Spark (k3s):** volumes are under `/var/lib/rancher/k3s/storage`. Back them up the same way, with k3s stopped (`sudo systemctl stop k3s`).

**Kubernetes:** use your managed PostgreSQL's backups and point-in-time restore, and your vault for the secrets.

## Stop, remove and reinstall

| Command | What happens |
|---|---|
| `k3d cluster stop posterra` | Stops everything and frees memory. `k3d cluster start posterra` brings it back |
| `make down` | Deletes the cluster. **Data is kept** in `~/.posterra/storage`, and `make up` picks it up again |
| `make purge` | Deletes the cluster **and all data**: users, agents, keys, the prompt record, the ledger. It asks first. It cannot be undone |

On a k3s Spark, `make down` uninstalls Posterra but leaves k3s; remove k3s itself with `/usr/local/bin/k3s-uninstall.sh`. Models pulled into Ollama on the host are never removed.

> Because `make down` keeps the data, a later `make up` reuses the old databases and the old passwords. If you want a genuinely fresh start, use `make purge`.

On Kubernetes, `helm uninstall posterra -n posterra` removes Posterra. Persistent volumes and the `posterra-secrets` Secret stay until you delete the namespace.
