# Deploy to a DigitalOcean droplet

Puts Football Frenzy at `https://football.altamashali.com` on Ubuntu 24.04. Gunicorn runs the app, systemd keeps it running, and Nginx handles HTTPS. It can share a droplet with other projects, such as Busy Bank.

## 1. Add the DNS record

Where you manage DNS for `altamashali.com`, add an **A** record named `football` with the droplet's IP address.

## 2. Set up the server (once per droplet)

Skip this if the droplet already runs another project set up this way. Run these, and everything below, on the droplet as root.

```bash
apt update && apt install -y git nginx certbot python3-certbot-nginx
curl -LsSf https://astral.sh/uv/install.sh | env UV_INSTALL_DIR=/usr/local/bin sh
ufw allow OpenSSH
ufw allow 'Nginx Full'
ufw enable
```

## 3. Install the app

Football Frenzy uses port 8001. First check that nothing else does; this should print nothing:

```bash
ss -ltnH 'sport = :8001'
```

If it prints a line, pick another port and change it in `deploy/footballfrenzy.service` and in all three places in `deploy/nginx.conf`.

```bash
adduser --system --group --home /opt/football-frenzy --no-create-home footballfrenzy
git clone https://github.com/altamashali/football-frenzy.git /opt/football-frenzy
cd /opt/football-frenzy
chown -R footballfrenzy:footballfrenzy /opt/football-frenzy
sudo -u footballfrenzy uv sync --locked --no-dev --no-managed-python
```

There is no `.env` file to fill in. The app creates its own secret key and database on first start.

If the repo is private, add a read-only deploy key on GitHub and clone over SSH.

## 4. Start it

```bash
cp deploy/footballfrenzy.service /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now footballfrenzy
systemctl status footballfrenzy
```

## 5. Connect the subdomain and turn on HTTPS

Wait until `ping football.altamashali.com` shows the droplet's IP address, then:

```bash
cp deploy/nginx.conf /etc/nginx/sites-available/footballfrenzy
ln -s /etc/nginx/sites-available/footballfrenzy /etc/nginx/sites-enabled/
nginx -t && systemctl reload nginx
certbot --nginx -d football.altamashali.com --redirect
```

Sign-in only works over HTTPS, so it fails until the last command has finished. Certbot renews the certificate by itself.

## Update after pushing new code

```bash
cd /opt/football-frenzy
sudo -u footballfrenzy git pull
sudo -u footballfrenzy uv sync --locked --no-dev --no-managed-python
systemctl restart footballfrenzy
```

Open chat tabs reconnect by themselves within a few seconds. If `deploy/footballfrenzy.service` changed, copy it again and run `systemctl daemon-reload` before the restart.

## Look after it

- **Search engines:** every page carries a `noindex` header, so the site stays out of search results. Check it with `curl -sI https://football.altamashali.com | grep -i robots`.
- **Logs:** `journalctl -u footballfrenzy -n 50`
- **Data:** everything is in `/opt/football-frenzy/instance/football_frenzy.db`. Turn on DigitalOcean backups. To make a copy yourself, use `sqlite3 football_frenzy.db ".backup copy.db"` (after `apt install sqlite3`); copying the file directly can miss recent messages.
- **Capacity:** up to about 200 chat tabs can be connected at once, and 20 from one IP address. Raise `--threads` in the service file for more, but keep `--workers 1`: who is online is tracked in memory, so people on different workers wouldn't see each other's live messages.
