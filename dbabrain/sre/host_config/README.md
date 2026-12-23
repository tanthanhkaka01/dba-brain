# host_config — configuration that belongs to a dbabrain **host**, not to dbabrain

Files here are not read by any dbabrain process — nothing applies them for you. They are the tracked
source of truth for settings an operator applies to the machine a worker runs on, so the machine's
state can be reviewed in a diff instead of being remembered.

**Applying them is a step in standing up a worker.** A file tracked here and never copied to the
host protects nothing. What dbabrain *can* do is notice:
`worker-status` reports a host whose Docker allocation was never pinned.

## `docker-daemon.json` -> `/etc/docker/daemon.json`

Keeps Docker's own address allocation off the ranges an estate routes real databases on.

Docker's default address pool is `172.17.0.0/16 … 172.31.0.0/16`, handed out a `/16` at a time,
and `docker0` itself takes `172.17.0.0/16`. An estate whose inventory has production hosts inside
that space — which is common, because it is private address space like any other — gives Docker and
the databases the same ranges to fight over. When a Docker network claims one of them,
the **host route table** starts sending that traffic into a local bridge, and the database simply
vanishes from the worker while staying perfectly reachable from everywhere else.

Pinning one project fixes nothing: the collision is decided in the host route table, and *any* project can
claim the range. And **a guard that lives on a host does not travel with the code** - applying this file is a
human step on every new worker host. So there are three guards, and the third depends on nobody remembering:

1. **This file** — `bip` moves `docker0` off `172.17.0.0/16`, and `default-address-pools` confines
   every auto-allocated network to `172.31.0.0/16` in `/24` chunks (256 networks).
2. **The generator** — every compose file `dbabrain.sre.create-db-docker` writes pins its own subnet
   in `172.30.0.0/16` (`dbabrain/lib/docker_db_spec.py::lab_network_subnet`), so a lab is safe even
   on a host where this file was never applied.
3. **The check** — `dbabrain.control.cli worker-status` reads the host's actual subnets and compares
   them to `data/network_reservations.json`
   (`dbabrain.lib.network_policy`). On a host where guard 1 was never applied it reports
   `UNCONFINED` **before** anything breaks, and once something is inside the range it names the
   network, the address and the instance in one line. This file and that declaration are two
   statements of one decision; `tests/lib/test_network_reservations.py` is what stops them drifting.

Apply it (worker host, needs root; **restarts the Docker daemon**, which bounces every container —
the labs and the worker's container carry `restart: unless-stopped` and come back on their own; the worker comes back locked):

```bash
sudo cp docker-daemon.json /etc/docker/daemon.json
sudo systemctl restart docker
ip -o -4 addr show docker0          # expect 172.30.0.1/24
```

`default-address-pools` and `bip` are **not** re-read by `systemctl reload docker` — a full restart
is required. Existing networks keep the subnet they were created with, so a project that was
already on a bad range has to be recreated (`docker compose down && up`) before the change reaches
it; `docker network ls` + `docker network inspect` is how you check.

Reserved inside `172.30.0.0/16`, do not hand these to a lab:

| Subnet | Owner |
| --- | --- |
| `172.30.0.0/24` | `docker0` (this file's `bip`) |
| `172.30.240.0/24` | the dbabrain runtime network (the worker's own compose file) |
| `172.30.1.0/24` – `172.30.200.0/24` | derived lab subnets (`lab_network_subnet`) |
