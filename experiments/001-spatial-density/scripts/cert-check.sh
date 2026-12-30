#!/usr/bin/env bash
# cert-check: fail when a site's HTTPS certificate is close to expiry, so ce-alert can raise it.
#
#   scripts/cert-check.sh [--min-days N] [host ...]     default hosts: fcc-wireless.dhk.io drugs.dhk.io
#
# acme.sh on the Namecheap host renews the Let's Encrypt certificates about 30 days before they expire
# and its cron output goes nowhere, so a failed renewal is silent. Run this daily from lobster through
# scripts/ce-alert: it exits 1 when any certificate has fewer than N days left (default 21, so a
# renewal that missed its first week of tries is caught with three weeks to fix it), or can't be read.
set -uo pipefail

min=21
hosts=()
while [ $# -gt 0 ]; do
  case "$1" in
    --min-days) min="$2"; shift 2 ;;
    -h|--help) sed -n '2,9p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) hosts+=("$1"); shift ;;
  esac
done
[ "${#hosts[@]}" -gt 0 ] || hosts=(fcc-wireless.dhk.io drugs.dhk.io)
case "$min" in ""|*[!0-9]*) echo "cert-check: --min-days takes a whole number" >&2; exit 2 ;; esac

bad=0
for h in "${hosts[@]}"; do
  # openssl's own -timeout covers DTLS only, so a host that accepts TCP and then stalls would hang
  # the check; `timeout` bounds the whole probe, and a timed-out probe counts as unreadable.
  end="$(echo | timeout 20 openssl s_client -connect "$h:443" -servername "$h" 2>/dev/null \
         | openssl x509 -noout -enddate 2>/dev/null | sed 's/^notAfter=//')"
  if [ -z "$end" ]; then
    echo "cert-check: $h: could not read the certificate"
    bad=1; continue
  fi
  left=$(( ( $(date -u -d "$end" +%s) - $(date -u +%s) ) / 86400 ))
  if [ "$left" -lt "$min" ]; then
    echo "cert-check: $h: certificate ends $end, $left days left (under $min); check acme.sh on the host"
    bad=1
  else
    echo "cert-check: $h: $left days left (ends $end)"
  fi
done
exit "$bad"
