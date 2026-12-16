# Running GAPA on a Linux server

GAPA runs on a small Ubuntu server and is reachable **only through Tailscale**. The web app listens on the
server's Tailscale address and nowhere else, so it never appears on the public internet.

Every step says where it runs:

- **[Mac]**: a Terminal on your Mac, in the `gapa` repo folder.
- **[Server]**: on the server, after `ssh <you>@<server-ip>` from the Mac (or `ssh <you>@gapa` once Tailscale is up).
- **[Browser]**: a web page.

Lines starting with `#` are comments; don't type them. When `sudo` asks for a password, it wants **your server
user's password**. The terminal shows nothing while you type it; that's normal.

## What goes where

| What | Where on the server | Who can read it |
|---|---|---|
| The code (a git clone) | `/opt/gapa/app` | the `gapa` user |
| The database, settings, diary | `/var/lib/gapa` | only the `gapa` user |
| Secrets: API key, push token, ntfy topic | one file each in `/etc/gapa` | only root and the `gapa` user |
| Non-secret settings (address, port) | `/etc/gapa/gapa.env` | only root and the `gapa` user |
| Web app service | `gapa.service` | runs as `gapa`, always on |
| Every-minute checks | `gapa-tick.timer` → `gapa-tick.service` | runs as `gapa` |
| Hourly update from `main` | `gapa-update.timer` → `gapa-update.service` | runs as root (installs and restarts) |
| Phone alert when a job fails | `gapa-alert@.service` | runs as root (reads the ntfy topic) |

The app runs as its own user, `gapa`, not as you and not as root. If it ever had a bug, the damage would stay inside
`/var/lib/gapa`.

---

## 0. Before you start

- Tailscale is installed and signed in on the server (named `gapa`), the Mac and the phone. Check on the server
  with `tailscale status`.
- The branch you want to run is pushed to GitHub.

## 1. Install the basic tools [Server]

```sh
sudo apt update
sudo apt install -y git curl ca-certificates openssl sqlite3
```

`apt` is Ubuntu's app store for the command line. The minimal Ubuntu image leaves these out.

## 2. Create the `gapa` user [Server]

```sh
sudo useradd --system --create-home --home-dir /opt/gapa --shell /usr/sbin/nologin gapa
sudo chmod 750 /opt/gapa
```

This is a "system" user: nobody can log in as it (`nologin`). Its home folder `/opt/gapa` holds the code.

## 3. Install uv (the Python tool GAPA uses) [Server]

```sh
curl -LsSf https://astral.sh/uv/install.sh | sudo env UV_INSTALL_DIR=/usr/local/bin UV_NO_MODIFY_PATH=1 sh
uv --version
```

This downloads uv's official installer and puts `uv` in `/usr/local/bin`, where every user can run it. uv
downloads the right Python version by itself later.

## 4. Give the server read-only access to the repo (deploy key)

A deploy key is an SSH key that can read **only this one repo** and can't push. If the server were ever
compromised, the attacker would get read access to GAPA's code and nothing else on your GitHub account.

**[Server]** Make the key. It belongs to the `gapa` user and never leaves the server:

```sh
sudo -u gapa mkdir -m 700 -p /opt/gapa/.ssh
sudo -u gapa ssh-keygen -t ed25519 -N "" -C "gapa-server deploy key" -f /opt/gapa/.ssh/github_deploy
sudo cat /opt/gapa/.ssh/github_deploy.pub
```

The last command prints the **public** half (one line starting `ssh-ed25519`). Public keys are safe to copy.
**Never** copy `github_deploy` (no `.pub`): that is the private half.

**[Browser]** github.com → the `gapa` repo → **Settings → Deploy keys → Add deploy key**.
Title: `gapa-server`. Key: paste the `.pub` line. **Leave "Allow write access" unticked.** Click Add key.

**[Server]** Tell SSH which key to use for GitHub, and which GitHub server key to trust:

```sh
printf 'Host github.com\n  IdentityFile ~/.ssh/github_deploy\n  IdentitiesOnly yes\n' | sudo -u gapa tee /opt/gapa/.ssh/config
ssh-keyscan -t ed25519 github.com 2>/dev/null | sudo -u gapa tee /opt/gapa/.ssh/known_hosts
sudo -u gapa ssh-keygen -lf /opt/gapa/.ssh/known_hosts
```

The last line prints a fingerprint. It must be exactly
`SHA256:+DiY3wvvV6TuJJhbpZisF/zLDA0zPMSvHdkr4UvCOqU`. You can double-check that value on GitHub's page
"GitHub's SSH key fingerprints". If it differs, **stop**: you're not talking to the real GitHub.

Test it:

```sh
sudo -u gapa ssh -T git@github.com
# Expected: "Hi <owner>/gapa! You've successfully authenticated, but GitHub does not provide shell access."
```

## 5. Download the code and install it [Server]

```sh
sudo -u gapa git clone --branch main git@github.com:<owner>/gapa.git /opt/gapa/app
sudo -u gapa sh -c 'cd /opt/gapa/app && uv sync --locked --no-dev'
```

Use `--branch <name>` to run a branch other than `main`. `uv sync` creates `/opt/gapa/app/.venv` with Python and
every library GAPA needs; `--locked` installs exactly the versions in `uv.lock`.

## 6. Settings and secrets [Server]

Create the folder (root owns it, the `gapa` group can read it, nobody else can even list it):

```sh
sudo install -d -o root -g gapa -m 750 /etc/gapa
```

**Address the app listens on.** First find the server's Tailscale address (it starts with `100.`):

```sh
tailscale ip -4
sudo install -o root -g gapa -m 640 /opt/gapa/app/deploy/gapa.env.example /etc/gapa/gapa.env
sudo nano /etc/gapa/gapa.env
```

In nano, replace `100.x.y.z` with that address. Save with **Ctrl+O, Enter**, quit with **Ctrl+X**.

**The Anthropic API key.** Make a **new key just for the server** at platform.claude.com → API keys, so you can
revoke it alone if needed. Then:

```sh
sudo install -o root -g gapa -m 640 /dev/null /etc/gapa/anthropic_api_key
sudo nano /etc/gapa/anthropic_api_key
```

The first line creates an empty file that already has the right permissions. In nano, paste the key on one
line, then save and quit. Typing it into nano keeps it out of your shell history.

**Push token** (lets the Mac send Claude Code usage to the server):

```sh
sudo install -o root -g gapa -m 640 /dev/null /etc/gapa/usage_push_token
openssl rand -hex 32 | sudo tee /etc/gapa/usage_push_token >/dev/null
```

**ntfy topic** (where phone notifications go). The topic name works like a password: anyone who knows it can read
your notifications, so it's random:

```sh
sudo install -o root -g gapa -m 640 /dev/null /etc/gapa/ntfy_url
echo "https://ntfy.sh/gapa-$(openssl rand -hex 16)" | sudo tee /etc/gapa/ntfy_url >/dev/null
```

Check that everything is there and private:

```sh
sudo ls -l /etc/gapa
# every line should start with -rw-r----- root gapa
```

## 7. Install the services and the `gapa` command [Server]

```sh
sudo install -m 755 /opt/gapa/app/deploy/gapa /usr/local/bin/gapa
sudo install -m 644 /opt/gapa/app/deploy/systemd/*.service /opt/gapa/app/deploy/systemd/*.timer /etc/systemd/system/
sudo systemctl daemon-reload
```

`/usr/local/bin/gapa` is a small wrapper: typing `gapa test-api` on the server runs the command as the `gapa`
user with the service's settings. Don't start anything yet. The data comes first.

## 8. Move the data from the Mac

**[Mac]** Stop GAPA on the Mac, so the database stops changing, and make a safe copy of it:

```sh
uv run gapa uninstall
sqlite3 data/gapa.db ".backup data/gapa-copy.db"
scp data/gapa-copy.db data/settings.json <you>@<server-ip>:~/
```

`.backup` makes a consistent copy even if something was writing at that moment. `scp` copies files over SSH into
your home folder on the server. If `data/diary` has files in it, also run `scp -r data/diary <you>@<server-ip>:~/`.

**[Server]** Put the files in place, owned by `gapa`, readable by nobody else:

```sh
sudo install -d -o gapa -g gapa -m 700 /var/lib/gapa
sudo install -o gapa -g gapa -m 600 ~/gapa-copy.db /var/lib/gapa/gapa.db
sudo install -o gapa -g gapa -m 600 ~/settings.json /var/lib/gapa/settings.json
# only if you copied a diary:  sudo cp -r ~/diary /var/lib/gapa/ && sudo chown -R gapa:gapa /var/lib/gapa/diary
sudo -u gapa sqlite3 /var/lib/gapa/gapa.db "PRAGMA integrity_check;"   # must print: ok
rm ~/gapa-copy.db ~/settings.json
```

## 9. Firewall: allow the app on Tailscale only [Server]

```sh
sudo ufw allow in on tailscale0 to any port 8765 proto tcp
sudo ufw status verbose
```

This opens port 8765 **only on the Tailscale network interface** (`tailscale0`). The public interface still
allows SSH only. The app also listens only on the `100.x` address, so the protection doesn't rest on the
firewall alone.

## 10. Start GAPA [Server]

```sh
sudo systemctl enable --now gapa gapa-tick.timer
systemctl status gapa --no-pager
systemctl list-timers gapa-tick.timer --no-pager
```

`enable --now` starts both now and after every reboot. `status` should say **active (running)**. To see the logs:

```sh
journalctl -u gapa -n 50 --no-pager          # web app
journalctl -u gapa-tick -n 20 --no-pager     # every-minute checks
```

## 11. Check it works

**[Server]**

```sh
gapa key-status        # Key stored: yes (…abcd)
gapa set-key           # on the server this only asks for the new key's expiry date
gapa test-api          # one tiny Claude call; costs a fraction of a cent
gapa notify-test       # your phone should buzz (needs the ntfy app subscribed to your topic)
sudo ss -tlnp | grep 8765   # must show 100.x.y.z:8765, NOT 0.0.0.0 or your public IP
```

**[Mac or phone, with Tailscale on]** open **http://gapa:8765**.

**[Mac]** prove the public internet can't reach it (this should time out):

```sh
curl -m 5 http://<server-ip>:8765 || echo "good: not reachable publicly"
```

## 12. Send Claude Code usage from the Mac

Claude Code writes its logs on the Mac, so the Mac sends the numbers to the server every 5 minutes.

**[Server]** show the push token so you can type or paste it into the Mac in the next step:

```sh
sudo cat /etc/gapa/usage_push_token
```

**[Mac]**

```sh
uv run gapa set-push-token   # server address: press Enter for http://gapa:8765; then paste the token (hidden)
uv run gapa push-usage       # sends everything once: "Sent N messages to http://gapa:8765"
uv run gapa install-push     # from now on, every 5 minutes in the background
```

The token goes into the Mac's Keychain. If the Mac is off Tailscale, a push simply waits for the next run.

## 13. Automatic updates from `main` [Server]

`gapa-update.timer` checks GitHub once an hour, at a random minute. If `main` has a new commit, it runs
`deploy/update.sh`, which:

1. pulls the new commit (`git pull --ff-only`, as the `gapa` user),
2. installs the libraries (`uv sync --locked`). **If this fails**, it puts the code back to the commit that was
   running, does **not** restart anything, sends a phone alert, and skips that commit until a newer one arrives,
3. installs the `gapa` command and the systemd units from `deploy/systemd/`,
4. restarts the app, and sends a phone alert if it doesn't come back up.

When nothing changed, it only logs "Already up to date" and touches nothing. It runs as root, because it
installs units and restarts services. Git and uv still run as the `gapa` user.

Only code that passed CI should reach `main`. On GitHub, the "Protect main" ruleset (Settings → Rules) only lets
a pull request merge into `main` after the three CI checks pass.

Turn it on:

```sh
sudo systemctl enable --now gapa-update.timer
systemctl list-timers gapa-update.timer --no-pager   # NEXT shows when it runs
```

Failure alerts come from `gapa-alert@.service`, which runs `deploy/alert.sh`. It posts to your ntfy topic with
plain `curl`, so it still works if a bad update broke the app's Python libraries.

## Updating GAPA by hand [Server]

You don't need to wait for the timer:

```sh
sudo systemctl start gapa-update                 # the same as the hourly run; waits until it finishes
sudo journalctl -u gapa-update -n 20 --no-pager  # what it did
```

Or run the script directly to watch it in the terminal. Add `--force` to reinstall and restart even when there's
no new commit:

```sh
sudo sh /opt/gapa/app/deploy/update.sh
```

It needs `sudo`: your own user can't read `/opt/gapa`.

## Useful commands [Server]

| Command | What it does |
|---|---|
| `systemctl status gapa` | Is the app running? |
| `sudo systemctl restart gapa` | Restart the app |
| `journalctl -u gapa -f` | Follow the app's log live (Ctrl+C to stop) |
| `journalctl -u gapa-tick --since today` | Today's background checks |
| `sudo journalctl -u gapa-update --since today` | Today's update checks |
| `systemctl list-timers 'gapa-*' --no-pager` | When the next check and update run |
| `gapa credit` | Estimated API credit left |
| `gapa digest` | Make this week's digest now |

## When something goes wrong

- **`status` shows "activating (auto-restart)"**: usually Tailscale isn't up yet, or `GAPA_HOST` is wrong.
  Compare `tailscale ip -4` with `/etc/gapa/gapa.env`.
- **`http://gapa:8765` doesn't open**: is Tailscale on for that device? Does `http://100.x.y.z:8765` work? If so,
  turn on MagicDNS in the Tailscale admin console (DNS page).
- **No phone notifications**: `sudo cat /etc/gapa/ntfy_url` and check that the topic in the ntfy app is exactly
  the part after `https://ntfy.sh/`. Then run `gapa notify-test`.
- **A "gapa-update.service failed" alert**: `sudo journalctl -u gapa-update -n 50 --no-pager` shows why. If
  `uv sync` failed, the app is still on the previous commit. Fix it in a new pull request, and the next hourly run
  picks it up.
- **"No API key stored"**: `sudo ls -l /etc/gapa/anthropic_api_key` must show `-rw-r----- root gapa`.
