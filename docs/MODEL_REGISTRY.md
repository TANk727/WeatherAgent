# Model registry (Phase 6B)

Hopsworks Model Registry, registered and verified 26 December 2026 (UTC).

| Model | Version | Files | Size | Download |
|---|---|---|---|---|
| `karachi_weather_champions` | 1 | 17 | 11.8 MB | 21 to 23 s |
| `karachi_sarimax_challengers` | 1 | 9 | 22 KB | 7 to 9 s |

    python scripts/model_registry.py champions            # package only
    python scripts/model_registry.py champions --write    # register and verify
    python scripts/model_registry.py sarimax --write

## Contents

Each version holds the model files and `registry.json`.

- **Champions:** bundle `20261226T1900Z` unchanged (`manifest.json`, nine
  models, six LSTM scalers), with the target and output mapping, preprocessing,
  training cutoff, dependency versions and experimental rainfall labels. No
  metrics: the refit has no holdout score.
- **SARIMAX challengers:** the eight frozen JSON models (cutoff 1 January 2026),
  their configuration and parameters, reconstruction steps and the hashes of the
  history CSVs they were fitted on. The CSVs are not included. Never used by
  production inference.

The code is not in the registry: loading needs this repository.

## Loading

    from src.forecasting import registry
    pins = json.loads(Path("docs/model_registry.json").read_text())
    bundle = registry.load_champions(project.get_model_registry(), pins, empty_folder)

`docs/model_registry.json` pins the version and file hashes. Files are checked
against it before anything is opened, because joblib files can run code.

## Versions

The version is set explicitly: highest stored plus one. The description holds a
fingerprint of the model files; registering the same files again uploads
nothing. A change to the metadata alone does not make a new version unless
`PACKAGE_FORMAT` is raised. Versions are never deleted by this code.

## Verification

A fresh process, blocked from opening anything under `models/`, downloaded each
version and checked every hash against the pin.

- Champions: all 24 horizons, 192 values, none unavailable, 48 rainfall values
  marked experimental; identical to the local bundle on the same inputs.
- SARIMAX: 192 values (8 targets, 24 horizons, issue time 26 December 2025),
  identical to the local files. It reads the local history CSVs, not models.

## After Phase 6C

`karachi_champion_manifest`, written on the first promotion, names the current
champion version (`TRAINING.md`).

## Storage

The project's storage quota is unset (-1). Used space is not exposed, and the
free tier's real limit is not published.
