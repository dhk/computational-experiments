# Image for the weekly Cloud Run job fcc-weekly (Experiment 001). Design:
# experiments/001-spatial-density/docs/design/001-cloud-run-pipeline.md
#
# The code is cloned from GitHub at GIT_REF when the image is built, not copied from the
# build machine, so each image is exactly one commit, with the git metadata the release
# manifest and the build reports record. cloud/cloudbuild.yaml passes GIT_REF.
FROM python:3.12-slim-bookworm

# git for the clone and the commit records, curl for the FCC downloads, the Google Cloud CLI
# for gcloud storage and bq (bq signs in as the job's service account, no key file).
RUN apt-get update \
 && apt-get install -y --no-install-recommends ca-certificates curl git gnupg \
 && curl -fsSL https://packages.cloud.google.com/apt/doc/apt-key.gpg \
      | gpg --dearmor -o /usr/share/keyrings/cloud.google.gpg \
 && echo "deb [signed-by=/usr/share/keyrings/cloud.google.gpg] https://packages.cloud.google.com/apt cloud-sdk main" \
      > /etc/apt/sources.list.d/google-cloud-sdk.list \
 && apt-get update \
 && apt-get install -y --no-install-recommends google-cloud-cli \
 && rm -rf /var/lib/apt/lists/*

COPY --from=ghcr.io/astral-sh/uv:latest /uv /uvx /usr/local/bin/

ARG GIT_REF=main
RUN git clone --filter=blob:none https://github.com/dhk/computational-experiments /app \
 && git -C /app checkout --detach "$GIT_REF" \
 && git -C /app log -1 --format='image code: %h %cI %s'

WORKDIR /app/experiments/001-spatial-density
ENV UV_FROZEN=1 UV_PYTHON_DOWNLOADS=never UV_CACHE_DIR=/opt/uv-cache
# Dependencies from uv.lock, and the Hugging Face CLI the upload and tag steps call through uvx.
RUN uv sync --locked \
 && uvx --from huggingface_hub hf --help >/dev/null

ENTRYPOINT ["/app/experiments/001-spatial-density/cloud/run-weekly.sh"]
