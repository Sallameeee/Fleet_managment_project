# Falco: watching a Linux server

Falco reports suspicious activity on a server and in its Docker containers. It only reports; it doesn't block. **Nothing installs it automatically.** Production runs on Railway and Vercel today, where Falco can't run, so this is for the first server of our own.

## What it can see

| Activity | Covered by |
|---|---|
| Processes on the server | Standard rules |
| Shell opened in a container | Standard rules, plus "Unexpected program in the RouteMind API container" |
| Sensitive files read (`/etc/shadow`, our `.env`) | Standard rules, plus "RouteMind settings read by an unexpected program" |
| Gaining more rights | Partly, by the standard rules |
| Container names and images in alerts | Docker socket |
| Network | Connections, not their content. Our rule covers the AWS metadata address. |

## Requirements

- Linux on x86_64 or ARM64, kernel **5.8 or newer** with BTF. Amazon Linux 2023, Ubuntu 22.04+ and Debian 12 qualify.
- The modern eBPF driver is built in: no kernel module, compiler or kernel headers.
- Docker with Compose v2, and root. Falco gets `SYS_ADMIN`, `SYS_RESOURCE` and `SYS_PTRACE`, plus the Docker socket, which is as powerful as root.
- The limits in the Compose file are 512 MB of memory and half a CPU. Measure on a test server first; a busy one may need more.
- No incoming ports. Outgoing only to download the image.

```bash
uname -r                       # 5.8 or newer
ls -l /sys/kernel/btf/vmlinux  # must exist
```

## Install, on a test server first

```bash
sudo mkdir -p /opt/falco
sudo cp -r docker-compose.yml config.d rules.d /opt/falco/
sudo chown -R root:root /opt/falco && sudo chmod -R go-w /opt/falco
cd /opt/falco
sudo docker compose run --rm falco falco --dry-run   # checks settings and rules
sudo docker compose up -d
sudo docker compose logs falco
```

**Check that it works:** `sudo docker exec -it <any container> sh`, then look for "shell" in the logs. Watch it for a week and quieten normal activity before anyone is alerted.

## Operating it

- **Alerts** stay in Docker's log on the server (5 files of 10 MB). An attacker with root can delete them, so send them elsewhere before relying on them, for example with Docker's `awslogs` driver or Falcosidekick (Apache-2.0).
- **Sign-in:** none, because Falco has no web page here.
- **Backup:** nothing to back up; the settings are in git.
- **Upgrade:** change the version and digest in `docker-compose.yml`, run the dry run, then `docker compose up -d`. Renovate proposes new versions.
- **Remove:** `docker compose down`. Nothing stays in the kernel.
