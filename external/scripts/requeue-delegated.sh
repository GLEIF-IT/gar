#!/bin/bash
set -eo pipefail

##################################################################
##                                                              ##
##  Requeue a QVI's delegated rotation that `kli delegate       ##
##  confirm` cannot see because its escrow entry timed out      ##
##  (first arrived long ago). Dry run unless --apply.           ##
##                                                              ##
##  Usage:  requeue-delegated.sh --pre <QVI AID> --said <d>     ##
##          requeue-delegated.sh --pre <QVI AID> --said <d> --apply
##                                                              ##
##################################################################

PWD=$(pwd)
source "$PWD/source.sh"
set -u

passcode="$(security find-generic-password -w -a "${LOGNAME}" -s ext-gar-passcode)"

docker run -i --rm \
  --entrypoint python3 \
  -v "${HOME}/.gar":/usr/local/var/keri \
  -v "${EXT_GAR_SCRIPT_DIR}":/scripts \
  -e PYTHONWARNINGS="ignore::SyntaxWarning" \
  "${KERI_IMAGE}" \
  /scripts/requeue_delegated.py --name "${EXT_GAR_NAME}" --passcode "${passcode}" \
    --alias "${EXT_GAR_AID_ALIAS}" "$@"
