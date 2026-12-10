# PSA Tool Python 3.15 wheel break

The Python 3.15 bump was `ashcoft/psa-tool#301`. The repository had 0 stars and its last push was `2026-12-10T03:00:18Z` when checked on 2026-12-10.

## Original CI failure

`ashcoft/psa-tool` run `48056573841`, job `147443507216` (`Server tier`), failed during `Install dependencies` on Ubuntu 26.04 with Python 3.15. The job ran `pip install --only-binary :all: --require-hashes --no-deps -r requirements-dev.lock`.

```text
ERROR: No matching distribution found for numpy==2.4.6
```

## Pinned inputs and Wheelgap outputs

Fetch `services/api/requirements-dev.lock` and `services/api/Dockerfile` at each revision. The lockfile SHA-256 was `19d61aceedba40a5b8ef7c304154e09ff94cfae9fc27314829bdc86fbfb70c46` on both revisions.

| Revision | Commit | Dockerfile SHA-256 | Base image |
| --- | --- | --- | --- |
| `main` | `5ef307832682e3442ba4f6944b73ac29139e6d39` | `b3cde961df36f0eb70f16b5f618d4f438fd528576f8b3381a95a8bd33ca85dc7` | `python:3.14-slim` |
| Bump | `7ed10b38f8c38db49965f7069f8086f04a6f4960` | `e70feed2404396b3a7c5c5164068e342567432dbf88d506da7c379fc7dc621f7` | `python:3.15-slim` |

Run the same command from the directory containing the two fetched files on each revision.

```sh
uvx --from wheelgap==0.19.0 wheelgap requirements-dev.lock --dockerfile Dockerfile -t linux-x86_64 --no-build-info --color never --json
```

`main` exited 0 with this JSON summary.

```json
{
  "packages": 50,
  "with_gaps": 0,
  "per_target": {
    "linux-x86_64": {
      "source": 0,
      "missing": 0,
      "unknown": 0
    }
  }
}
```

The bump exited 1 with this JSON summary and these package rows.

```json
{
  "summary": {
    "packages": 50,
    "with_gaps": 2,
    "per_target": {
      "linux-x86_64": {
        "source": 0,
        "missing": 2,
        "unknown": 0
      }
    }
  },
  "packages_with_gaps": [
    {
      "name": "numpy",
      "version": "2.4.6",
      "results": {
        "linux-x86_64": "missing"
      },
      "error": null
    },
    {
      "name": "pandas",
      "version": "2.3.3",
      "results": {
        "linux-x86_64": "missing"
      },
      "error": null
    }
  ]
}
```

Wheelgap found the missing NumPy wheel reported by CI. It also found a missing pandas wheel for the same target.

## Official wheels and project workaround

Run on the bump.

```sh
uvx --from wheelgap==0.19.0 wheelgap requirements-dev.lock --dockerfile Dockerfile -t linux-x86_64 --no-build-info --color never --fix
```

```text
numpy 2.4.6 -> 2.5.2: linux-x86_64
pandas 2.3.3 -> 3.0.6: linux-x86_64
```

Those versions have official CPython 3.15 wheels. `pandapower==3.5.6` requires `numpy<2.5` and `pandas~=2.3`, so both suggested upgrades exceed its constraints. The merged workaround in `ashcoft/psa-tool#311` holds Python below 3.15 and keeps NumPy pinned to 2.4.6.
