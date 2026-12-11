# =============================================================================
# Sandbox Go — Multiagent Code Repair System
# Image : sandbox-go:latest
# Usage : Exécution isolée de go test + golangci-lint sur des dépôts Go
# Build : docker build -f docker/sandboxes/Dockerfile.go -t sandbox-go:latest .
# =============================================================================

FROM golang:1.22-alpine

# --- Métadonnées ---
LABEL maintainer="Khalil Ben Abada & Azza Jaziri"
LABEL project="multiagent-code-repair"
LABEL language="go"

# --- Dépendances système minimales ---
RUN apk add --no-cache \
        git \
        curl \
        bash \
        gcc \
        musl-dev

# --- Variables d'environnement Go ---
ENV CGO_ENABLED=0 \
    GOOS=linux \
    GOARCH=amd64 \
    GOPATH=/go

# --- Installer golangci-lint (outil de linting Go) ---
RUN curl -sSfL https://raw.githubusercontent.com/golangci/golangci-lint/master/install.sh \
    | sh -s -- -b /usr/local/bin v1.57.2

# --- Répertoire de travail dans le sandbox ---
WORKDIR /sandbox

# --- Utilisateur non-root pour la sécurité ---
RUN addgroup -S sandboxgroup && adduser -S sandboxuser -G sandboxgroup
USER sandboxuser

# --- Commande par défaut : lancer les tests Go ---
CMD ["go", "test", "./...", "-v", "-timeout", "30s"]
