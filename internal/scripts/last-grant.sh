#!/bin/bash
set -eo pipefail

##################################################################
##                                                              ##
##  Show the latest IPEX GRANT received by the group AID for a  ##
##  credential schema (default: LE). Polls mailboxes 15s first. ##
##                                                              ##
##  Usage:  last-grant.sh                   (LE schema)         ##
##          last-grant.sh --poll 0          (skip mailbox poll) ##
##          last-grant.sh --schema <SAID>   (another schema)    ##
##          last-grant.sh --json            (record for jq)     ##
##                                                              ##
##################################################################

PWD=$(pwd)
source "$PWD/source.sh"
set -u

passcode="$(security find-generic-password -w -a "${LOGNAME}" -s int-gar-passcode)"

docker run -i --rm \
  --entrypoint python3 \
  -v "${HOME}/.gar":/usr/local/var/keri \
  -v "${INT_GAR_SCRIPT_DIR}":/scripts \
  -v "${INT_GAR_DATA_DIR}":/data \
  -e PYTHONWARNINGS="ignore::SyntaxWarning" \
  "${KERI_IMAGE}" \
  /scripts/last_grant.py --name "${INT_GAR_NAME}" --passcode "${passcode}" \
    --alias "${INT_GAR_AID_ALIAS}" "$@"
