"""Our own phone-call loop: one process, many calls, each on a carrier's audio stream (D-1097).

The loop knows no tenant and holds no client data. A call's whole configuration, its provider
keys included, arrives from our API when the call connects (`calevate_shared.voice_session`)
and leaves with it. `docs/VOICE-WORKER.md` is the map of these modules.
"""
