#!/bin/bash

set -e

# Check arguments
if [ "$#" -ne 2 ]; then
    echo "Usage: $0 <organization_slug> <competition_slug>"
    echo "Example: $0 acme-corp ml-challenge-2024"
    echo "Set PUBLIC_S3_DOMAIN_URL to read the requirements from another judge (default: https://s3-production-public.nitro-ai.org)."
    exit 1
fi

ORGANIZATION=$1
COMPETITION=$2
PUBLIC_S3_DOMAIN_URL="${PUBLIC_S3_DOMAIN_URL:-https://s3-production-public.nitro-ai.org}"
REQUIREMENTS_URL="${PUBLIC_S3_DOMAIN_URL}/${ORGANIZATION}/${COMPETITION}/requirements"

echo "Downloading the competition's requirements from ${REQUIREMENTS_URL}..."
REQUIREMENTS_FILE=$(mktemp)
trap 'rm -f "${REQUIREMENTS_FILE}"' EXIT
REQUIREMENTS_STATUS=$(curl -sS -o "${REQUIREMENTS_FILE}" -w '%{http_code}' "${REQUIREMENTS_URL}")
if [ "${REQUIREMENTS_STATUS}" = "404" ]; then
    echo "The competition ${ORGANIZATION}/${COMPETITION} has no environment on the judge. Set it in the Environment section of the Technical Setup tab."
    exit 1
fi
if [ "${REQUIREMENTS_STATUS}" != "200" ]; then
    echo "${REQUIREMENTS_URL} answered ${REQUIREMENTS_STATUS}."
    exit 1
fi
cp "${REQUIREMENTS_FILE}" jupyter-server/requirements_contestant.txt
cp "${REQUIREMENTS_FILE}" submission-proxy/requirements_contestant.txt
echo ""

# Construct tag suffix
TAG_SUFFIX="latest"

# Image tags
NOTEBOOK_TAG="nitroai/${ORGANIZATION}_${COMPETITION}_notebook:${TAG_SUFFIX}"
JUDGE_PROXY_TAG="nitroai/${ORGANIZATION}_${COMPETITION}_judge-proxy:${TAG_SUFFIX}"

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
