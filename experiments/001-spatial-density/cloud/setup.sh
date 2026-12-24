#!/usr/bin/env bash
# Set up the weekly Cloud Run job fcc-weekly, one step at a time. Every step prints its commands
# and runs nothing unless --execute is given. Design: docs/design/001-cloud-run-pipeline.md.
#
#   cloud/setup.sh <step> [--execute]
#
# Steps, in order (run each dry first, read it, then add --execute):
#   apis      enable Cloud Run, Cloud Scheduler, Cloud Build, Artifact Registry, Secret Manager
#   bucket    the private state bucket (issue #41's settings); skip its create if #41 made it
#   accounts  service accounts fcc-weekly (runs the job) and fcc-weekly-scheduler (starts it),
#             and the job's grants: BigQuery job user, owner of the three fcc_wireless datasets,
#             object admin on the bucket
#   secret    the hf-token secret and the job's access to it; you add the token yourself
#   image     build the image from GitHub at REF (a commit on main) into Artifact Registry
#   job       create or update the job with RUN_MODE=dry-run: it can only dry-run until go-live
#   schedule  two Cloud Scheduler triggers, Monday 06:00 and 14:00 Los Angeles time, created paused
#   seed      copy lobster's data folder to the bucket (run on lobster; needs DATA)
#   dry-run   run the job once as a dry run and wait for it
#   go-live   set RUN_MODE=execute and resume the triggers; only after lobster's cron is off
#             and a fresh seed
#
# Settings (environment): PROJECT (computational-experiments), REGION (us-central1),
# BUCKET (ce-fcc-data-backup), JOB (fcc-weekly), REF (commit for "image"), DATA (for "seed").
set -euo pipefail

STEP="${1:-}"; EXECUTE="${2:-}"
[[ -n "$STEP" && ( -z "$EXECUTE" || "$EXECUTE" == --execute ) ]] || {
  sed -n '2,24p' "$0" | sed 's/^# \{0,1\}//' >&2; exit 2; }

PROJECT="${PROJECT:-computational-experiments}"
REGION="${REGION:-us-central1}"
BUCKET="${BUCKET:-ce-fcc-data-backup}"
JOB="${JOB:-fcc-weekly}"
STATE="gs://$BUCKET/001/data"
SA="$JOB@$PROJECT.iam.gserviceaccount.com"
SA_SCHED="$JOB-scheduler@$PROJECT.iam.gserviceaccount.com"
REPO_AR="$REGION-docker.pkg.dev/$PROJECT/ce"
EXP="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SYNC_EXCLUDE='(^|/)\.duckdb_tmp/|^(site|pages|logs)/'
G=(gcloud --project="$PROJECT")

run() { # print a command; run it with --execute
  printf '+'; printf ' %q' "$@"; printf '\n'
  if [[ "$EXECUTE" == --execute ]]; then "$@"; fi
}

image_for() { echo "$REPO_AR/$JOB:${1:0:12}"; }

case "$STEP" in
  apis)
    run "${G[@]}" services enable run.googleapis.com cloudscheduler.googleapis.com \
      cloudbuild.googleapis.com artifactregistry.googleapis.com secretmanager.googleapis.com
    ;;
  bucket)
    run "${G[@]}" storage buckets create "gs://$BUCKET" --location=US --default-storage-class=STANDARD \
      --uniform-bucket-level-access --public-access-prevention
    run "${G[@]}" storage buckets update "gs://$BUCKET" --versioning
    lifecycle="$(mktemp)"
    echo '{"rule": [{"action": {"type": "Delete"}, "condition": {"daysSinceNoncurrentTime": 30}}]}' >"$lifecycle"
    run "${G[@]}" storage buckets update "gs://$BUCKET" --lifecycle-file="$lifecycle"
    run "${G[@]}" storage buckets describe "gs://$BUCKET" \
      --format="yaml(public_access_prevention,uniform_bucket_level_access,versioning_enabled,location)"
    ;;
  accounts)
    run "${G[@]}" iam service-accounts create "$JOB" --display-name="FCC weekly release (Cloud Run job)"
    run "${G[@]}" iam service-accounts create "$JOB-scheduler" --display-name="Starts the FCC weekly job"
    run "${G[@]}" projects add-iam-policy-binding "$PROJECT" --member="serviceAccount:$SA" \
      --role=roles/bigquery.jobUser --condition=None
    # Data owner, not editor: datasets, retention and release-mark change dataset descriptions and
    # expirations (bigquery.datasets.update). Granted on the three datasets only, never the project.
    for ds in fcc_wireless fcc_wireless_silver fcc_wireless_bronze; do
      run bq --project_id="$PROJECT" --location=US query --use_legacy_sql=false \
        "GRANT \`roles/bigquery.dataOwner\` ON SCHEMA \`$PROJECT.$ds\` TO \"serviceAccount:$SA\""
    done
    run "${G[@]}" storage buckets add-iam-policy-binding "gs://$BUCKET" --member="serviceAccount:$SA" \
      --role=roles/storage.objectAdmin
    ;;
  secret)
    run "${G[@]}" secrets create hf-token --replication-policy=automatic
    run "${G[@]}" secrets add-iam-policy-binding hf-token --member="serviceAccount:$SA" \
      --role=roles/secretmanager.secretAccessor
    cat <<EOF
# Then add the token yourself (a Hugging Face write token for the davehk account, ideally
# fine-grained to the one dataset repo). It is read without echo and never lands in shell history:
read -rsp 'Hugging Face token: ' T && printf '%s' "\$T" | gcloud --project=$PROJECT secrets versions add hf-token --data-file=- ; unset T; echo
EOF
    ;;
  image)
    : "${REF:?set REF to the commit on main to build, from git rev-parse origin/main}"
    [[ "$REF" =~ ^[0-9a-f]{40}$ ]] || { echo "REF must be a full 40-character commit SHA" >&2; exit 2; }
    run "${G[@]}" artifacts repositories create ce --repository-format=docker --location="$REGION" \
      --description="Images for computational-experiments jobs"
    run "${G[@]}" builds submit "$EXP/cloud" --region="$REGION" --config="$EXP/cloud/cloudbuild.yaml" \
      --substitutions="_GIT_REF=$REF,_IMAGE=$(image_for "$REF")"
    echo "# Once the job exists, a new image reaches it with:"
    echo "#   gcloud --project=$PROJECT run jobs update $JOB --region=$REGION --image=$(image_for "$REF")"
    ;;
  job)
    : "${REF:?set REF to the commit the image was built from}"
    # The ephemeral disk needs a recent gcloud (Google's page says to run gcloud components update;
    # on an apt install, upgrade google-cloud-cli). Jobs run on the second generation environment,
    # which the disk needs, by default.
    if ! gcloud run jobs deploy --help 2>/dev/null | grep -q ephemeral-disk; then
      echo "warning: this gcloud's run jobs deploy does not list type=ephemeral-disk; update gcloud first" >&2
    fi
    # 8 vCPU and 32 GiB: DuckDB takes half the memory and spills to the 100 GiB disk; the ULS build
    # was killed at 15.5 GB on lobster before PR 20. Six hours per attempt and no retries: a failed
    # week wants a look before it runs again (gcloud run jobs execute). Size down after real timings.
    run "${G[@]}" run jobs deploy "$JOB" --region="$REGION" --image="$(image_for "$REF")" \
      --service-account="$SA" --cpu=8 --memory=32Gi \
      --tasks=1 --max-retries=0 --task-timeout=6h \
      --add-volume=name=work,type=ephemeral-disk,size=100Gi --add-volume-mount=volume=work,mount-path=/work \
      --set-env-vars="RUN_MODE=dry-run,DATA=/work/data,STAGE_ROOT=/work/hf-stage,STATE=$STATE,CLOUDSDK_CORE_PROJECT=$PROJECT" \
      --set-secrets=HF_TOKEN=hf-token:latest
    ;;
  schedule)
    run "${G[@]}" run jobs add-iam-policy-binding "$JOB" --region="$REGION" \
      --member="serviceAccount:$SA_SCHED" --role=roles/run.invoker
    # The FCC posts the complete files on Sunday. 06:00 Monday picks them up; 14:00 is the retry,
    # a no-op once the week is published, and after 06:00's six-hour timeout, so they never overlap.
    for when in "0 6 * * 1:mon-0600" "0 14 * * 1:mon-1400"; do
      cron="${when%%:*}"; name="$JOB-${when##*:}"
      run "${G[@]}" scheduler jobs create http "$name" --location="$REGION" \
        --schedule="$cron" --time-zone=America/Los_Angeles --http-method=POST \
        --uri="https://run.googleapis.com/v2/projects/$PROJECT/locations/$REGION/jobs/$JOB:run" \
        --oauth-service-account-email="$SA_SCHED" \
        --oauth-token-scope=https://www.googleapis.com/auth/cloud-platform
      run "${G[@]}" scheduler jobs pause "$name" --location="$REGION"
    done
    ;;
  seed)
    : "${DATA:?set DATA to the lobster data folder}"
    [[ -d "$DATA/raw" && -d "$DATA/uls/raw" ]] || { echo "$DATA has no raw/ and uls/raw/; check DATA" >&2; exit 2; }
    du -sh "$DATA" "$DATA/raw" "$DATA/uls/raw" 2>/dev/null || true
    if [[ "$EXECUTE" != --execute ]]; then  # gcloud's own dry run only lists, so it runs here
      "${G[@]}" storage rsync --recursive --exclude="$SYNC_EXCLUDE" --dry-run "$DATA" "$STATE" | tail -20
    fi
    run "${G[@]}" storage rsync --recursive --exclude="$SYNC_EXCLUDE" "$DATA" "$STATE"
    ;;
  dry-run)
    run "${G[@]}" run jobs execute "$JOB" --region="$REGION" --update-env-vars=RUN_MODE=dry-run --wait
    ;;
  go-live)
    run "${G[@]}" run jobs update "$JOB" --region="$REGION" --update-env-vars=RUN_MODE=execute
    for name in "$JOB-mon-0600" "$JOB-mon-1400"; do
      run "${G[@]}" scheduler jobs resume "$name" --location="$REGION"
    done
    ;;
  *) echo "unknown step: $STEP" >&2; exit 2 ;;
esac
[[ "$EXECUTE" == --execute ]] || echo "(dry run: add --execute to run these)"
