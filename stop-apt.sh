#!/usr/bin/env bash
set -Eeuo pipefail

# ============================================================
# APT Utility Launcher - Stop
# Run directly from apt-utility-server/:
#   ./stop-apt.sh
#
# Stops only launcher-specific Docker Compose projects.
# Preserves logs, database volumes, and database data.
# ============================================================

resolve_script_dir() {
    local source="${BASH_SOURCE[0]}"
    local dir=""
    while [[ -L "$source" ]]; do
        dir="$(cd -- "$(dirname -- "$source")" && pwd)"
        source="$(readlink "$source")"
        [[ "$source" != /* ]] && source="$dir/$source"
    done
    cd -- "$(dirname -- "$source")" && pwd
}

SCRIPT_DIR="$(resolve_script_dir)"

if [[ -f "$SCRIPT_DIR/manage.py" && -d "$SCRIPT_DIR/src" ]]; then
    BACKEND_DIR="$SCRIPT_DIR"
    PROJECTS_DIR="$(cd -- "$BACKEND_DIR/.." && pwd)"
    LOG_DIR="$BACKEND_DIR/launcher-logs"
elif [[ -f "$SCRIPT_DIR/../manage.py" && -d "$SCRIPT_DIR/../src" ]]; then
    BACKEND_DIR="$(cd -- "$SCRIPT_DIR/.." && pwd)"
    PROJECTS_DIR="$(cd -- "$BACKEND_DIR/.." && pwd)"
    LOG_DIR="$BACKEND_DIR/launcher-logs"
else
    PROJECTS_DIR="$SCRIPT_DIR"
    BACKEND_DIR="$PROJECTS_DIR/apt-utility-server"
    LOG_DIR="$SCRIPT_DIR/launcher-logs"
fi

FRONTEND_DIR="${FRONTEND_DIR:-$PROJECTS_DIR/apt-utility-website}"

FRONTEND_LOG="$LOG_DIR/frontend.log"
BACKEND_LOG="$LOG_DIR/backend.log"

FRONTEND_PROJECT="apt-launcher-frontend"
BACKEND_PROJECT="apt-launcher-backend"

MAX_LOG_BYTES=$((5 * 1024 * 1024))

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

mkdir -p "$LOG_DIR"
rotate_log_if_large "$FRONTEND_LOG"
rotate_log_if_large "$BACKEND_LOG"
touch "$FRONTEND_LOG" "$BACKEND_LOG"

info()    { printf '\n[INFO] %s\n' "$*"; }
success() { printf '\n[SUCCESS] %s\n' "$*"; }
warn()    { printf '\n[WARNING] %s\n' "$*"; }
error()   { printf '\n[ERROR] %s\n' "$*" >&2; }

# ------------------------------------------------------------
# Check prerequisites
# ------------------------------------------------------------

if ! command -v docker >/dev/null 2>&1; then
    error "Docker is not installed or is not in PATH."
    error "No containers were stopped. Logs have been preserved."
    exit 1
fi

if docker compose version >/dev/null 2>&1; then
    COMPOSE=(docker compose)
elif command -v docker-compose >/dev/null 2>&1; then
    COMPOSE=(docker-compose)
else
    error "Docker Compose is not available."
    error "Install Docker Compose and retry."
    exit 1
fi

if ! docker info >/dev/null 2>&1; then
    error "Docker engine is not running or is inaccessible."
    error "Start Docker and retry."
    exit 1
fi

# ------------------------------------------------------------
# Locate Compose files (never select *.prod.* variants)
# ------------------------------------------------------------

find_compose_file() {
    local directory="$1"
    local name
    local found

    [[ -d "$directory" ]] || return 1

    for name in \
        compose.yaml \
        compose.yml \
        docker-compose.yaml \
        docker-compose.yml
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

    found="$(
        find "$directory" -maxdepth 3 -type f \
            \( -name compose.yaml \
            -o -name compose.yml \
            -o -name docker-compose.yaml \
            -o -name docker-compose.yml \) \
            -print -quit
    )"

    if [[ -n "$found" ]]; then
        printf '%s\n' "$found"
        return 0
    fi

    return 1
}

# ------------------------------------------------------------
# Stop one Compose project safely (works with or without -f)
# ------------------------------------------------------------

stop_project() {
    local name="$1"
    local project="$2"
    local directory="$3"
    local logfile="$4"
    local compose_file=""
    local running_ids=""
    local existing_ids=""

    info "Stopping $name (project: $project)..."

    compose_file="$(find_compose_file "$directory" 2>/dev/null || true)"

    if [[ -n "$compose_file" ]]; then
        info "$name Compose file: $compose_file"
    else
        existing_ids="$(
            docker ps -aq \
                --filter "label=com.docker.compose.project=$project" \
                2>/dev/null || true
        )"
        if [[ -z "$existing_ids" ]]; then
            info "No containers found for $name ($project)."
            return 0
        fi
        warn "$name Compose file was not found under $directory; stopping project containers directly by project name ($project)."
    fi

    {
        printf '\n[%s] Stopping %s\n' "$(date '+%F %T')" "$name"
        printf 'Project: %s\nCompose file: %s\n' \
            "$project" "${compose_file:-none (project-only)}"
    } >> "$logfile"

    # Never pass -v: preserve Compose-managed volumes and ./db-data.
    if [[ -n "$compose_file" ]]; then
        if ! "${COMPOSE[@]}" -p "$project" -f "$compose_file" \
            down --remove-orphans >> "$logfile" 2>&1; then
            warn "Compose down with -f failed; retrying project-only down for $project..."
            if ! "${COMPOSE[@]}" -p "$project" down --remove-orphans >> "$logfile" 2>&1; then
                error "Failed to stop $name. Inspect logs: $logfile"
                return 1
            fi
        fi
    else
        if ! "${COMPOSE[@]}" -p "$project" down --remove-orphans >> "$logfile" 2>&1; then
            error "Failed to stop $name. Inspect logs: $logfile"
            return 1
        fi
    fi

    if ! running_ids="$(
        docker ps -q \
            --filter "label=com.docker.compose.project=$project"
    )"; then
        error "Could not verify the final state of $name."
        return 1
    fi

    if [[ -n "$running_ids" ]]; then
        error "Some $name containers are still running."
        docker ps \
            --filter "label=com.docker.compose.project=$project" \
            >> "$logfile" 2>&1 || true
        error "Inspect logs: $logfile"
        return 1
    fi

    success "$name stopped successfully."
    return 0
}

# ------------------------------------------------------------
# Stop both projects; attempt the second even if the first fails
# ------------------------------------------------------------

FAILED=0

stop_project \
    "Frontend" \
    "$FRONTEND_PROJECT" \
    "$FRONTEND_DIR" \
    "$FRONTEND_LOG" || FAILED=1

stop_project \
    "Backend" \
    "$BACKEND_PROJECT" \
    "$BACKEND_DIR" \
    "$BACKEND_LOG" || FAILED=1

# ------------------------------------------------------------
# Final result
# ------------------------------------------------------------

if [[ "$FAILED" -ne 0 ]]; then
    error "One or more launcher projects could not be stopped."
    error "Check the logs below; they have been preserved."
    printf 'Frontend log: %s\n' "$FRONTEND_LOG" >&2
    printf 'Backend log:  %s\n' "$BACKEND_LOG" >&2
    exit 1
fi

success "APT Utility launcher stopped successfully."
info "No running containers remain in the two launcher Compose projects."
info "Database volumes and data have been preserved."
info "Diagnostic logs have been retained."

printf '\nFrontend log: %s\n' "$FRONTEND_LOG"
printf 'Backend log:  %s\n\n' "$BACKEND_LOG"

exit 0
