# Managed radars: looking after radars for other people

A managed radar lives in someone else's home, and you keep it running
remotely over Tailscale. This guide covers setting up your tailnet, giving a
radar a public address, installing it and handing it over.

Most of what keeps a managed radar safe is enforced by code that ships with
the device. Two things are properties of the *tailnet* it joins, so they live
in the Tailscale admin console and have to be set there first: what the radar
can reach, and whether its key expires. Both are settled by the same change:
**give managed radars a tag.**

---

## Managed radars and everyone else

There are two kinds of radar, and this document is about the first.

**Managed:** radars you set up for other people and look after remotely.
- The **radar itself** joins your tailnet as a tagged device. Its owner never gets a Tailscale login and never sees your network.
- You can reach the radar (SSH and its web page), and it gets a public address (Funnel) for its owner's app away from home.
- The radar can't reach anything of yours.

What you'll be able to do:
- you can log in to a device on someone else's home network, so **tell them**;
- from that shell you could also reach other devices on their network, so treat it as access they've lent you, not yours to use.

**Everyone else:** bought or built their own.
- They don't join your tailnet.
- Alerts (through the relay), pairing and signed updates work for them exactly as for managed radars.
- A public address, if they want one, comes from their own Tailscale account, through the setup page's "Public web address" step.

## An automatic public address (#48)

A managed radar can get its public address with nothing typed by anyone:
build its image with the **give** switch, set it up with your phone, and
within a few minutes it is on your tailnet as `tag:stratoscan`, with Funnel
on. This replaces the hand-made key in "Preparing a managed radar" below for
radars built from an image; those steps are for hand installs.

How it decides who gets a key:
- The image's switch writes `/etc/stratoscan/give`. That file holds no
  secret and only **asks**. Anyone can build an image from this public code
  with the switch on, so it proves nothing.
- The relay decides. It hands out a key only if one of **your phones**
  paired with that radar while it was asking: from half an hour before the
  radar's first ask to a day after (pairing needs the code on the radar's
  own screen). A pairing from earlier than that counts for nothing, so a
  radar you paired with to test, or to help someone, can't be joined to
  your tailnet later. Or you clicked **Approve** beside it on `/fleet`.
- The key is single use, pre-authorized, tagged, and expires in 10 minutes.
  Each radar gets at most two (the second only if the first's answer was
  lost or the join failed, within an hour), none after it says it joined,
  and the relay hands out at most 10 keys a day, second keys included.
  Revoking the first key when the second is made doesn't remove a device
  the first one already added, so a radar can leave two devices behind:
  check the console. A radar that used both and never joined shows on
  `/fleet` as `issued` with no join date; **Allow again** gives it another
  go.
- The secret that can make keys lives only in the relay's Worker secrets.
  It never goes on a radar or into an image.
- Radars that other people buy or build never join your tailnet. Use a give
  image only for radars you will look after (#62).

**Scanning a radar's pairing code with your phone lets a give-image radar
join your tailnet.** Don't scan radars you didn't build, for example to
"help set one up" at a meetup.

### Once

Do these in this order. The relay stays off until step 5, so a mistake in
the policy never meets a radar.

1. **Wall the tag off** (admin console, Access controls). Start from the
   policy in "The change" below, and also:
   - remove any rule whose `src` is `"*"` (the old default
     `{"action": "accept", "src": ["*"], "dst": ["*:*"]}` is one), or narrow
     it to `autogroup:member`: `*` includes tagged devices;
   - add no rule, grant or SSH rule with `tag:stratoscan` as its source, and
     never give the tag `autogroup:internet` (that would let a radar send its
     traffic out through an exit node of yours);
   - add policy tests, so a later edit that breaks the wall can't be saved:

     ```jsonc
     "tests": [
       {
         "src":  "tag:stratoscan",
         "deny": ["<your-device>:22", "<your-device>:80", "<your-device>:443", "<your-device>:5900"]
       }
     ]
     ```

     One `deny` entry per device and port of yours that matters: its 100.x
     address, a user such as `<you>@example.com`, a tag, or a name you have
     defined under `"hosts"` in the same policy. A bare machine name is not
     accepted, so for the example above define it first:

     ```jsonc
     "hosts": { "<your-device>": "100.x.y.z" }
     ```
   - keep the `nodeAttrs` entry that gives `tag:stratoscan` the `funnel`
     attribute.
2. **DNS** (admin console): MagicDNS and HTTPS certificates on. Funnel needs
   both. Keep the tailnet on its random `tailXXXX` name rather than a custom
   name that says who you are (see "What is public", below).
3. **An OAuth client** (Settings, OAuth clients): scope **Auth Keys,
   write**, tag **`tag:stratoscan`**, and nothing else. No devices scope:
   the relay can then neither see nor change any machine. Keep the client id
   and secret out of git, out of any image and out of chat.
4. **The relay's database**, from `relay/`:

   ```
   npx wrangler d1 execute stratoscan-relay --remote --file=migrations/2026-12-05-tailnet-grants.sql
   ```

   (or each of its three lines with `--command="..."`), then `npm run deploy`.
5. **The secrets**, from `relay/`:

   ```
   npx wrangler secret put TS_OAUTH_CLIENT_ID
   npx wrangler secret put TS_OAUTH_CLIENT_SECRET
   ```

   Optionally set `TAILNET_MAX_GRANTS` under `[vars]` in your
   `wrangler.toml` to below your plan's limit on devices (45 by default).
6. **Your phone**: on `https://relay.example.com/fleet`, first give your
   own radar a name in the fleet table (phones are offered only once a
   radar they are paired with has one). Then, under "Your phones", click
   **Mine** beside your phone. Each phone offered is listed with the start
   of its id, the date it first paired and every radar it is paired with.
   Check those before clicking: another owner's phone, paired with a
   managed radar you named, is listed too, and a phone names itself. Every
   phone marked Mine can approve a radar by pairing with it. A new phone,
   or the app reinstalled, is a new id: mark it again, and click
   **Not mine** beside the old one.

### Each radar

1. Run the **Build factory image** workflow with **give** on, and ring 1
   (a few trusted radars). It is kept as a 14-day artifact named
   `...-give`, and is never published. The repository secrets
   `STRATOSCAN_RELAY_URL` and `STRATOSCAN_SIGNERS` must be set first (your
   relay and your public release key; README, "Running your own version"):
   without them the image builds with a warning, and its radars can't ask for
   an address or take an update.
2. Flash it and power it on. The first power-on finishes the install, about
   ten minutes, and the screen says "Finishing setting up. Keep it plugged
   in." with a turning ring (#137). Leave it plugged in until that goes and
   the setup steps appear: pulling the power part way means the next
   power-on starts it over. Then do first setup yourself: the radar's
   screen or the app, then pair **your** phone with it (the app's last step
   does).
3. Health reports are on from first setup (#135): a give radar turns them
   on once, when it is first set up, unless someone already switched them
   on or off; it makes its key then, on the radar (the image carries none).
   First setup (#136) shows the question with on already chosen, on the
   screen, the setup page and the app; whoever sets it up may turn it off
   there, and that answer is kept.
   Check the screen's Device setup row "Health reports": it says On, and
   within a few minutes "last report" with a time (or the setup page's
   card, ticked). Tell its owner: they can turn them off on the screen or
   the setup page, and the radar never turns them back on. An erase makes
   it a new radar, so its next setup turns them on again. Reports go to
   the relay's maintainer, as every radar's do; outside a fleet nothing
   shows them to you.
4. Within a few minutes the screen's Remote access says "Public address:
   on". It can take a minute to answer the first time. Check it on a phone
   with WiFi off.
5. Run it for an hour on its own charger, as in step 4 of "Preparing a
   managed radar". Before you hand it over, check that these three
   addresses all answer through its public address (each should load, not say
   "Not Found" or "Bad Gateway"):
   - `/api/aircraft`: the planes the screen draws (#115);
   - `/offline-map/meta.json`: its own copy of the map, so the map comes
     up at once and without the internet (#116). It is built within about
     ten minutes of the radar first reaching the internet;
   - `/offline-map/runways.geojson`: the runway outlines.

   Then **unpair your phone from it** in the app: it has
   its key, and unpairing changes nothing on the relay, but a phone left
   paired would get the owner's alerts and keep a link to their radar
   (and uses one of your phone's 20 radar places). Hand it over. The owner
   pairs their own phone; the app picks up the public address from the
   pairing.
6. Watch the public addresses on `/fleet`: every radar that has asked,
   how it was approved (`phone <id>` or `fleet`), when it got a key and when
   it said it joined. Anything there you don't recognize: **Forget** it, and remove its device in the admin console.

If a managed radar is erased (at its owner's home, say), it comes back with
a new id and a new name, `stratoscan-xxxxxx`, shown on its screen under
Remote access while it waits. Its old row on `/fleet` says `erased`. Remove the old
device in the admin console (the relay can't), and click **Approve** beside
the new name on `/fleet`. A radar nobody approves stops asking after two
weeks, until it restarts.

### Turning it off

- **One radar:** its owner turns the public page off on its screen (Remote
  access) or its setup page (Public web address). It is never turned back
  on by itself.
- **One radar, for good:** remove its device in the admin console and
  **Forget** it on `/fleet`.
- **Every new radar:** delete the two secrets
  (`npx wrangler secret delete TS_OAUTH_CLIENT_ID`, and the same for the
  secret). Every radar is then told "off". Delete the OAuth client in the
  admin console as well, to be sure. A give radar that hadn't joined yet
  says "not available right now" and stops asking after two weeks; its
  owner can still use their own Tailscale account on its screen or setup
  page meanwhile.

### What this can't stop

- Root on a managed radar's SD card (whoever holds it) can read the key in the
  seconds before it is used, or use the radar's node afterwards, to put
  another machine on your tailnet as `tag:stratoscan` and publish a page of
  its own under your tailnet's name through Funnel. The ACL wall in step 1
  is what keeps such a machine from reaching anything; the one-key rule,
  the console and `/fleet` are how you'd notice; removing the device ends
  it.
- "Joined" is the radar's word: the relay has no devices scope and can't
  check it. The console is the truth.

### What is public

- Every managed radar's address is `stratoscan-xxxxxx.<tailnet>.ts.net`, so
  anyone with the link to one learns your tailnet's DNS name.
- Certificate Transparency logs list every name in your tailnet that ever
  got an HTTPS certificate: every managed radar, and your own devices with
  certificates. Anyone can count the radars and link them to that name.
- `stratoscan-xxxxxx` is six hex digits of a hash of the radar's id: it says
  nothing about the radar or its owner.

## Preparing a managed radar

Do this before you hand it over, once the policy change below is in place.

1. In the Tailscale admin console, under **Settings → Keys**, generate an auth key that is:
   - **one-off**;
   - **pre-approved**;
   - tagged **`tag:stratoscan`**.

   A device joined with a tagged key is tagged from the start, and tagged devices don't expire.
2. On the radar's setup page, open **Public web address**:
   - paste the key;
   - give it a hostname (for example `stratoscan-000000`; nothing that would identify its owner to the public);
   - turn the public address on.
3. Check it from another network: run `ssh <user>@<hostname>` over the tailnet, and open the public address on a phone with WiFi off.
4. Run it for an hour on the charger and cable it will use at its new home, with the display at normal brightness. Check that `vcgencmd get_throttled` reads `0x0` ([the power fix](power-fix.md), step 10). A weak supply's dips only show under the full load.
5. At its new home, the owner only needs to give it their WiFi, on its screen. Tailscale stays joined when the network changes.

## Why an untagged unit is a problem

A unit set up with a personal auth key joins as a **user-owned node**. It
carries your identity on the tailnet, which has two consequences.

### 1. It can reach your other machines

Checked from an untagged unit, on a tailnet with no rule written to allow it:

```
100.64.0.3:5900    OPEN    <- screen sharing, a laptop
100.64.0.1:80   OPEN    <- a server
100.64.0.1:443  OPEN
```

The radar's owner has physical access. The node key sits in
`/var/lib/tailscale/tailscaled.state`; file mode is irrelevant against
someone holding the SD card. That makes an untagged unit a durable, credentialed
foothold on your private network — not because its owner is untrustworthy,
but because their house, their network, and whoever owns the hardware next
all inherit it.

### 2. Its key expires, and the Funnel dies with it

User-owned node keys expire. When one does, the node drops off the
tailnet and the public Funnel URL stops resolving. Recovery requires
re-authenticating in a browser **signed in to your Tailscale account** — which the radar's owner does not have. The
unit would simply stop working remotely, with no local symptom and nothing
the person holding it could do.

**Tagged nodes have key expiry disabled by default.** This is the larger of
the two reasons to tag, and the one with a date attached.

---

## The change

### Step 1 — policy file (admin console → Access controls)

The tag must exist in `tagOwners` *before* any node can advertise it.

```jsonc
{
  "tagOwners": {
    "tag:stratoscan": ["autogroup:admin"],
  },

  "acls": [
    // ... your existing rules, except any with "src": ["*"]: "*" includes
    // tagged devices, so remove such a rule or narrow it to
    // "autogroup:member" (see "An automatic public address", "Once",
    // step 1) ...

    // You -> the radar units: SSH to maintain, HTTP for the page.
    {
      "action": "accept",
      "src":    ["autogroup:member"],
      "dst":    ["tag:stratoscan:22,80"],
    },

    // There is deliberately NO rule with "src": ["tag:stratoscan"].
    // Tailscale default-denies, so a managed radar can reach nothing on the
    // tailnet. That absence is the security control -- adding a broad rule
    // later silently undoes this whole document.
  ],

  // Funnel is granted per node and is NOT inherited by a tagged node.
  // Without this the public URL stops working the moment you tag the unit.
  "nodeAttrs": [
    {
      "target": ["tag:stratoscan"],
      "attr":   ["funnel"],
    },
  ],
}
```

### Step 2 — on the unit

```bash
sudo tailscale up --advertise-tags=tag:stratoscan --reset
```

This re-authenticates the node. Expect to approve it once in a browser.

### Step 3 — verify, in this order

```bash
# the unit can no longer reach your machines (every line should fail)
for t in <your-other-tailnet-ips>; do
  for p in 22 80 443 5900; do
    timeout 3 bash -c "echo > /dev/tcp/$t/$p" 2>/dev/null \
      && echo "STILL OPEN $t:$p" || echo "blocked $t:$p"
  done
done

# the Funnel still works (nodeAttrs took effect)
tailscale funnel status
curl -o /dev/null -w '%{http_code}\n' https://<unit>.<tailnet>.ts.net/

# key expiry is gone
tailscale status --json | grep -i keyexpiry
```

If the Funnel broke, `nodeAttrs` is missing or misspelled — that is the one
step whose failure is silent until someone on another network tries the URL.

---

## Note on SSH

`fail2ban` is installed and jails `sshd`: 5 failures in 10 minutes earns a
1-hour ban. SSH is key-only on every unit (no
passwords, no root login), so the recovery route when keys fail is the
unit's own screen or its setup page, not SSH.

`ignoreip` exempts `100.64.0.0/10` and `fd7a:115c:a1e0::/48` so a bad run of
passwords can never lock you out of the tailnet recovery path. **That
exemption only helps if the ACL above actually permits you to reach the unit
over the tailnet** — the `dst` rule granting port 22 is what makes it real.
Without that rule the exemption protects a route that does not exist.

Be aware the counter is more sensitive than it looks: one `ssh` invocation
can log more than one failure, so roughly three failed attempts is enough to
trigger a ban. Tune in `/etc/fail2ban/jail.local` if that is too tight:

```bash
sudo fail2ban-client set sshd unbanip <your-ip>   # clear a ban now
sudo fail2ban-client status sshd                  # see what is banned
```


## Installing a managed radar

The installer does the unit-side hardening itself when told the radar is a
managed one (security review 2026-10-04, items 6 and 8). Make one SSH key
pair per fleet first, so a key found on one unit opens nothing else:

```
ssh-keygen -t ed25519 -f ~/.ssh/stratoscan-fleet-<fleet> -C "stratoscan fleet: <fleet>"
```

Then, on the unit, from the checkout. A new unit needs your
`deploy/operator.conf` in it (your relay and release key; start from
`deploy/operator.example.conf`); one that already has them keeps them.

```
sudo MANAGED=1 MAINTAINER_USER=<the unit's login user> \
  MAINTAINER_PUBKEY="$(cat ~/.ssh/stratoscan-fleet-<fleet>.pub)" \
  sh deploy/install-setup-server.sh
```

What that changes, and only that:

- **SSH only over Tailscale.** An nftables rule drops port 22 from anywhere
  but the tailnet (`deploy/stratoscan-managed.nft`). The radar's page stays
  on the LAN for its owner; the public tunnel was outbound-only already.
- **A narrow sudo rule.** The login user may run the maintenance commands
  as root (`deploy/stratoscan-maintainer.sudoers`: apply or check an update,
  restart or look at the StratoScan services, read the journal, reboot) and
  nothing else; Raspberry Pi OS's `NOPASSWD: ALL` is removed and the user
  leaves the `sudo` group. Real changes reach the unit as signed updates.
  Service-file changes, which the updater refuses, need the owner at the
  keyboard; keep them rare.
- **The fleet's key** goes into the user's `authorized_keys`, once.
- **Rollout ring 1.** Releases reach units in rings (README, "A release
  reaches units in rings"): a managed unit starts in ring 1, so it takes a
  release after your own test radar (ring 0) has run it for a day, not at
  the same time. `RING=2` or `RING=3` on the install command puts it later in
  the order; the file is `/etc/stratoscan/ring`.

Writes to the shared stores only from private addresses
(`deploy/92-stratoscan-managed-writes.conf`) used to be on this list; since
2026-10-26 every unit has it.

Nothing here runs on a unit its owner administers: without
`MANAGED=1` the installer skips the whole block (the ring file is written
for every unit; without `MANAGED=1` or `RING=` it says 3, everyone).
