# =============================================================================
# Sandbox Java — Multiagent Code Repair System
# Image : sandbox-java:latest
# Usage : Exécution isolée de Maven test + Checkstyle sur des dépôts Java
# Build : docker build -f docker/sandboxes/Dockerfile.java -t sandbox-java:latest .
# =============================================================================

FROM maven:3.9-eclipse-temurin-17-alpine

# --- Métadonnées ---
LABEL maintainer="Khalil Ben Abada & Azza Jaziri"
LABEL project="multiagent-code-repair"
LABEL language="java"

# --- Dépendances système minimales ---
RUN apk add --no-cache \
        git \
        curl \
        bash

# --- Variables d'environnement Java/Maven ---
ENV MAVEN_OPTS="-Xmx512m -XX:+UseSerialGC" \
    JAVA_OPTS="-Xmx256m"

# --- Pre-télécharger les plugins Maven courants pour accélérer les builds ---
RUN mvn dependency:resolve \
        -DincludeArtifactIds=maven-surefire-plugin,maven-checkstyle-plugin \
        --fail-never \
    || true

# --- Répertoire de travail dans le sandbox ---
WORKDIR /sandbox

# --- Utilisateur non-root pour la sécurité ---
RUN addgroup -S sandboxgroup && adduser -S sandboxuser -G sandboxgroup -h /sandbox
USER sandboxuser

# --- Commande par défaut : lancer les tests Maven ---
CMD ["mvn", "test", "--no-transfer-progress"]
