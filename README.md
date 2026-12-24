# Eddie Home AI integration

Release distribution for the Eddie Home AI Home Assistant conversation integration. Version 0.1.6 is a tested preview. Room Manager requires backend 0.1.2 and Home Assistant Core 2026.12.2 or newer. Basic local routing remains compatible with the older backend.

## Install or update

In Home Assistant Marketplace, add this repository as a custom **Integration**, download version 0.1.6 and restart Core in a maintenance window. Back up first. If an existing installation uses the local app, leave that app and the existing integration config entry in place. Do not delete or re-pair the integration unnecessarily.

New installations need the separate [Eddie Home AI app](https://github.com/308westhickoryhills-design/Eddie_Home_AI_App). Pair with the app hostname and the companion token from its Diagnostics page, not the Gemini API key. Configure a dedicated Assist pipeline and disable its "Prefer handling commands locally" option so that Eddie's own permission checks apply. Keep your normal pipeline while testing. Grant only intended Home Assistant exposed entities in Eddie.

Local routing supports exact authorized device names, same-room Music Assistant playback, one-word play/pause/resume and context-aware stop commands and approved sensor metrics; ambiguous targets fail closed. Natural local acknowledgments use no paid model calls. Other conversations can use the configured paid Gemini backend. Real-room verification is still required. The separate backend adds an administrator-only Phrase Manager with 146 preloaded exact shortcuts for music, TV, and read-only energy/status actions. TV control requires one exposed and separately approved TV in the originating room and a supported Home Assistant media-player action; no raw ADB.

This repo contains release code only. Never post credentials, screenshots containing secrets, or exported household data here.

## Room Manager and voice priority

Update both the app (0.1.2) and companion (0.1.6), restarting Core once for the
companion. Keep the existing pairing, provider settings and permissions.
Open Room Manager in the administrator panel after Assist connects. Select a
registered room and satellite, then explicitly choose approved same-room
media, presence sensors (including bed occupancy), and lights or media for
vacancy handling. Profiles default disabled and monitor only.

Enable voice-priority pausing for a supported player. Eddie pauses eligible
playing media at the start of listening and resumes only when its interruption
still owns the paused state. Manual media commands or lost ownership veto
resume. Some players do not preserve the command context; these will remain
paused rather than resume unexpectedly. Grouped players and voice-satellite
media are excluded.

Start vacancy in monitor-only mode. Add quiet hours, snooze, inactivity time,
and optional dBFS sound readings. Silence alone does not establish absence.
Automatic off also requires a continuous occupancy/presence sensor. Ask-first
uses a supported Assist satellite; no affirmative response means no action.
Never approve critical equipment. Physical in-room verification is required
before unattended use. This release is administrator-only; it does not add
family accounts or extra AI calls for room events.
