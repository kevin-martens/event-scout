# Event Scout

Self-hosted event and deal discovery for East Flanders, Belgium-wide offers, and trips. A mobile swipe deck learns from saved and passed finds. Public calendars work without API keys. The web app has no login, so use a private network.

## Fresh Ubuntu / Proxmox guest

Install Git and Docker Engine with the Compose v2 plugin in your Ubuntu guest. Run the following as the account that owns the checkout and can access Docker. For the root account, the example uses `/root/github/event-radar`.

```sh
mkdir -p ~/github
git clone https://github.com/kevin-martens/event-scout.git ~/github/event-radar
cd ~/github/event-radar
./install.sh
```

The first run creates `radar.env`, `config/sources.json`, and `data/` inside your checkout. The SQLite database is `data/radar.sqlite3`. Previous installations are never imported. On the same guest, stop the old services before starting this deployment if they still run:

```sh
systemctl disable --now event-radar-jobs.timer event-radar.service
systemctl stop event-radar-jobs.service
```

Open http://127.0.0.1:8042 on the guest, or use your private reverse proxy / Tailscale Serve. For direct LAN access, set `RADAR_BIND` in `radar.env` to the guest's LAN IP and rerun `./install.sh`. You can set `RADAR_PORT` if another app uses 8042. The first collection runs immediately and may take a few minutes. See **Source status** or run `docker compose logs -f jobs`.

## Updates

```sh
cd ~/github/event-radar
git pull --ff-only && ./install.sh
```

Run the installer from the checkout root. It recreates the containers and retains existing settings, custom sources and data. There is no code copy under /opt, no systemd registration, and no named Docker volume. Docker itself manages its standard image, container and log storage. Back up `radar.env`, `config/` and `data/`; stop the containers with `docker compose --env-file radar.env stop` before taking a filesystem copy. Restart with the installer.

## Discovery

- **Discover:** Home includes East Flanders and Belgium-wide listings. Choose All regions or a saved trip. Swipe right to save, left to pass. Skip, Bad date and Too far move a card to Reviewed without training the ranker. Saved finds form a date-ordered timeline. Undo or return a reviewed item to Discover.
- **Trips:** Enter dates and a region. The Polop preset adds a 55 km radius. Events with coordinates are filtered by distance. Entries without coordinates match by region. Add sources for new destinations.
- **Sources:** Visit Gent, PartyPPL's Ghent techno calendar, Gentse Feesten announcements, Benidorm's municipal agenda, Altea Cultural, Spring Festival Alicante, Walibi and Pairi Daiza Halloween pages. Images and descriptions depend on the organizer; unavailable photos use a graphic fallback. Dates and availability can change. Use the original link for booking.
- **Custom feeds:** Add an object with `id`, `name`, `kind: "rss"`, `url`, `region`, and optional `place`, `coords: [latitude, longitude]` and `tags` to `config/sources.json`. RSS publication dates are not used as event dates. Undated entries appear as announcements.
- **Ticketmaster:** An optional free Discovery API key (`RADAR_TICKETMASTER_KEY`) adds listings near Ghent and upcoming trips with coordinates.
- **Manual adds:** Save an event, discount or announcement with a visit date, onsale date and/or booking deadline.

## Newsletters and email

Edit `radar.env` and rerun `./install.sh` after changing credentials. Forward newsletters to a dedicated IMAP inbox or folder. Enable the IMAP settings in the example. The collector reads, without marking as read, up to 60 messages from the last seven days. Direct Cera offer links can become deal cards. Other newsletters appear as announcements under their subject. Forwarding does not extract every event in an arbitrary newsletter.

Enable SMTP to receive up to 15 ranked picks per week and separate alerts for matched approaching sales, deadlines and newly reported limited stock. SMTP on port 587 uses STARTTLS; port 465 uses implicit TLS. Use a provider supporting IMAP/SMTP credentials or app passwords. A worker collects and checks mail about every two hours. The first weekly digest is sent when there are eligible picks, then at most once per ISO week. Preview a digest without sending:

```sh
docker compose --env-file radar.env exec web python radar.py preview
```

## Checks

```sh
python3 -m unittest -v
node --check web/app.js
sh -n install.sh
```
