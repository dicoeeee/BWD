#!/bin/sh
set -eu

# Offline hosts may preload the images or point Compose at their own registry.
for service in minio minio-init; do
    image=$("$@" config --images "$service")
    if docker image inspect "$image" >/dev/null 2>&1; then
        continue
    fi
    case "$image" in
        minio/minio:RELEASE.2025-09-07T16-13-09Z) target=minio ;;
        minio/mc:RELEASE.2025-08-13T08-35-41Z) target=mc ;;
        *) docker pull "$image"; continue ;;
    esac
    docker build --target "$target" --tag "$image" infra/minio
done
