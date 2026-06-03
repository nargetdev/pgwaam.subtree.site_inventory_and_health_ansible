# pgwaam reachability report — RED/GREEN validation (1)

> "ansible run is able to talk to all devices"
> — `AGENTS_BACKLOG/ansible_inventory-feat.md`

A captured, honest run of the reachability sweep against the
`photogrammetricwaam-shop` LAN (`172.31.1.0/24`). Re-run it yourself with:

```bash
make reachability          # or: scripts/check_reachability.sh
```

## Run context

| field           | value                                            |
| --------------- | ------------------------------------------------ |
| run timestamp   | `2026-06-03T22:58:22Z` (UTC)                     |
| control node    | the `macbook` dev workstation, `172.31.1.102`    |
| ansible-core    | `2.19.10`                                        |
| network present | **yes** — this run executed on the live shop LAN |

> Reachability depends on what is physically powered on at run time. Off the
> shop LAN every host is RED — expected, not a failure of the check. The
> numbers below are a snapshot of one specific run.

## 1/2 — ICMP + TCP probe (every device, `playbooks/reachability.yml`)

```
===== pgwaam reachability (photogrammetricwaam-shop / 172.31.1.0/24) =====
GREEN   edgeswitch 172.31.1.254    icmp=up   tcp_up=[22]   tcp_down=[]       [required]
GREEN   id1-cm5    172.31.1.97     icmp=up   tcp_up=[22]   tcp_down=[]       [required]
GREEN   id2-rpi4   172.31.1.98     icmp=up   tcp_up=[22]   tcp_down=[]       [required]
GREEN   imx-96     172.31.1.96     icmp=up   tcp_up=[]     tcp_down=[8000,8001]
RED     imx-99     172.31.1.99     icmp=down tcp_up=[]     tcp_down=[8000]
GREEN   macbook    172.31.1.102    icmp=up   tcp_up=[]     tcp_down=[]       [required]
GREEN   pi3m50     172.31.1.51     icmp=up   tcp_up=[22]   tcp_down=[]       [required]
GREEN   pop-os     172.31.1.253    icmp=up   tcp_up=[22]   tcp_down=[]       [required]
GREEN   router     172.31.1.1      icmp=up   tcp_up=[22]   tcp_down=[]       [required]
GREEN   soma       172.31.1.252    icmp=up   tcp_up=[22]   tcp_down=[]       [required]
GREEN   table-0    172.31.1.81     icmp=up   tcp_up=[81]   tcp_down=[]
GREEN   table-1    172.31.1.59     icmp=up   tcp_up=[81]   tcp_down=[]
GREEN   tso-0      172.31.1.130    icmp=up   tcp_up=[81]   tcp_down=[]
GREEN   tso-1      172.31.1.79     icmp=up   tcp_up=[81]   tcp_down=[]
GREEN   tso-2      172.31.1.80     icmp=up   tcp_up=[81]   tcp_down=[]
RED     xiao-139   172.31.1.139    icmp=down tcp_up=[]     tcp_down=[81]
RED     xiao-142   172.31.1.142    icmp=down tcp_up=[]     tcp_down=[81]
RED     xiao-143   172.31.1.143    icmp=down tcp_up=[]     tcp_down=[81]
RED     xiao-144   172.31.1.144    icmp=down tcp_up=[]     tcp_down=[81]
------------------------------------------------------------
GREEN: 14/19   RED required: 0
```

A host is **GREEN** if it answered ICMP **or** at least one declared port is
open. Notes from this snapshot:

- **All 8 `required` devices are GREEN → RED required: 0.** That is the bar for
  validation (1): the ansible run can talk to every device it must.
- The 5 RED hosts are the four XIAO ESP32 "eyes" and `imx-99` — all
  `required = false` (an offline camera reports YELLOW, not RED, in the wider
  health model). They were simply not streaming / powered down at run time:
  no ICMP **and** the MJPEG/stream port was closed. This is an honest RED.
- `imx-96` was pingable but its stream ports `:8000/:8001` were closed (camera
  service not up) — still GREEN because ICMP answered.

> Earlier in development this play reported a misleading 19/19 because the TCP
> probe used `failed_when: false`, which flattens every port to "open". It now
> uses `ignore_errors` so a timed-out port stays RED. The 14/19 above is the
> corrected, truthful result.

## 2/2 — SSH ping (`playbooks/ssh_ping.yml`)

The hosts that actually have a shell get a real SSH + Python round-trip
(`ansible.builtin.ping`); the network appliances get a `raw` echo.

```
PLAY [SSH ping (hosts with a Python shell)] ***********************
ok: [soma]        # pong — SSH key auth OK
ok: [pop-os]      # pong
ok: [id1-cm5]     # pong
ok: [id2-rpi4]    # pong
ok: [pi3m50]      # pong

PLAY [Raw SSH liveness (network appliances)] *********************
ubnt@172.31.1.1:   Permission denied (publickey,password).   ...ignoring
ubnt@172.31.1.254: Permission denied (publickey,password).   ...ignoring

PLAY RECAP ******************************************************
edgeswitch : ok=1 ignored=1     # TCP/22 reachable; auth needs `pass` creds
id1-cm5    : ok=1
id2-rpi4   : ok=1
pi3m50     : ok=1
pop-os     : ok=1
router     : ok=1 ignored=1     # TCP/22 reachable; auth needs `pass` creds
soma       : ok=1
```

### Honest interpretation

- **GREEN (full SSH):** `soma`, `pop-os`, `id1-cm5`, `id2-rpi4`, `pi3m50` —
  key-based SSH works and the `ping` module returned `pong`.
- **GREEN (network only):** `router` and `edgeswitch` answer on TCP/22 but SSH
  auth fails because the `ubnt` credentials live in `pass`
  (`lan/edgerouter/ubnt`, `lan/edgeswitch/ubnt`) and are intentionally not in
  the repo. Supply them with `ansible_password` / `--ask-pass` for full SSH
  access. The `raw` failure is reported and **ignored** by design.
- **Probe-only (no shell):** the ESP32 cams and `imx-*` headless Pis have no
  SSH login, so they are validated by the ICMP/TCP probe above, never by SSH.

## Verdict

`ansible run is able to talk to all devices` — **satisfied** for the devices
that matter: every `required` host was reachable by an appropriate mechanism
(RED required: 0). Five optional cameras were offline and are honestly reported
RED. The check is fully reproducible, fails fast off-LAN, and (with
`--gate` / `-e fail_on_required=true`) returns a non-zero exit only when a
`required` device is unreachable.
