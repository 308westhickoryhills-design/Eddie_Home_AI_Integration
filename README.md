# Eddie Home AI integration

Release distribution for the Eddie Home AI Home Assistant conversation integration. Version 0.1.5 is a tested preview; it basic routing remains compatible with backend app version 0.1.0; the new Phrase Manager requires backend 0.1.1 and requires Home Assistant Core 2026.12.2 or newer.

## Install or update

In Home Assistant Marketplace, add this repository as a custom **Integration**, download version 0.1.5 and restart Core in a maintenance window. Back up first. If an existing installation uses the local app, leave that app and the existing integration config entry in place. Do not delete or re-pair the integration unnecessarily.

New installations need the separate [Eddie Home AI app](https://github.com/308westhickoryhills-design/Eddie_Home_AI_App). Pair with the app hostname and the companion token from its Diagnostics page, not the Gemini API key. Configure a dedicated Assist pipeline and disable its "Prefer handling commands locally" option so that Eddie's own permission checks apply. Keep your normal pipeline while testing. Grant only intended Home Assistant exposed entities in Eddie.

Local routing supports exact authorized device names, same-room Music Assistant playback, one-word play/pause/resume and context-aware stop commands and approved sensor metrics; ambiguous targets fail closed. Natural local acknowledgments use no paid model calls. Other conversations can use the configured paid Gemini backend. Real-room verification is still required. The separate backend adds an administrator-only Phrase Manager with 146 preloaded exact shortcuts for music, TV, and read-only energy/status actions. TV control requires one exposed and separately approved TV in the originating room and a supported Home Assistant media-player action; no raw ADB. No room vacancy or media ducking features in this version.

This repo contains release code only. Never post credentials, screenshots containing secrets, or exported household data here.
