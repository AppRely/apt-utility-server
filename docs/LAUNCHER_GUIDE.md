# APT Utility Launcher

A Bash launcher for running the APT Utility frontend and backend locally
with Docker Compose on Ubuntu/Linux.

Run all commands directly from the `apt-utility-server/` repository root.

## 1. Expected directory structure

```text
APT_Setup/
├── apt-utility-website/          # Next.js frontend
└── apt-utility-server/           # Django backend, PostgreSQL, Redis
    ├── .env
    ├── .env.dist
    ├── db-data/                  # PostgreSQL bind-mounted data (if configured)
    ├── start-apt.sh              # Start backend + frontend directly from backend root
    ├── stop-apt.sh               # Stop launcher Compose stacks safely
    ├── docs/
    │   └── LAUNCHER_GUIDE.md
    └── launcher-logs/            # Runtime logs & markers (gitignored)
        ├── backend.log
        └── frontend.log
```

The `apt-utility-server` and `apt-utility-website` repositories should be
sibling directories (or pass `FRONTEND_DIR=/path/to/apt-utility-website`).
The launcher uses these dedicated Compose project names:
`apt-launcher-backend` and `apt-launcher-frontend`.

## 2. Prerequisites

Required tools: Docker Engine, Docker Compose (`docker compose` or
`docker-compose`), Git, curl, and Bash.

Check installation and Docker access:

```bash
docker --version
docker compose version
docker info
git --version
curl --version
bash --version
```

If Docker is not running on Ubuntu:

```bash
sudo systemctl status docker
sudo systemctl start docker
docker info
```

## 3. Initial setup

```bash
cd ~/Documents/APT_Setup
ls -la
git -C apt-utility-website status
git -C apt-utility-server status
git -C apt-utility-website branch --show-current
git -C apt-utility-server branch --show-current
```

Ensure both scripts are executable and valid directly from `apt-utility-server/`:

```bash
cd ~/Documents/APT_Setup/apt-utility-server
chmod +x start-apt.sh stop-apt.sh
bash -n start-apt.sh
bash -n stop-apt.sh
```

No output from `bash -n` means no syntax error was detected.

### Environment configuration

The startup script copies `apt-utility-server/.env.dist` to `.env` only
when `.env` does not exist, and initializes `apt-utility-website/.env`
from `env_demo` if missing. **Do not overwrite existing `.env` files or
commit secrets to Git.**

## 4. Start the application

```bash
cd ~/Documents/APT_Setup/apt-utility-server
./start-apt.sh
```

`start-apt.sh` executes these 13 steps in order:

1. **Check Docker availability** (`git`, `curl`, `docker`, `docker compose`, daemon check)
2. **Detect frontend and backend paths** (detects backend root + sibling frontend, prepares branch state)
3. **Locate Compose files** (non-prod Compose files + `.env` defaults)
4. **Validate Compose configurations** (`compose config -q` for both repos)
5. **Stop legacy backend project** (stops old manual `apt-utility-server` containers without `-v`, preserving `db-data/`)
6. **Stop legacy frontend project** (stops old manual `apt-utility-website` containers and any legacy `nextjs-app-dev`)
7. **Stop previous launcher projects** (`apt-launcher-backend`, `apt-launcher-frontend`)
8. **Check port availability** (verifies `5432`, `6380`, `8002`, `3000` are free)
9. **Start backend** (`up -d --build`)
10. **Wait for backend and database** (polls `/swagger/` and `/api/v1/videos/project-list/?page=1&page_size=1`)
11. **Start frontend** (`up -d --build`)
12. **Verify frontend** (polls `http://localhost:3000` and refreshes the `.desktop` shortcut)
13. **Open browser** (opens `http://localhost:3000` when a desktop display is active)

Expected URLs:

- Frontend: http://localhost:3000
- Swagger: http://localhost:8002/swagger/

## 5. Pull latest `beta` changes & feature branch testing

Pull and fast-forward both repositories from `origin/beta`, then build and start:

```bash
cd ~/Documents/APT_Setup/apt-utility-server
./start-apt.sh --pull
```

To test currently checked-out feature branches without switching to `beta`:

```bash
cd ~/Documents/APT_Setup/apt-utility-server
./start-apt.sh --current-branch
```

## 6. Stop the application

```bash
cd ~/Documents/APT_Setup/apt-utility-server
./stop-apt.sh
```

`stop-apt.sh` targets only `apt-launcher-backend` and
`apt-launcher-frontend`, preserves `launcher-logs/`, and never passes `-v`
or deletes `db-data/`.

## 7. Check running containers and projects

```bash
docker ps -a
docker compose ls
docker ps --filter "publish=8002"
docker ps --filter "publish=3000"
docker compose -p apt-launcher-backend -f ~/Documents/APT_Setup/apt-utility-server/docker-compose.yml ps
docker compose -p apt-launcher-frontend -f ~/Documents/APT_Setup/apt-utility-website/docker-compose.yml ps
```

## 8. Logs

Launcher log files live under `apt-utility-server/launcher-logs/`:

```bash
tail -n 100 ~/Documents/APT_Setup/apt-utility-server/launcher-logs/backend.log
tail -n 100 ~/Documents/APT_Setup/apt-utility-server/launcher-logs/frontend.log
```

Container logs:

```bash
docker logs --tail 100 apt-launcher-backend-web-1
docker logs --tail 100 apt-launcher-backend-db-1
docker logs --tail 100 apt-launcher-backend-redis-1
docker logs --tail 100 nextjs-app-dev
```

## 9. Verify the application & ports

```bash
curl -I --max-time 10 http://localhost:3000
curl -I --max-time 10 http://localhost:8002/swagger/
curl -i --max-time 10 "http://localhost:8002/api/v1/videos/project-list/?page=1&page_size=10"
sudo ss -ltnp | grep -E ':(3000|8002|5432|6380)\b'
```

## 10. Troubleshooting

- **Port `5432` or `6380` in use on host:** Stop local host PostgreSQL/Redis services (e.g. `sudo systemctl stop postgresql`) or conflicting containers before running `./start-apt.sh`.
- **`git commit` hook warning in backend:** Note that `docker-compose.yml` copies `pre-commit.example` to `.git/hooks/pre-commit`, which expects older Compose v1 container naming (`apt-utility-server_web_1`); use `git commit --no-verify` if blocked by that hook.
- **Migration / DB persistence:** Never run `docker compose down -v` or delete `apt-utility-server/db-data/` during routine troubleshooting.

## 11. Quick command reference

Run directly from `apt-utility-server/`:

```bash
cd ~/Documents/APT_Setup/apt-utility-server

# Start using local beta branch
./start-apt.sh

# Pull latest beta updates and start
./start-apt.sh --pull

# Start using currently checked-out branches (for feature testing)
./start-apt.sh --current-branch

# Stop the launcher projects
./stop-apt.sh

# Validate syntax
bash -n start-apt.sh stop-apt.sh

# Follow launcher logs
tail -f launcher-logs/backend.log
tail -f launcher-logs/frontend.log
```
