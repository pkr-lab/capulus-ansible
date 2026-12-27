# CLAUDE.md — Arbeitsregeln für capulus-ansible

Ansible-Playbooks und Rollen für das Capulus-Homelab: provisioniert die Ubuntu-Hosts, die k3s-Cluster (TECH, PROD, ENTW), die Kiosk-Raspberry-Pis und die Host-Dienste. Die Workloads rollt ArgoCD aus [capulus-core](https://github.com/pkr-lab/capulus-core) aus. Sprache im Repo ist **Deutsch** (Docs, Commit-Beschreibungen, PR-Texte). Regeln wie in capulus-core.

---

## Harte Regeln

- **Keine neuen Kommentare im Code.** Gilt für YAML, Jinja-Templates, Shell und Makefile. Bestehende Kommentare bleiben, bis die Stelle ohnehin überarbeitet wird; dann die Begründung ins Doc verschieben. Einzige Ausnahme: der Versions-Kommentar `# vX.Y.Z` hinter der Commit-SHA in `uses:`-Zeilen der Workflows (Renovate und Dependabot lesen ihn).
- **Doku liegt nicht in diesem Repo, sondern in [pkr-lab/docs](https://github.com/pkr-lab/docs)** unter `capulus/capulus-ansible/`. Jede Codeänderung bekommt dort einen PR: Rollen-Doc als Ordner unter `02000_Tech/` bzw. `00000_Hardware/` (Übersicht: `0b000_Projekt/0b001_Rollen.md`), Hintergründe (warum) unter `09000_Hintergruende/` (Rollen: `09001_AnsibleRollen.md`). Konventionen stehen in der `CLAUDE.md` von pkr-lab/docs.
- **Vor dem Ändern einer Rolle das Rollen-Doc und den Hintergrund-Eintrag lesen.** Die meisten Eigenheiten existieren, weil der naheliegende Ansatz schon einmal gescheitert ist.
- **Vault-Werte nie anfassen:** `group_vars/user_inventory_vault.yml` und `host_vars/*/vault.yml` sind als Ganzes mit ansible-vault verschlüsselt. `group_vars/all.yml` und einige `vars.yml` sind Klartext mit einzelnen inline verschlüsselten Werten (`!vault |`). Verschlüsselte Dateien und `!vault`-Blöcke nie entschlüsseln, ausgeben, ändern oder neu anlegen; Klartextwerte daneben dürfen geändert werden. Neue oder geänderte Geheimnisse verschlüsselt der Nutzer selbst (`make vault-encrypt-string NAME=<variable>`, `make user-inventory-edit`); Claude nennt ihm dafür den Befehl.
- **Niemals Klartext-Secrets committen.** Neue Geheimnisse gehören in den Vault. gitleaks läuft in der CI (`.gitleaks.toml`).
- **Nie direkt auf `main` arbeiten.** `main` ist geschützt, Änderungen gehen nur per PR hinein. Steht das Arbeitsverzeichnis auf `main`, vor der ersten Änderung einen neuen Branch anlegen (`git switch -c <typ>/<kurzbeschreibung>`, z. B. `feat/backup-retention`, `fix/ca-pin`) und nur dort arbeiten. Den Branch legt Claude an, Commit, Push und PR macht der Nutzer.
- `argocd/bootstrap/*` in capulus-core wird aus der Rolle `argocd` **generiert** (`make render-bootstrap CORE_DIR=<Pfad zu capulus-core>`). Dort nie von Hand ändern, sondern hier Template oder Defaults der Rolle anpassen und neu rendern (im Container meist nicht möglich → dem Nutzer sagen).

---

## Wo was liegt

| Pfad | Inhalt |
|---|---|
| `site.yml` | Hauptplaybook für ControlPlane-0 (`controlplane-0`, TECH) |
| `controlplane-1.yml`, `worker-1.yml` | ControlPlane-1 (k3s-Server) und der Worker mit Watchdogs |
| `k3s-servers-update.yml`, `k3s-upgrade.yml` | Server nacheinander aktualisieren (apt, k3s), nur mit gesundem etcd-Peer |
| `prod.yml`, `entw.yml` | PROD- und ENTW-Cluster in den KVM-VMs |
| `banana-pi-kiosks.yml`, `xibo-kiosks.yml` | Kiosk-Pis (Banana Pi, Raspberry Pi) |
| `alert-caller.yml` | Telefon-Alarmierung (externe VM und Vereinsheim-Pi) |
| `uncordon-node.yml` | von `controlplane-1.yml` und `worker-1.yml` importiert, hebt den Cordon des Nodes auf |
| `render-bootstrap.yml` | erzeugt `argocd/bootstrap/` in capulus-core |
| `vaultwarden-restore.yml` | Wiederherstellung von Vaultwarden |
| `roles/<rolle>/` | `defaults/`, `tasks/`, `templates/`; Tags entsprechen dem Rollennamen mit Bindestrich |
| `inventory/hosts.yml`, `group_vars/`, `host_vars/` | Hosts und Variablen |
| `files/homeserver-root-ca.pem` | Kopie der Root-CA, Quelle der Wahrheit ist `pki/` in capulus-core |
| `requirements.yml` | Galaxy-Collections |

Abhängigkeiten zu capulus-core: die Quellen des alert-caller sind mit Tag und SHA-256 in `roles/alert_caller/defaults/main.yml` gepinnt (`alert_caller_core_ref`); wer den Tag erhöht, muss die Prüfsumme mit erneuern.

---

## Prüfen vor dem Commit

Die CI (`.github/workflows/ci.yml`) hat drei Pflicht-Jobs: `make lint`, Root-CA-Vergleich mit capulus-core, gitleaks.

```bash
pip install -q yamllint ansible-lint
make deps
make lint
cmp files/homeserver-root-ca.pem <(curl -fsSL https://raw.githubusercontent.com/pkr-lab/capulus-core/main/pki/homeserver-root-ca.pem)
```

- `ansible-playbook` gegen echte Hosts (`make check`, `make install`, `make <rolle>`) fragt das Vault-Passwort ab und erreicht das LAN nicht aus der Sandbox. Solche Schritte als Befehl für den Nutzer formulieren statt sie zu versuchen.
- Nur die betroffenen Teile prüfen. Bei Rollenänderungen den passenden Dry-Run-Befehl (`make <ziel>-check` bzw. `--tags <rolle> --check --diff`) vorschlagen.

---

## Code-Stil

- Ansible-Task-Namen deutsch und kleingeschrieben („ethtool installieren“), FQCN-Module (`ansible.builtin.…`).
- Variablen einer Rolle liegen in `roles/<rolle>/defaults/main.yml`, nicht verteilt in Tasks.
- YAML-Dateien enden mit genau einem Zeilenumbruch, keine Leerzeile am Ende (yamllint `empty-lines`).
- Neue Make-Targets bekommen eine `##`-Beschreibung (`make help` listet sie).
- `.ansible-lint` und `.yamllint` bestimmen den Rest; keine neuen Einträge in `skip_list`, ohne es dem Nutzer zu sagen.

---

## Commits und PRs

- **Claude committet und pusht nicht.** Commits, Pushes und PRs macht ausschließlich der Nutzer. Änderungen nur im Arbeitsverzeichnis vorbereiten, am Ende kurz zusammenfassen und einen passenden Commit-Text vorschlagen. Ausnahme nur, wenn der Nutzer es in der jeweiligen Anfrage ausdrücklich verlangt.
- Conventional Commits mit Scope = Rolle/Bereich, Beschreibung auf Deutsch: `feat(k3s): …`, `fix(common): …`, `docs(…): …`. Typen: feat fix docs chore refactor test ci build perf style revert.
  `feat`/`fix` lösen über semantic-release ein Release aus (zentraler Workflow in `pkr-lab/.github`, GitHub-Release und Tag `vX.Y.Z`; `release.yml` setzt `changelog: false`, weil `main` nur per PR änderbar ist, CHANGELOG.md wird deshalb nicht fortgeschrieben). Der Commitlint-Check läuft auf PRs; lokal prüft `git config core.hooksPath .githooks` das Format.
- Ein PR = eine Änderung inkl. zugehöriger Doku. Renovate-PRs nicht manuell nachbauen.
