# DockAccess

One web page with a button for every web UI of your Docker containers, so you no longer have to remember which app uses which port.

## The problem

A home server or small lab collects containers quickly. Each web UI sits on its own port, some managed by TrueNAS, some by Dockge or plain Docker Compose, some on another machine. Bookmarks go stale. DockAccess scans and builds the list for you.

## Features

- Lists published ports that answer HTTP or HTTPS, one button per web UI.
- Optional TrueNAS SCALE support: TrueNAS apps appear with their proper names and portal buttons.
- Several servers on one page, using the same image in agent mode.
- Manual bookmarks, checked for availability on every refresh.
- Edit mode: add bookmarks and servers, hide or rename entries.
- Two optional passwords: one to view the page, one to edit.
- Automatic scan on a schedule, plus a Refresh button.
- Platforms: `linux/amd64` and `linux/arm64`.

## Tested setup

**Requirements:** DockAccess currently reads containers from two sources:

- **TrueNAS SCALE API** (optional): **currently the only supported NAS system is TrueNAS SCALE, in the tested version `27.0.0-RC.1`.** Other versions have not been tested. There is no API integration for other NAS software yet; it is on the [TODO list](#todo-list).
- **Docker socket**: the host's `/var/run/docker.sock`, preferably through a read-only socket proxy (recommended, used in the examples below). Direct access to the mounted socket file is also possible with `DOCKER_PROXY_URL=unix:///var/run/docker.sock`.

**How it was tested on TrueNAS SCALE:** with the TrueNAS API connection, and only deployed through [Dockge](https://github.com/louislam/dockge). It has not been tested through the built-in apps interface of TrueNAS SCALE, nor by running the containers directly without a management interface such as Dockge.

> **Security warning:** use the socket proxy. Without it the dashboard container holds the Docker socket itself, so anyone who breaks into it gets root access to the server. Mounting the socket read-only (`:ro`) does not prevent this.

## Quick start (Docker Compose)

Create a folder with these two files.

`compose.yaml`

```yaml
services:
  dashboard:
    image: mikealmogy/dockaccess:${DASHBOARD_IMAGE_TAG}
    container_name: dockaccess
    restart: unless-stopped
    read_only: true
    cap_drop: [ALL]
    security_opt: ["no-new-privileges:true"]
    tmpfs: ["/tmp"]
    env_file: [.env]
    ports:
      - "${DASHBOARD_PORT}:8080"
    volumes:
      - ./data:/data
    networks: [default, internal]
    depends_on: [docker-proxy]

  docker-proxy:
    image: wollomatic/socket-proxy:${DOCKER_PROXY_IMAGE_TAG}
    container_name: dockaccess-docker-proxy
    restart: unless-stopped
    user: "65534:${DOCKER_GID}"
    read_only: true
    cap_drop: [ALL]
    security_opt: ["no-new-privileges:true"]
    command:
      - "-listenip=0.0.0.0"
      - "-allowfrom=dockaccess"
      - "-allowGET=(/v1\\..{1,2})?/containers/json"
    volumes:
      - /var/run/docker.sock:/var/run/docker.sock:ro
    networks: [internal]

networks:
  internal:
    internal: true
```

`.env`

```ini
DASHBOARD_IMAGE_TAG=2.2.0
DOCKER_PROXY_IMAGE_TAG=1.13.1
# Group id of the Docker socket: stat -c %g /var/run/docker.sock
DOCKER_GID=999
DASHBOARD_PORT=8888
DOCKER_PROXY_URL=http://docker-proxy:2375
# Address of this server as your browser reaches it
DASHBOARD_HOST=192.0.2.10
DASHBOARD_SERVER_NAME=My server
SCHEDULER_INTERVAL_HOURS=24
# Optional passwords (empty = open)
DASHBOARD_VIEW_PASSWORD=
DASHBOARD_EDIT_PASSWORD=
# Optional TrueNAS SCALE API (set both or neither). Use a read-only key.
TRUENAS_WS_URL=
TRUENAS_API_KEY=
```

Run `docker compose up -d` and open `http://<server>:8888/`.

## Settings

| Variable | Meaning |
| --- | --- |
| `DASHBOARD_HOST` | Server address used to test ports and build the buttons. |
| `DASHBOARD_PORT` | Port on which the page opens. |
| `DASHBOARD_SERVER_NAME` | Name shown on this server's cards. |
| `DOCKER_PROXY_URL` | Where the container list is read from. |
| `DOCKER_GID` | Group id of the Docker socket on the host. |
| `DASHBOARD_VIEW_PASSWORD` | Optional password to open the page. |
| `DASHBOARD_EDIT_PASSWORD` | Optional password for edit mode. |
| `TRUENAS_WS_URL` | Optional, for example `wss://<truenas>/api/current`. |
| `TRUENAS_API_KEY` | Optional read-only TrueNAS API key. |
| `SCHEDULER_INTERVAL_HOURS` | Hours between automatic scans. |

## Container labels (optional)

| Label | Effect |
| --- | --- |
| `dashboard.name` | Display name. |
| `dashboard.url` | Exact address to open. |
| `dashboard.hide=true` | Hide the container. |
| `dashboard.port.<PORT>` | Button name for that port. |

## Several servers

On every other machine run the same image in agent mode. The agent has no page; it answers `GET /api/entries` with its container list. Use this `compose.yaml`:

```yaml
services:
  agent:
    image: mikealmogy/dockaccess:${DASHBOARD_IMAGE_TAG}
    container_name: dockaccess-agent
    restart: unless-stopped
    read_only: true
    cap_drop: [ALL]
    security_opt: ["no-new-privileges:true"]
    tmpfs: ["/tmp"]
    environment:
      DASHBOARD_MODE: agent
      PORT: "8890"
      DOCKER_PROXY_URL: http://docker-proxy:2375
      DASHBOARD_HOST: ${DASHBOARD_HOST}
      AGENT_TOKEN: ${AGENT_TOKEN}
    ports:
      - "${AGENT_PORT}:8890"
    volumes:
      - ./data:/data
    networks: [default, internal]
    depends_on: [docker-proxy]

  docker-proxy:
    image: wollomatic/socket-proxy:${DOCKER_PROXY_IMAGE_TAG}
    container_name: dockaccess-agent-proxy
    restart: unless-stopped
    user: "65534:${DOCKER_GID}"
    read_only: true
    cap_drop: [ALL]
    security_opt: ["no-new-privileges:true"]
    command:
      - "-listenip=0.0.0.0"
      - "-allowfrom=dockaccess-agent"
      - "-allowGET=(/v1\\..{1,2})?/containers/json"
    volumes:
      - /var/run/docker.sock:/var/run/docker.sock:ro
    networks: [internal]

networks:
  internal:
    internal: true
```

Its `.env` needs `DASHBOARD_IMAGE_TAG`, `DOCKER_PROXY_IMAGE_TAG`, `DOCKER_GID`, `DASHBOARD_HOST` (that machine's address), `AGENT_PORT=8890` and `AGENT_TOKEN` (a long random secret).

Then on the main page choose **Edit, Servers** and add `http://<that machine>:8890`. Put the same secret in the main `.env` as `AGENT_TOKEN_<SERVER ID>` (the dialog shows the exact name) and recreate the main container.

## Known limitations

- Any port that answers HTTP or HTTPS is listed as a web UI, even if it only returns JSON or an error. You can hide such entries in edit mode.

## TODO list

We intend to add connections to the systems below. These connections will be through a custom Docker container only, not native. There is no defined timeline.

- OpenMediaVault (OMV)
- Rockstor
- CasaOS
- Cosmos Cloud
- Umbrel
- ZimaOS (free version)

Planned, with no defined timeline: verify that DockAccess can be installed as a custom Docker app through the NAS's own built-in system, without an external service such as Dockge.

## Security notes

- The socket proxy allows only the container list. The dashboard does not mount `docker.sock`.
- Using the socket proxy is strongly recommended. If you mount the socket directly instead, whoever breaks into the container controls Docker and therefore has root access to the server, even with a read-only mount.
- Traffic between the page and agents is plain HTTP, and so are passwords sent to the page. Use a trusted network or your own HTTPS reverse proxy.
- Set an edit password: anyone who can edit can make the main server call any HTTP or HTTPS address.
- The `./data` folder holds your bookmarks and settings. Back it up. It must be writable by root inside the container; letting Docker create it is the easy way.

## Build from source

    docker build -t dockaccess:local .

## Tests

    docker run --rm -e PYTHONDONTWRITEBYTECODE=1 -v "$PWD":/app -w /app python:3.12-slim \
      sh -c "pip install -q aiohttp websockets; python -m unittest discover -s tests"

The code is in `src/`. Docker Hub image: `mikealmogy/dockaccess`.

DockAccess was formerly called "TrueNAS App Dashboard".

## License

MIT, Copyright (c) 2026 Mike Almogy. Free to use, modify and share. If you build on DockAccess, a mention of the original project is appreciated.

## Credits

This document was written by MikeAlmogy and Claude (Anthropic).
