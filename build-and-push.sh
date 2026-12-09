#!/bin/bash

set -e

# Check arguments
if [ "$#" -ne 2 ]; then
    echo "Usage: $0 <organization_slug> <competition_slug>"
    echo "Example: $0 acme-corp ml-challenge-2024"
    exit 1
fi

ORGANIZATION=$1
COMPETITION=$2

# Construct tag suffix
TAG_SUFFIX="latest"

# Image tags
NOTEBOOK_TAG="nitroai/${ORGANIZATION}_${COMPETITION}-notebook:${TAG_SUFFIX}"
JUDGE_PROXY_TAG="nitroai/${ORGANIZATION}_${COMPETITION}-judge-proxy:${TAG_SUFFIX}"

echo "Building and pushing images with tag suffix: ${TAG_SUFFIX}"
echo "Notebook image: ${NOTEBOOK_TAG}"
echo "Judge proxy image: ${JUDGE_PROXY_TAG}"
echo ""

# Build notebook image
echo "Building notebook image..."
docker build -t "${NOTEBOOK_TAG}" -f jupyter-server/Dockerfile jupyter-server

# Build judge proxy image
echo "Building judge proxy image..."
docker build -t "${JUDGE_PROXY_TAG}" -f submission-proxy/Dockerfile submission-proxy

# Push images
echo "Pushing notebook image..."
docker push "${NOTEBOOK_TAG}"

echo "Pushing judge proxy image..."
docker push "${JUDGE_PROXY_TAG}"

echo ""
echo "Successfully built and pushed:"
echo "  - ${NOTEBOOK_TAG}"
echo "  - ${JUDGE_PROXY_TAG}"
