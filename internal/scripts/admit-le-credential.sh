#!/bin/bash

##################################################################
##                                                              ##
##             Script for admitting the LE credential           ##
##                                                              ##
##  Finds the latest IPEX GRANT of an LE credential to the      ##
##  group AID and admits it with the grant's SAID and datetime  ##
##  (the same pair on every member, so the admits combine).     ##
##                                                              ##
##  Usage:  admit-le-credential.sh            (poll 15s first)  ##
##          admit-le-credential.sh --poll 0   (no polling)      ##
##          admit-le-credential.sh --manual   (enter by hand)   ##
##          admit-le-credential.sh --yes      (no confirmation) ##
##                                                              ##
##################################################################

PWD=$(pwd)
source $PWD/source.sh

POLL=15
MANUAL=0
YES=0
while [ $# -gt 0 ]; do
  case "$1" in
    --poll) POLL="$2"; shift 2 ;;
    --manual) MANUAL=1; shift ;;
    --yes|-y) YES=1; shift ;;
    *) echo "unknown option: $1" >&2; exit 2 ;;
  esac
done

# Capture password and salt
passcode="$(security find-generic-password -w -a "${LOGNAME}" -s int-gar-passcode)"

SAID=""
datetime=""
if [ "${MANUAL}" = 0 ]; then
  # No tty, so stdout is just the "<said> <dt>" line; the summary goes to stderr.
  found="$(docker run -i --rm \
    --entrypoint python3 \
    -v "${HOME}/.gar":/usr/local/var/keri \
    -v "${INT_GAR_SCRIPT_DIR}":/scripts \
    -v "${INT_GAR_DATA_DIR}":/data \
    -e PYTHONWARNINGS="ignore::SyntaxWarning" \
    "${KERI_IMAGE}" \
    /scripts/last_grant.py --name "${INT_GAR_NAME}" --passcode "${passcode}" \
      --alias "${INT_GAR_AID_ALIAS}" --poll "${POLL}")"
  read -r SAID datetime <<< "${found}"
fi

if [ -n "${SAID}" ] && [ -n "${datetime}" ]; then
  if [ "${YES}" = 0 ]; then
    read -p "Admit grant ${SAID} with datetime ${datetime}? [y/N] " -r ok
    case "${ok}" in y|Y|yes) ;; *) echo "Not admitted."; exit 1 ;; esac
  fi
else
  [ "${MANUAL}" = 0 ] && echo "Could not find the grant automatically; enter it by hand."
  read -p "Enter the SAID of the IPEX GRANT for the LE credential: " -r SAID
  read -p "Enter the datetime of the IPEX Grant for the LE credential to use: " -r datetime
fi

kli ipex admit \
    --name "${INT_GAR_NAME}" \
    --passcode "${passcode}" \
    --alias "${INT_GAR_AID_ALIAS}" \
    --said "${SAID}" \
    --time "${datetime}"
