"""
The haul script on its own: `scripts/common/haul/` run against a running HQ.

    python -m scripts.haul --hq http://127.0.0.1:8000 --report haul.json [--config haul-config.json]
    python -m scripts.haul --hq ... --report haul.json --release      # give the ships back to automation

`scripts.expand` runs the same beside itself, so start this only for an HQ without it (or with its `haul` off).
"""
