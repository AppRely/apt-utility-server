# APT Utility Launcher

A Bash launcher for running the APT Utility frontend and backend locally
with Docker Compose on Ubuntu/Linux.

## 1. Expected directory structure

``` text
APT_Setup/
├── apt-utility-website/               # Next.js frontend
└── apt-utility-server/                # Django backend, PostgreSQL, Redis
    ├── .env
    ├── .env.dist
    ├── db-data/                       # PostgreSQL bind-mounted data, if configured
    └── apt-utility-launcher/
        ├── start-apt.sh
        ├── stop-apt.sh
        └── logs/                      # Runtime logs (gitignored)
            ├── backend.log
            └── frontend.log
```

The `apt-utility-server` and `apt-utility-website` repositories should be
sibling directories (or pass `FRONTEND_DIR=/path/to/apt-utility-website`). The
scripts automatically detect whether `apt-utility-launcher/` is nested inside
`apt-utility-server/` or placed as a sibling directory, and use these Compose
project names: `apt-launcher-backend` and `apt-launcher-frontend`.

## 2. Prerequisites

Required tools: Docker Engine, Docker Compose (`docker compose` or
`docker-compose`), Git, curl, and Bash.

Check installation and Docker access:

``` bash
docker --version
docker compose version
docker info
git --version
curl --version
bash --version
```

If Docker is not running on Ubuntu:

``` bash
sudo systemctl status docker
sudo systemctl start docker
docker info
```

If `docker info` reports a permission error, resolve Docker access for
your account according to your machine's security policy. Membership in
the `docker` group grants root-equivalent privileges.

## 3. Initial setup

``` bash
cd ~/Documents/APT_Setup
ls -la
git -C apt-utility-website status
git -C apt-utility-server status
git -C apt-utility-website branch --show-current
git -C apt-utility-server branch --show-current
```

Move to the launcher directory, set executable permissions, and validate
shell syntax:

``` bash
cd ~/Documents/APT_Setup/apt-utility-server/apt-utility-launcher
chmod +x start-apt.sh stop-apt.sh
bash -n start-apt.sh
bash -n stop-apt.sh
```

No output from `bash -n` means no syntax error was detected.

### Environment configuration

The startup script copies `apt-utility-server/.env.dist` to `.env` only
when `.env` is missing. Inspect the file and configure the required
values:

``` bash
cd ~/Documents/APT_Setup/apt-utility-server
ls -la
cp .env.dist .env
nano .env
```

**Only run `cp .env.dist .env` if `.env` does not already exist.** Do
not overwrite an existing environment file or commit secrets to Git.

Inspect frontend environment configuration in its repository:

``` bash
cd ~/Documents/APT_Setup/apt-utility-website
ls -la
grep -nE 'env_file|environment|NEXT_PUBLIC_API_URL' docker-compose.yml
```

The exact environment requirements depend on the current Compose files
and application code. Verify API URLs in the browser's Network tab.

## 4. Start the application

``` bash
cd ~/Documents/APT_Setup/apt-utility-server/apt-utility-launcher
./start-apt.sh
```

The launcher checks prerequisites, prepares the repositories on `beta` (unless
`--current-branch` is passed), validates Compose configuration, checks for port
conflicts (`3000`, `8002`, `5432`, `6380`), builds/starts the backend, waits for
Swagger and the project-list API, builds/starts the frontend, and waits for the
frontend endpoint.

Expected URLs:

-   Frontend: http://localhost:3000
-   Swagger: http://localhost:8002/swagger/

A successful HTTP response confirms the endpoint responds, not that
every feature or API request is working.

## 5. Pull latest `beta` changes

To fetch and fast-forward both repositories from `origin/beta`, then
build and start:

``` bash
cd ~/Documents/APT_Setup/apt-utility-server/apt-utility-launcher
./start-apt.sh --pull
```

Normal `./start-apt.sh` does not pull updates after initial setup. Use
`--pull` when you intentionally want the latest beta code.

The script should refuse to update repositories with uncommitted
changes. `git pull --ff-only` fails if branches have diverged rather
than creating a merge commit. If the update fails, inspect Git status
and logs before retrying. Updating the two repositories is not atomic:
one repository may update while the other fails.

Check repository state:

``` bash
git -C ~/Documents/APT_Setup/apt-utility-website status
git -C ~/Documents/APT_Setup/apt-utility-website branch --show-current
git -C ~/Documents/APT_Setup/apt-utility-website log -5 --oneline

git -C ~/Documents/APT_Setup/apt-utility-server status
git -C ~/Documents/APT_Setup/apt-utility-server branch --show-current
git -C ~/Documents/APT_Setup/apt-utility-server log -5 --oneline
```

## 6. Stop the application

``` bash
cd ~/Documents/APT_Setup/apt-utility-server/apt-utility-launcher
./stop-apt.sh
```

The stop script targets the launcher Compose projects only. It should
not use `-v` or delete database files. It preserves logs for
troubleshooting.

**Do not run `docker compose down -v` or delete
`apt-utility-server/db-data` as routine troubleshooting.** Those actions
may delete persistent database data.

## 7. Check running containers and projects

``` bash
docker ps
docker ps -a
docker compose ls
docker ps --filter "publish=8002"
docker ps --filter "publish=3000"
docker ps --filter "name=apt-launcher-backend-web-1"
docker ps --filter "name=nextjs-app-dev"
```

The frontend Compose file has used the fixed container name
`nextjs-app-dev`; if it changes, use the actual name from
`docker ps -a`.

Check backend project status:

``` bash
docker compose -p apt-launcher-backend \
  -f ~/Documents/APT_Setup/apt-utility-server/docker-compose.yml ps
```

Check frontend project status:

``` bash
docker compose -p apt-launcher-frontend \
  -f ~/Documents/APT_Setup/apt-utility-website/docker-compose.yml ps
```

If your Compose filenames differ, find them:

``` bash
find ~/Documents/APT_Setup/apt-utility-server -maxdepth 3 -type f \
  \( -name compose.yaml -o -name compose.yml -o -name docker-compose.yaml -o -name docker-compose.yml \)

find ~/Documents/APT_Setup/apt-utility-website -maxdepth 3 -type f \
  \( -name compose.yaml -o -name compose.yml -o -name docker-compose.yaml -o -name docker-compose.yml \)
```

## 8. Logs

### Launcher log files

``` bash
tail -n 100 ~/Documents/APT_Setup/apt-utility-server/apt-utility-launcher/logs/backend.log
tail -n 100 ~/Documents/APT_Setup/apt-utility-server/apt-utility-launcher/logs/frontend.log
```

Follow launcher logs live in separate terminals:

``` bash
tail -f ~/Documents/APT_Setup/apt-utility-server/apt-utility-launcher/logs/backend.log
```

``` bash
tail -f ~/Documents/APT_Setup/apt-utility-server/apt-utility-launcher/logs/frontend.log
```

### Container logs

Backend:

``` bash
docker logs --tail 100 apt-launcher-backend-web-1
docker logs -f --tail 100 apt-launcher-backend-web-1
```

Frontend:

``` bash
docker logs --tail 100 nextjs-app-dev
docker logs -f --tail 100 nextjs-app-dev
```

Database and Redis:

``` bash
docker logs --tail 100 apt-launcher-backend-db-1
docker logs --tail 100 apt-launcher-backend-redis-1
```

Press `Ctrl+C` to stop following logs; this does not stop the container.
Container names can vary, so use `docker ps -a` to find the actual name.

### Compose logs

Backend:

``` bash
docker compose -p apt-launcher-backend \
  -f ~/Documents/APT_Setup/apt-utility-server/docker-compose.yml logs --tail 100
```

Follow backend services:

``` bash
docker compose -p apt-launcher-backend \
  -f ~/Documents/APT_Setup/apt-utility-server/docker-compose.yml logs -f --tail 100
```

Frontend:

``` bash
docker compose -p apt-launcher-frontend \
  -f ~/Documents/APT_Setup/apt-utility-website/docker-compose.yml logs --tail 100
```

Follow frontend services:

``` bash
docker compose -p apt-launcher-frontend \
  -f ~/Documents/APT_Setup/apt-utility-website/docker-compose.yml logs -f --tail 100
```

## 9. Verify the application

``` bash
curl -I --max-time 5 http://localhost:3000
curl -I --max-time 5 http://localhost:8002/swagger/
```

Check the project-list API:

``` bash
curl -i --max-time 10 \
  "http://localhost:8002/api/v1/videos/project-list/?page=1&page_size=10"
```

That API may require authentication or headers depending on the current
configuration.

Check ports and their owning processes:

``` bash
sudo ss -ltnp | grep -E ':(3000|8002|5432|6380)\b'
sudo lsof -i :3000
sudo lsof -i :8002
```

If a port is occupied, identify the process/container before stopping
it. Do not kill unrelated services blindly. If `curl` says
`Connection refused` and no process is listening, the service is not
accepting connections on that port. A browser may still display a
previously loaded page after the server stops.

## 10. Django migrations

The current backend startup command is configured to run
`python manage.py migrate` before starting Django. Confirm that this
command remains in the backend Compose configuration and inspect logs
after startup:

``` bash
docker logs --tail 150 apt-launcher-backend-web-1
```

Check all migrations:

``` bash
docker exec -it apt-launcher-backend-web-1 \
  python manage.py showmigrations
```

Check video migrations:

``` bash
docker exec -it apt-launcher-backend-web-1 \
  python manage.py showmigrations video
```

Check whether model changes need migration files:

``` bash
docker exec -it apt-launcher-backend-web-1 \
  python manage.py makemigrations --check --dry-run
```

`[X]` means Django records a migration as applied.
`No migrations to apply` is normal when the database is up to date.

When models change, developers should create and commit migration files.
On startup, Django applies unapplied migrations if the configured
startup command runs successfully. `showmigrations` only reports status;
it does not apply migrations.

Before significant schema changes, back up the database and review
migrations that rename/drop columns or transform data. Do not use
`migrate --fake` as a generic recovery method or delete the database
directory to fix migration failures.

## 11. Database persistence and backup

The backend previously used a bind mount similar to:

``` yaml
./db-data:/var/lib/postgresql/data
```

Verify that the current Compose file still uses the intended mount and
path. Check the directory size:

``` bash
du -sh ~/Documents/APT_Setup/apt-utility-server/db-data
```

Inspect the resolved Compose configuration:

``` bash
docker compose -p apt-launcher-backend \
  -f ~/Documents/APT_Setup/apt-utility-server/docker-compose.yml config
```

Use a PostgreSQL-aware backup and restore procedure for the actual
database and credentials. Copying a live PostgreSQL data directory is
not generally a reliable backup method unless performed using a
supported procedure.

Never delete `db-data` or use `down -v` during normal operation.

## 12. Troubleshooting

### Docker not running

``` bash
sudo systemctl status docker
sudo systemctl start docker
docker info
```

### Backend startup or migration failure

``` bash
docker ps -a
docker logs --tail 200 apt-launcher-backend-web-1
tail -n 200 ~/Documents/APT_Setup/apt-utility-server/apt-utility-launcher/logs/backend.log
docker logs --tail 100 apt-launcher-backend-db-1
docker logs --tail 100 apt-launcher-backend-redis-1
```

### Frontend startup failure

``` bash
docker ps -a
docker logs --tail 200 nextjs-app-dev
tail -n 200 ~/Documents/APT_Setup/apt-utility-server/apt-utility-launcher/logs/frontend.log
```

### Git update failure

``` bash
git -C ~/Documents/APT_Setup/apt-utility-server status
git -C ~/Documents/APT_Setup/apt-utility-server branch --show-current
git -C ~/Documents/APT_Setup/apt-utility-server log -5 --oneline

git -C ~/Documents/APT_Setup/apt-utility-website status
git -C ~/Documents/APT_Setup/apt-utility-website branch --show-current
git -C ~/Documents/APT_Setup/apt-utility-website log -5 --oneline
```

Do not discard local changes without reviewing them. If `--pull` fails
due to branch divergence, resolve Git history deliberately before
retrying.

### Validate scripts

``` bash
bash -n ~/Documents/APT_Setup/apt-utility-server/apt-utility-launcher/start-apt.sh
bash -n ~/Documents/APT_Setup/apt-utility-server/apt-utility-launcher/stop-apt.sh
```

## 13. Quick command reference

Run these from the launcher directory:

``` bash
cd ~/Documents/APT_Setup/apt-utility-server/apt-utility-launcher

# Start using current local beta code
./start-apt.sh

# Pull beta updates and start
./start-apt.sh --pull

# Start using whichever branches are currently checked out (for feature testing)
./start-apt.sh --current-branch

# Stop the launcher projects
./stop-apt.sh

# Check syntax
bash -n start-apt.sh
bash -n stop-apt.sh

# Containers and projects
docker ps
docker ps -a
docker compose ls

# HTTP checks
curl -I --max-time 5 http://localhost:8002/swagger/
curl -I --max-time 5 http://localhost:3000

# Follow logs
tail -f logs/backend.log
tail -f logs/frontend.log
```

## 14. Client handover checklist

-   [ ] Test installation on a clean Ubuntu machine.
-   [ ] Document and securely configure required `.env` values.
-   [ ] Confirm both repositories use the intended remote and `beta`
    branch.
-   [ ] Confirm `./start-apt.sh` starts both services.
-   [ ] Confirm `./start-apt.sh --pull` updates both repositories
    safely.
-   [ ] Confirm migrations complete and the application uses the
    intended database.
-   [ ] Confirm database data survives stop/start and container
    recreation.
-   [ ] Confirm `./stop-apt.sh` stops only the launcher projects.
-   [ ] Confirm logs remain available when startup/shutdown fails.
-   [ ] Test port conflict handling.
-   [ ] Test a database backup and restore.
-   [ ] Test frontend-to-backend API requests, not only the home page.
-   [ ] Do not expose Django's development server as a production
    deployment.

## Notes

-   This setup is intended for local development unless Docker and
    server configuration are hardened for production.
-   The backend logs previously showed Django's development server. Use
    an appropriate production server for production.
-   Keep project names in the start and stop scripts identical.
-   The frontend Compose file has previously used
    `container_name: nextjs-app-dev`. Fixed container names can conflict
    with other deployments; consider removing that setting and letting
    Compose generate names.
-   Verify paths, Compose filenames, environment variables, and
    container names against the actual repositories before sharing this
    README with a client.
