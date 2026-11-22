#!/usr/bin/env bash
set -euo pipefail

stage=$(dirname "$(realpath "$0")")
source "$stage/runtime.env"
exec 9>"$stage/worker.lock"
flock -n 9 || exit 0
stack=(docker compose -p dentro-dailycatalog --env-file "$compose_env"
    -f "$stage/release/rebuild/automation/compose.yaml" -f "$stage/override.yaml" --profile scope-onboarding)

queue() {
    "${stack[@]}" run --rm --no-deps -T source-scope-discovery         rebuild.listings.source_recheck_queue "$1" --work /evidence/source-discovery-bodies
}
queue enqueue
# Other consumers may run without the shared reservation. Require sustained idle before claiming.
for sample in 1 2 3; do
    idle=$(nvidia-smi --id="$device" --query-gpu=utilization.gpu --format=csv,noheader,nounits)
    if ! [[ $idle =~ ^[0-9]+$ ]] || (( idle > 5 )); then
        echo 'GPU busy; queued advice remains available'
        exit 0
    fi
    sleep 2
done
job=$(queue claim)
[[ $job != null ]] || exit 0
if answer=$(printf '%s' "$job" | timeout 390 docker run --rm -i --network none     --device "nvidia.com/gpu=$device" --cpus 6 --memory 26g --memory-swap 26g     --pids-limit 128 --cap-drop ALL --cap-add DAC_OVERRIDE --security-opt no-new-privileges     --read-only --tmpfs /tmp:size=256m -v "$stage/release:/opt/dentro:ro"     -v "$model_weights:/weights:ro" -v "$HOME/gpu-admission:/gpu-admission"     -w /opt/dentro --entrypoint /usr/local/bin/python3 "$model_image"     -B -m rebuild.listings.dossier_analysis_gpu); then
    selection=$(printf '%s' "$answer" | python3 -c 'import json,sys; print(json.dumps(json.load(sys.stdin).get("quote","")))')
else
    selection=null
fi
printf '%s' "$job" | python3 -c 'import json,sys; print(json.dumps({"lease":json.load(sys.stdin)["lease"],
    "selection":json.loads(sys.argv[1])}))' "$selection" | queue settle
