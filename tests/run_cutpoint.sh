#!/usr/bin/env bash
set -euo pipefail

readonly cut_point="${1:?usage: run_cutpoint.sh CUT_POINT REFERENCE_TRACE RUN_DIR MATRIX_ROW [EVIDENCE_JSON]}"
readonly reference_trace="${2:?usage: run_cutpoint.sh CUT_POINT REFERENCE_TRACE RUN_DIR MATRIX_ROW [EVIDENCE_JSON]}"
readonly run_dir="${3:?usage: run_cutpoint.sh CUT_POINT REFERENCE_TRACE RUN_DIR MATRIX_ROW [EVIDENCE_JSON]}"
readonly matrix_row="${4:?usage: run_cutpoint.sh CUT_POINT REFERENCE_TRACE RUN_DIR MATRIX_ROW [EVIDENCE_JSON]}"
readonly evidence_json="${5:-$run_dir/evidence.json}"
readonly app_root="${APP_ROOT:-/workspace/app}"

mkdir -p "$run_dir"
python3 "$app_root/controller/ota_controller.py" cutpoint \
    --cut "$cut_point" --output-dir "$run_dir"

exec "$app_root/tests/verify_cutpoint.sh" \
    "$cut_point" "$reference_trace" "$run_dir" "$matrix_row" "$evidence_json"
