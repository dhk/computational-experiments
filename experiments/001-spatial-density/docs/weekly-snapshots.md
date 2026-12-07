# Weekly snapshots

The FCC rebuilds the complete ASR and ULS files every Sunday and keeps no archive of
past weeks, so a week that isn't downloaded can't be recovered. Observed changes
(`fact_registration_change`, the SCD2 histories, and the map's planned Changes mode)
need one snapshot per week.

`scripts/weekly-snapshot.sh` runs `python -m fccasr.weekly`, which:

- asks the FCC for each source's `Last-Modified` date without downloading;
- skips the week if `$DATA/raw/<date>/` (ASR) or `$DATA/uls/raw/<date>/` (ULS) has a
  `manifest.json`, and leaves alone a folder that exists without one (exit 2);
- otherwise runs the same download as `fccasr acquire` and `fccasr uls-acquire`, so each
  manifest records `retrieved_at` (issue #74);
- flags a download whose files come from different FCC builds (exit 2).

It never builds, loads BigQuery, publishes the map, uploads to Hugging Face, or deletes
anything. Building a new week stays a manual step: `build <date>` then `uls-build <date>`.

## On lobster

```
DATA=/home/dhk/src/computational-experiments/experiments/001-spatial-density/data \
  /home/dhk/src/computational-experiments/experiments/001-spatial-density/scripts/weekly-snapshot.sh --dry-run
```

Drop `--dry-run` to download. Each run appends to `$DATA/logs/weekly-snapshot.log` and
a line to the shared `ce-run` log. A lock file stops two runs overlapping.

Cron (America/Los_Angeles): Sunday 22:00, with a Monday 06:00 retry that skips if
Sunday already got the week.

```
CRON_TZ=America/Los_Angeles
0 22 * * 0 DATA=/home/dhk/src/computational-experiments/experiments/001-spatial-density/data /home/dhk/src/computational-experiments/experiments/001-spatial-density/scripts/weekly-snapshot.sh >/dev/null 2>&1
0 6 * * 1 DATA=/home/dhk/src/computational-experiments/experiments/001-spatial-density/data /home/dhk/src/computational-experiments/experiments/001-spatial-density/scripts/weekly-snapshot.sh >/dev/null 2>&1
```

`CRON_TZ` works in cronie; Debian and Ubuntu's cron ignore it and use the system time
zone (`timedatectl`).
