# multiwanmon

**Multiple WAN Monitor.** A small self-hosted service that watches each internet link (WAN) of a
multi-WAN router and sends an email when a link goes down and another when it comes back.

- Runs as one Docker container on a Linux host in your LAN.
- Everything is configured in a web page. There is no configuration file to edit.
- Tells you **which** link failed, even when the router fails over and nothing seems wrong.
- Python standard library only. No cloud service, no account, no AI.

```
Subject: [WAN] Fiber went down at 03:12

Fiber has not answered since 03:12:40.
Now: Fiber DOWN · Cable UP · LTE UP
```

```
Subject: [WAN] Fiber came back at 03:47 (down for 34 min 25 s)

Fiber came back at 03:47:05, after 34 min 25 s down (03:12:40 → 03:47:05).
Now: Fiber UP · Cable UP · LTE UP
```

Release notes: [CHANGELOG.md](CHANGELOG.md).

## How it works

Your router must be able to route by **source address** (policy routing). You reserve one free
LAN address per WAN and tell the router: "traffic from this address leaves through this WAN only,
with no failover".

multiwanmon holds those addresses and pings a few internet hosts from each of them. The router
sends each ping out through the matching WAN, so when a WAN is dead, the pings from its address
get no answer, and you get the email.

The emails themselves and the web page use the host's normal address, which should keep its
failover, so an alert can leave through any link that still works.

## Requirements

- A Linux host with Docker (Docker Engine with the Compose plugin, or TrueNAS with apps).
  **Docker Desktop on macOS or Windows does not work.**
- IPv4 on the LAN.
- A router with source-address policy routing (most multi-WAN routers have it).
- One free LAN address per WAN, outside the DHCP pool.
- To receive emails: an email account that can send through SMTP with a login and a password.

Cable and Wi-Fi both work on the host.

## Router setup

Do this once, in your router:

1. Choose one free LAN address per WAN, outside the DHCP pool. Example for a LAN
   `192.168.1.0/24` with three links: `192.168.1.241`, `192.168.1.242`, `192.168.1.243`.
2. For each address, create a policy routing rule: source = that address, outgoing interface =
   that WAN **only**. No failover, no backup link, no load balancing for these addresses.

multiwanmon needs no other address. The router will see all of these addresses behind the MAC
address of the Docker host.

## Install

### Docker Compose

Save [compose.yaml](compose.yaml) on the host and start it:

```sh
docker compose up -d
```

The file is used as it is. There is no `.env`. Do not add `hostname:` and keep
`container_name: multiwanmon`.

### TrueNAS

**Apps → Discover Apps → ⋮ → Install via YAML**, name it `multiwanmon` and paste the content of
[compose.yaml](compose.yaml).

### Open it

Go to `http://HOST-ADDRESS:8926`.

The port is the only thing you may want to change in the YAML: edit the **left** number of
`"8926:8926"` (for example `"9000:8926"`). If Docker answers `port is already allocated`,
another program on the host uses that port; choose another one the same way.

## First use

The first visitor creates the administrator password, so open the page right after starting
the container. After that, set up each page; the suggested order is:

1. **Network.** Choose the host interface that is connected to the router (its subnet and
   gateway are shown) and the internet addresses that the links are tested against
   (`1.1.1.1` and `8.8.8.8` by default). Press **Test**; **Save** is unlocked only by a passed
   test of exactly the values on the screen.
2. **WANs.** Add one entry per link: a name (it appears in the emails) and its **Interface IP**,
   the address you reserved for that WAN in the router. The list starts empty.
3. **Notifications.** See [Email](#email) below.
4. **Timings.** Only if you want to change the defaults or the time zone.

The **Status** page then shows every link as UP, checking or DOWN.

### Mandatory test: pull each cable

multiwanmon cannot verify your router rules. You must:

**Unplug each WAN in turn. Exactly the link with the matching name must go DOWN, and come back
UP when you plug it in again.**

If the wrong name goes down, or nothing does, the router rule of that address is wrong (most
often it still has failover). Repeat this test after changing router rules or updating the
router firmware. Note how long the DOWN email takes; see the next section.

## Timings

| Setting | Default | Meaning |
|---|---|---|
| Normal test every | 60 s | time between tests while a link is UP, and again once it is confirmed DOWN |
| Fast test every | 10 s | time between tests from the first failure until the change is confirmed |
| Declare DOWN after | 60 s | how long a link must fail before the DOWN email |
| Declare UP after | 60 s | how long a link must keep answering before the UP email |
| Wait for each answer | 2 s | timeout of each ping |

A link is considered working if **any** of the test addresses answers.

With the defaults, the DOWN email comes 1 to 2 minutes after the link stops answering, and the
UP email about 1 minute after it answers again. The times and the outage duration written in the
emails are the real ones, not the time the email was sent.

**Why UP waits 60 s.** When another link changes state, some routers let a test of a dead link
slip out through a different WAN for a moment. With "UP at the first answer" that produces a
false "came back" email. You can set it to 0, but it is not advised.

**Detection can take longer than the timings.** Some routers keep forwarding a dead WAN's
address through another link for a while after the failure. On a TP-Link ER605 this lasted 1.5
to 3.5 minutes, on and off, so the DOWN email arrived 3 to 5 minutes after the cable was pulled.
The outage is still reported, only later.

The time zone used in the page and in the emails is chosen on this page, from a menu. It starts
as the host's time zone.

## Email

Email is the only notification channel, and it is **off by default**. On the **Notifications**
page tick **Send emails** and fill in the form. Clearing the box later keeps every setting,
the password included.

**Only email services with SMTP and a login + password can send.** That includes Gmail (with an
app password), iCloud, Yahoo, Zoho, most hosting providers and your own mail server. Accounts
that only allow OAuth sign-in are not supported; personal Outlook.com and Hotmail accounts are
in that group. The recipients can be at any provider.

- **Send a test email** sends a 6-digit code to the recipients. **Save** is unlocked only after
  you type that code, so a saved configuration is one that really delivers.
- The password is stored on the host in `/data/config.json` and is never shown again; the box
  shows a masked stand-in. Type over it to change it.
- **Sender address**: leave it empty when the login is already the email address. Otherwise it
  must be an address your provider lets you send as, or the receiving side may discard the
  message (DMARC).

### Gmail example

| Field | Value |
|---|---|
| SMTP server | `smtp.gmail.com` |
| Port | `587` |
| Security | STARTTLS |
| Login | your full Gmail address, e.g. `user@gmail.com` |
| Password | an **app password** (not your normal password) |
| Sender address | empty |

To create the app password:

1. In Gmail click your account picture, then **Manage your Google Account**.
2. Type `app passwords` in the search box and open **App passwords**.
3. Confirm your identity, give it a name such as `multiwanmon` and press **Create**.
4. Copy the 16 letters into the Password box. They are shown only once.

This needs 2-Step Verification on the Google account. An app password gives full access to that
mailbox and is revoked automatically when the account password changes.

### When an email cannot be sent

For example when every link is down. The message waits and is tried again every 30 seconds; the
Status page shows how many are waiting and the last error. Switching "Send emails" off drops
what is waiting.

## Security

- The container mounts `/var/run/docker.sock`, which is **equivalent to root on the host**.
  multiwanmon uses it to create its own LAN network and attach itself to it, so that nothing
  about the network has to be written in the YAML.
- The page is plain HTTP. **Never expose it to the internet.**
- **Viewing needs no password.** Anyone on your LAN can see the link states, the SMTP server and
  login, and the recipients, and can run "Test now". Only changes need the password. The SMTP
  password is never displayed.
- The administrator password has no minimum length.

## Limits

- No Docker Desktop (macOS, Windows).
- multiwanmon creates an **ipvlan** network named `multiwanmon-lan` on the chosen host interface.
  Linux does not allow ipvlan and macvlan on the same interface, so it conflicts with other
  containers that use a macvlan network there.
- If the host is a virtual machine, the hypervisor may have to allow the extra addresses.
- IPv4 only.

## Maintenance

**Update.** `docker compose pull && docker compose up -d`. On TrueNAS: **Apps → Configuration →
Manage Container Images → Pull Image** with `ghcr.io/mhpgaam/multiwanmon:latest`, then open the
app, press **Edit** and **Save** without changing anything. The version is shown in the footer
of every page.

Settings survive an update. So do confirmed outages: a link that was DOWN is not announced a
second time, and its UP email still comes. Emails that were waiting to be sent are lost.

**Forgotten password.** On the host:

```sh
docker exec multiwanmon python3 -m multiwanmon --reset-password
```

No restart is needed. The next visitor is asked for a new password; every other setting is kept.

**Start over.** Erases every setting, the password included:

```sh
docker exec multiwanmon python3 -m multiwanmon --reset-all
```

**Backup.** One file: `/data/config.json` in the `multiwanmon-data` volume. It contains the SMTP
password.

**Log.** `docker logs multiwanmon` shows only state changes and problems, in English and local
time. The compose file limits it to 2 files of 1 MB.

## Not included

By design: public-IP or ASN checks, history and statistics, flapping detection, and channels
other than email. The interface is available in English and Brazilian Portuguese.

## Development

Python 3.11 or newer, no dependencies.

```sh
python3 -m unittest discover -s tests
python3 -m multiwanmon --demo --data ./data     # the web page with simulated links
```

The image is built by GitHub Actions for `amd64` and `arm64` and published to
`ghcr.io/mhpgaam/multiwanmon`.

## License

[MIT](LICENSE)
