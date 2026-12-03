#!/usr/bin/env bash
set -Eeuo pipefail

# ============================================================
# APT Utility Launcher - Start
#
# Starts frontend and backend using dedicated Compose projects.
# Supports initial beta setup, explicit updates with --pull,
# and developer feature-branch testing with --current-branch.
# Preserves logs and existing database data.
# ============================================================

main() {
    local SCRIPT_DIR
    local PARENT_DIR
    local PROJECTS_DIR
    local FRONTEND_DIR
    local BACKEND_DIR
    local NESTED_IN_BACKEND=false

    SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
    PARENT_DIR="$(cd -- "$SCRIPT_DIR/.." && pwd)"

    if [[ -f "$PARENT_DIR/manage.py" && -d "$PARENT_DIR/src" ]]; then
        NESTED_IN_BACKEND=true
        BACKEND_DIR="$PARENT_DIR"
        PROJECTS_DIR="$(cd -- "$BACKEND_DIR/.." && pwd)"
    else
        PROJECTS_DIR="$PARENT_DIR"
        BACKEND_DIR="$PROJECTS_DIR/apt-utility-server"
    fi

    FRONTEND_DIR="${FRONTEND_DIR:-$PROJECTS_DIR/apt-utility-website}"

    local LOG_DIR="$SCRIPT_DIR/logs"
    local FRONTEND_LOG="$LOG_DIR/frontend.log"
    local BACKEND_LOG="$LOG_DIR/backend.log"

    local FRONTEND_MARKER="$LOG_DIR/.frontend-beta-initialized"
    local BACKEND_MARKER="$LOG_DIR/.backend-beta-initialized"

    local FRONTEND_PROJECT="apt-launcher-frontend"
    local BACKEND_PROJECT="apt-launcher-backend"

    local FRONTEND_URL="http://localhost:3000"
    local BACKEND_URL="http://localhost:8002"

    local BRANCH="beta"
    local MAX_ATTEMPTS=90
    local SLEEP_SECONDS=2
    local MAX_LOG_BYTES=$((5 * 1024 * 1024))

    # Override via environment if using forks or mirrors (never embed tokens).
    local FRONTEND_REPO_URL="${FRONTEND_REPO_URL:-https://github.com/AppRely/apt-utility-website.git}"
    local BACKEND_REPO_URL="${BACKEND_REPO_URL:-https://github.com/AppRely/apt-utility-server.git}"

    local PULL_LATEST=false
    local KEEP_CURRENT_BRANCH=false
    local -a COMPOSE=()

    local APPLICATIONS_DIR="${XDG_DATA_HOME:-${HOME:-}/.local/share}/applications"
    local DESKTOP_FILE="$APPLICATIONS_DIR/apt-utility.desktop"

    info()    { printf '\n[INFO] %s\n' "$*"; }
    success() { printf '\n[SUCCESS] %s\n' "$*"; }
    warn()    { printf '\n[WARNING] %s\n' "$*"; }
    error()   { printf '\n[ERROR] %s\n' "$*" >&2; }

    usage() {
        cat <<'EOF'
APT Utility Launcher

Usage:
  ./start-apt.sh                  Start using the beta branch
  ./start-apt.sh --pull           Update both beta branches, then start
  ./start-apt.sh --current-branch Start using whichever branches are currently checked out
  ./start-apt.sh --help           Show this help

Requirements:
  Bash, Git, Docker, Docker Compose, curl

Logs:
  logs/backend.log
  logs/frontend.log
EOF
    }

    fail() {
        error "$*"
        error "Startup did not complete successfully."
        error "Backend log: $BACKEND_LOG"
        error "Frontend log: $FRONTEND_LOG"
        exit 1
    }

    rotate_log_if_large() {
        local logfile="$1"
        local size=0

        if [[ -f "$logfile" ]]; then
            size="$(wc -c < "$logfile" 2>/dev/null || echo 0)"
            size="${size//[[:space:]]/}"
            if [[ "$size" =~ ^[0-9]+$ ]] && (( size > MAX_LOG_BYTES )); then
                mv -f "$logfile" "${logfile}.1"
                : > "$logfile"
            fi
        fi
    }

    install_application() {
        local desktop_dir
        local expected_exec="Exec=/bin/bash \"$SCRIPT_DIR/start-apt.sh\""

        if [[ -z "${HOME:-}" ]]; then
            warn "HOME is not set; cannot create the Ubuntu application."
            return 1
        fi

        if ! mkdir -p "$APPLICATIONS_DIR"; then
            warn "Cannot create application directory: $APPLICATIONS_DIR"
            return 1
        fi

        if ! cat > "$DESKTOP_FILE" <<EOF
[Desktop Entry]
Version=1.0
Type=Application
Name=APT Utility
Comment=Start the APT backend and frontend
$expected_exec
TryExec=/bin/bash
Path=$SCRIPT_DIR
Icon=web-browser
Terminal=false
Categories=Development;Utility;
StartupNotify=true
EOF
        then
            warn "Could not create the Ubuntu application: $DESKTOP_FILE"
            return 1
        fi

        chmod 0644 "$DESKTOP_FILE"
        success "Ubuntu application created: $DESKTOP_FILE"

        desktop_dir="${XDG_DESKTOP_DIR:-$HOME/Desktop}"
        if [[ -d "$desktop_dir" ]] && cp "$DESKTOP_FILE" "$desktop_dir/apt-utility.desktop"; then
            chmod +x "$desktop_dir/apt-utility.desktop"
            success "Desktop icon created: $desktop_dir/apt-utility.desktop"
        fi
    }

    clone_if_missing() {
        local directory="$1"
        local repo_url="$2"
        local name="$3"
        local logfile="$4"

        if [[ -d "$directory/.git" ]]; then
            info "$name repository exists."
            return 0
        fi

        if [[ -e "$directory" ]]; then
            error "$directory exists but is not a Git repository."
            error "Inspect it before continuing."
            return 1
        fi

        if [[ -z "$repo_url" || "$repo_url" == REPLACE_WITH_* ]]; then
            error "Configure the Git URL for $name in start-apt.sh."
            return 1
        fi

        info "Cloning $name repository..."

        if ! git clone "$repo_url" "$directory" >> "$logfile" 2>&1; then
            error "Clone failed for $name. See $logfile."
            return 1
        fi

        success "$name repository cloned."
    }

    prepare_beta_repository() {
        local directory="$1"
        local name="$2"
        local logfile="$3"
        local marker="$4"

        local initial_setup=false
        local current_branch
        local dirty_status

        if [[ ! -d "$directory/.git" ]]; then
            error "$name is not a valid Git repository."
            return 1
        fi

        [[ -f "$marker" ]] || initial_setup=true

        current_branch="$(git -C "$directory" branch --show-current)" || {
            error "Could not determine the branch for $name."
            return 1
        }

        # Never switch branches or pull over uncommitted changes.
        if [[ "$current_branch" != "$BRANCH" ||
              "$initial_setup" == true ||
              "$PULL_LATEST" == true ]]; then

            dirty_status="$(git -C "$directory" status --porcelain)" || {
                error "Could not inspect Git status for $name."
                return 1
            }

            if [[ -n "$dirty_status" ]]; then
                error "$name has uncommitted changes."
                error "Commit or safely back up those changes before updating."
                return 1
            fi
        fi

        info "Checking $name branch..."

        if ! git -C "$directory" fetch origin "$BRANCH" \
            >> "$logfile" 2>&1; then
            error "Could not fetch origin/$BRANCH for $name."
            error "Check network access, GitHub access and $logfile."
            return 1
        fi

        if ! git -C "$directory" show-ref --verify --quiet \
            "refs/heads/$BRANCH"; then

            if ! git -C "$directory" checkout -b "$BRANCH" \
                --track "origin/$BRANCH" >> "$logfile" 2>&1; then
                error "Could not create local $BRANCH branch for $name."
                return 1
            fi

        elif [[ "$current_branch" != "$BRANCH" ]]; then
            if ! git -C "$directory" checkout "$BRANCH" \
                >> "$logfile" 2>&1; then
                error "Could not switch $name to $BRANCH."
                return 1
            fi
        fi

        # Initial setup and explicit --pull both update the branch.
        if [[ "$initial_setup" == true || "$PULL_LATEST" == true ]]; then
            info "Updating $name from origin/$BRANCH..."

            if ! git -C "$directory" pull --ff-only origin "$BRANCH" \
                >> "$logfile" 2>&1; then
                error "Fast-forward pull failed for $name."
                error "Inspect $logfile; resolve repository issues manually."
                return 1
            fi

            success "$name updated from origin/$BRANCH."
        else
            info "$name is on $BRANCH. Automatic pull skipped."
        fi

        if [[ "$initial_setup" == true ]]; then
            touch "$marker"
        fi

        success "$name branch setup completed."
    }

    find_compose_file() {
        local directory="$1"
        local name
        local found

        for name in \
            compose.yaml compose.yml \
            docker-compose.yaml docker-compose.yml
        do
            if [[ -f "$directory/$name" ]]; then
                printf '%s\n' "$directory/$name"
                return 0
            fi
        done

        for name in \
            "$directory"/compose.*.yaml \
            "$directory"/compose.*.yml \
            "$directory"/docker-compose.*.yaml \
            "$directory"/docker-compose.*.yml
        do
            if [[ -f "$name" && "$name" != *.prod.yml && "$name" != *.prod.yaml ]]; then
                printf '%s\n' "$name"
                return 0
            fi
        done

        found="$(find "$directory" -maxdepth 3 -type f \
            \( -name compose.yaml -o -name compose.yml \
            -o -name docker-compose.yaml -o -name docker-compose.yml \) \
            -print -quit)"

        if [[ -n "$found" ]]; then
            printf '%s\n' "$found"
            return 0
        fi

        return 1
    }

    check_port_conflicts() {
        local port
        local conflict=0
        local running_container=""
        local docker_holder=""

        if running_container="$(docker ps --filter "name=^/nextjs-app-dev$" --format '{{.Names}}' 2>/dev/null)" \
            && [[ -n "$running_container" ]]; then
            error "Container 'nextjs-app-dev' is already running outside the launcher."
            conflict=1
        fi

        for port in 5432 6380 8002 3000; do
            docker_holder="$(docker ps --filter "publish=$port" --format '{{.Names}}' 2>/dev/null || true)"
            if [[ -n "$docker_holder" ]]; then
                error "Port $port is already in use by container(s): $docker_holder"
                conflict=1
                continue
            fi

            if command -v ss >/dev/null 2>&1; then
                if ss -ltnH 2>/dev/null | awk '{print $4}' | grep -Eq "[:.]$port$"; then
                    if [[ "$port" == "8002" || "$port" == "3000" ]]; then
                        error "Port $port is already in use by a local process on the host."
                        conflict=1
                    else
                        warn "Port $port is already listening on the host; Docker containers use internal Compose networking, though localhost:$port may route to the host service."
                    fi
                fi
            fi
        done

        if [[ "$conflict" -ne 0 ]]; then
            error "Stop conflicting containers or processes first (e.g., 'cd $BACKEND_DIR && docker compose down' or stop 'pnpm dev')."
            return 1
        fi

        return 0
    }

    wait_for_url() {
        local url="$1"
        local name="$2"
        local logfile="$3"
        local compose_file="$4"
        local project="$5"
        local attempt

        info "Waiting for $name at $url..."

        for ((attempt = 1; attempt <= MAX_ATTEMPTS; attempt++)); do
            # --fail makes HTTP 4xx/5xx responses fail the readiness check.
            if curl --fail --silent --show-error \
                --output /dev/null --max-time 5 "$url" 2>/dev/null; then
                success "$name is responding."
                return 0
            fi

            sleep "$SLEEP_SECONDS"
        done

        error "$name did not become ready within $((MAX_ATTEMPTS * SLEEP_SECONDS)) seconds."

        {
            printf '\n--- Recent %s logs ---\n' "$name"
            "${COMPOSE[@]}" -p "$project" \
                -f "$compose_file" logs --tail=200 || true

            printf '\n--- %s container status ---\n' "$name"
            "${COMPOSE[@]}" -p "$project" \
                -f "$compose_file" ps || true
        } >> "$logfile" 2>&1

        error "Diagnostics saved to $logfile."
        return 1
    }

    # ------------------------------------------------------------
    # Arguments
    # ------------------------------------------------------------

    local arg
    for arg in "$@"; do
        case "$arg" in
            --pull)
                PULL_LATEST=true
                ;;
            --current-branch)
                KEEP_CURRENT_BRANCH=true
                ;;
            --help|-h)
                usage
                exit 0
                ;;
            *)
                error "Unknown argument: $arg"
                usage
                exit 2
                ;;
        esac
    done

    if [[ "$PULL_LATEST" == true && "$KEEP_CURRENT_BRANCH" == true ]]; then
        error "--pull and --current-branch cannot be used together."
        usage
        exit 2
    fi

    # ------------------------------------------------------------
    # Setup logs and check prerequisites
    # ------------------------------------------------------------

    mkdir -p "$LOG_DIR"
    rotate_log_if_large "$BACKEND_LOG"
    rotate_log_if_large "$FRONTEND_LOG"
    touch "$FRONTEND_LOG" "$BACKEND_LOG"

    info "Checking required commands..."

    local cmd
    for cmd in git curl; do
        command -v "$cmd" >/dev/null 2>&1 ||
            fail "Required command not found: $cmd"
    done

    command -v docker >/dev/null 2>&1 ||
        fail "Docker is not installed or is not in PATH."

    if docker compose version >/dev/null 2>&1; then
        COMPOSE=(docker compose)
    elif command -v docker-compose >/dev/null 2>&1; then
        COMPOSE=(docker-compose)
    else
        fail "Docker Compose is not available."
    fi

    if ! docker info >/dev/null 2>&1; then
        fail "Docker engine is not running or is inaccessible. Start Docker and retry."
    fi

    success "Docker and Compose are available."

    {
        printf '\n\n========== START %s ==========\n' "$(date '+%F %T')"
        if [[ "$KEEP_CURRENT_BRANCH" == true ]]; then
            printf 'Mode: current branch\n'
        elif [[ "$PULL_LATEST" == true ]]; then
            printf 'Mode: pull beta\n'
        else
            printf 'Mode: local beta\n'
        fi
    } >> "$BACKEND_LOG"

    {
        printf '\n\n========== START %s ==========\n' "$(date '+%F %T')"
    } >> "$FRONTEND_LOG"

    info "Launcher directory: $SCRIPT_DIR"
    info "Backend directory:  $BACKEND_DIR"
    info "Frontend directory: $FRONTEND_DIR"

    # ------------------------------------------------------------
    # Repository setup
    # ------------------------------------------------------------

    if [[ "$NESTED_IN_BACKEND" == false ]]; then
        clone_if_missing "$BACKEND_DIR" "$BACKEND_REPO_URL" \
            "Backend" "$BACKEND_LOG" ||
            fail "Backend repository setup failed."
    fi

    clone_if_missing "$FRONTEND_DIR" "$FRONTEND_REPO_URL" \
        "Frontend" "$FRONTEND_LOG" ||
        fail "Frontend repository setup failed."

    if [[ "$KEEP_CURRENT_BRANCH" == true ]]; then
        [[ -d "$BACKEND_DIR/.git" ]] || fail "Backend is not a valid Git repository: $BACKEND_DIR"
        [[ -d "$FRONTEND_DIR/.git" ]] || fail "Frontend is not a valid Git repository: $FRONTEND_DIR"
        info "Keeping current branches: Backend=$(git -C "$BACKEND_DIR" branch --show-current), Frontend=$(git -C "$FRONTEND_DIR" branch --show-current)"
    else
        prepare_beta_repository "$BACKEND_DIR" "Backend" \
            "$BACKEND_LOG" "$BACKEND_MARKER" ||
            fail "Backend beta branch setup failed."

        prepare_beta_repository "$FRONTEND_DIR" "Frontend" \
            "$FRONTEND_LOG" "$FRONTEND_MARKER" ||
            fail "Frontend beta branch setup failed."
    fi

    # ------------------------------------------------------------
    # Locate and validate Compose & environment files
    # ------------------------------------------------------------

    local BACKEND_COMPOSE
    local FRONTEND_COMPOSE

    BACKEND_COMPOSE="$(find_compose_file "$BACKEND_DIR")" ||
        fail "Backend Compose file was not found."

    FRONTEND_COMPOSE="$(find_compose_file "$FRONTEND_DIR")" ||
        fail "Frontend Compose file was not found."

    info "Backend Compose: $BACKEND_COMPOSE"
    info "Frontend Compose: $FRONTEND_COMPOSE"

    if [[ ! -f "$BACKEND_DIR/.env" ]]; then
        if [[ -f "$BACKEND_DIR/.env.dist" ]]; then
            cp "$BACKEND_DIR/.env.dist" "$BACKEND_DIR/.env"
            warn "Created backend .env from .env.dist."
            warn "Security notice: replace default DJANGO_SECRET_KEY and DB_PASSWORD in $BACKEND_DIR/.env before non-local use."
        else
            fail "Backend .env and .env.dist are both missing."
        fi
    else
        info "Existing backend .env preserved."
    fi

    if [[ ! -f "$FRONTEND_DIR/.env" ]]; then
        if [[ -f "$FRONTEND_DIR/env_demo" ]]; then
            cp "$FRONTEND_DIR/env_demo" "$FRONTEND_DIR/.env"
            warn "Created frontend .env from env_demo."
        else
            warn "Frontend .env not found; continuing with Compose environment settings."
        fi
    else
        info "Existing frontend .env preserved."
    fi

    info "Validating backend Compose configuration..."

    if ! "${COMPOSE[@]}" -p "$BACKEND_PROJECT" \
        -f "$BACKEND_COMPOSE" config -q >> "$BACKEND_LOG" 2>&1; then
        fail "Backend Compose configuration is invalid. See backend.log."
    fi

    info "Validating frontend Compose configuration..."

    if ! "${COMPOSE[@]}" -p "$FRONTEND_PROJECT" \
        -f "$FRONTEND_COMPOSE" config -q >> "$FRONTEND_LOG" 2>&1; then
        fail "Frontend Compose configuration is invalid. See frontend.log."
    fi

    if grep -Eq '^[[:space:]]*container_name:[[:space:]]*nextjs-app-dev([[:space:]]|$)' \
        "$FRONTEND_COMPOSE"; then
        warn "Frontend Compose uses container_name: nextjs-app-dev."
        warn "For safer project isolation, remove that line and let Compose name the container."
    fi

    # ------------------------------------------------------------
    # Stop previous APT Compose projects & verify ports are free
    # ------------------------------------------------------------

    info "Stopping existing APT backend containers..."

    if ! "${COMPOSE[@]}" -p "$BACKEND_PROJECT" \
        -f "$BACKEND_COMPOSE" down --remove-orphans >> "$BACKEND_LOG" 2>&1; then
        fail "Could not stop the existing backend containers. See backend.log."
    fi

    info "Stopping existing APT frontend containers..."

    if ! "${COMPOSE[@]}" -p "$FRONTEND_PROJECT" \
        -f "$FRONTEND_COMPOSE" down --remove-orphans >> "$FRONTEND_LOG" 2>&1; then
        fail "Could not stop the existing frontend containers. See frontend.log."
    fi

    info "Checking for port or container conflicts..."
    check_port_conflicts || fail "Port or container conflict detected."

    # ------------------------------------------------------------
    # Start backend
    # ------------------------------------------------------------

    info "Building and starting backend (first run may take a few minutes; check logs/backend.log)..."

    if ! "${COMPOSE[@]}" -p "$BACKEND_PROJECT" \
        -f "$BACKEND_COMPOSE" up -d --build >> "$BACKEND_LOG" 2>&1; then

        "${COMPOSE[@]}" -p "$BACKEND_PROJECT" \
            -f "$BACKEND_COMPOSE" logs --tail=150 \
            >> "$BACKEND_LOG" 2>&1 || true

        fail "Backend build/start failed. Inspect backend.log."
    fi

    wait_for_url "$BACKEND_URL/swagger/" "Backend Swagger" \
        "$BACKEND_LOG" "$BACKEND_COMPOSE" "$BACKEND_PROJECT" ||
        fail "Backend Swagger readiness check failed. Review backend.log."

    wait_for_url "$BACKEND_URL/api/v1/videos/project-list/?page=1&page_size=1" "Backend API & DB" \
        "$BACKEND_LOG" "$BACKEND_COMPOSE" "$BACKEND_PROJECT" ||
        fail "Backend API/DB readiness check failed. Review backend.log."

    # ------------------------------------------------------------
    # Start frontend
    # ------------------------------------------------------------

    info "Building and starting frontend (first run may take a few minutes; check logs/frontend.log)..."

    if ! "${COMPOSE[@]}" -p "$FRONTEND_PROJECT" \
        -f "$FRONTEND_COMPOSE" up -d --build >> "$FRONTEND_LOG" 2>&1; then

        "${COMPOSE[@]}" -p "$FRONTEND_PROJECT" \
            -f "$FRONTEND_COMPOSE" logs --tail=150 \
            >> "$FRONTEND_LOG" 2>&1 || true

        fail "Frontend build/start failed. Inspect frontend.log."
    fi

    wait_for_url "$FRONTEND_URL" "Frontend" \
        "$FRONTEND_LOG" "$FRONTEND_COMPOSE" "$FRONTEND_PROJECT" ||
        fail "Frontend readiness check failed. Review frontend.log."

    local expected_exec_line="Exec=/bin/bash \"$SCRIPT_DIR/start-apt.sh\""
    if [[ ! -f "$DESKTOP_FILE" ]] || ! grep -Fqx "$expected_exec_line" "$DESKTOP_FILE"; then
        install_application || true
    else
        info "One-click application already exists: $DESKTOP_FILE"
    fi

    # ------------------------------------------------------------
    # Open browser
    # ------------------------------------------------------------

    info "Opening APT Utility..."

    if command -v xdg-open >/dev/null 2>&1; then
        nohup xdg-open "$FRONTEND_URL" \
            >> "$FRONTEND_LOG" 2>&1 < /dev/null &
    elif command -v gio >/dev/null 2>&1; then
        nohup gio open "$FRONTEND_URL" \
            >> "$FRONTEND_LOG" 2>&1 < /dev/null &
    elif command -v open >/dev/null 2>&1; then
        nohup open "$FRONTEND_URL" \
            >> "$FRONTEND_LOG" 2>&1 < /dev/null &
    else
        warn "Could not open a browser automatically."
        info "Open manually: $FRONTEND_URL"
    fi

    # ------------------------------------------------------------
    # Success
    # ------------------------------------------------------------

    success "APT Utility started successfully."

    printf '\nApplication: %s\n' "$FRONTEND_URL"
    printf 'Swagger: %s\n' "$BACKEND_URL/swagger/"
    printf 'Backend log: %s\n' "$BACKEND_LOG"
    printf 'Frontend log: %s\n' "$FRONTEND_LOG"
    printf 'Stop command: ./stop-apt.sh\n\n'
}

main "$@"
