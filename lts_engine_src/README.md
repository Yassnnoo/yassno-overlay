# LTS source

Local guarded engine for rFactor 2 AOS RP 94 (separate history per track and vehicle). Requires Node.js and the installed mod, ModMgr, and the player’s own DAM telemetry. The engine extracts the needed physics and track files on the local machine and calibrates using local outings. The distributed starting assumptions are generic and experimental. No mod archives, extracted physics, tracks, telemetry, personal setups, history, or calculated reports are included.

`release.py` packages only the explicit runtime file allowlist into `lts_engine_bundle.txt`. The launcher extracts it into its local cache and runs the guarded service as a separate process.
