# Always-On: investigation

## Device observations

On 2027-01-01 the running Matrix service was healthy and a read-only Quasar
device query returned one Station with `state` and `status_info.status` equal
to `online`. The returned device data did not establish whether the user was
speaking, the microphone was open, the Station was playing audio, or the skill
session was active. Online must not be used as evidence that a command can
safely interrupt the Station.

On 2027-01-02 a second read-only query listed Quasar capabilities including
`music_play`, `sound_play`, `tts`, and `volume`, but each was marked
`retrievable: false`. Their returned field names describe action parameters;
they did not establish current playback or listening state. This is a result
for this Station and this endpoint, not proof that no other interface exists.

Community implementations describe an additional local, unofficial Glagol
WebSocket interface that may expose fields such as `aliceState` and playback
state ([example implementation](https://github.com/AlexxIT/YandexStation/blob/master/custom_components/yandex_station/core/yandex_glagol.py)).
It requires network access to the Station and its behavior can vary by device
and firmware. It has not been tested with this Station, and an apparent idle
state would not by itself establish the state of a Dialogs skill session.
The primary Matrix instance runs on a VPS; a path from it to the Station's
local network has not been established.

The user observed that the listening indicator goes out approximately 5–6
seconds after the answer if nobody speaks. This is a single human observation,
not a measurement of the skill's inactivity timeout.

At 17:59:16 UTC one `text_action` was accepted by Quasar for the existing
direct-line command. At 17:59:33 UTC the service log recorded the corresponding
`связь` request and `line ping opened a new session`. An accepted action alone
does not prove execution; the webhook is evidence that this request arrived as
a new session. The previous session's exact state and the Station's audible
behavior were not independently observed, so this does not establish a
timeout, silent recovery, or whether a differently timed action can extend an
existing session.

## Silence

[Yandex Dialogs speech markup](https://yandex.ru/dev/dialogs/alice/doc/ru/speech-tuning)
documents `sil <[1000]>` as a pause within speech. It does not establish that
a response containing only a pause will be accepted or played silently on a
Station. The separate [SpeechKit markup documentation](https://aistudio.yandex.ru/ru/docs/speechkit/tts/markup/tts-markup)
says synthesis text cannot consist only of markup; whether that constraint
also applies to Dialogs responses is unverified. The pause-only waiting
response in the working tree is an experimental candidate, not a confirmed
platform capability.

## Outstanding tests

No 30-minute, 2-hour, or 24-hour endurance test has been completed. In
particular, safe automatic recovery requires a reliable busy/idle signal or
another verified method that does not interrupt users or agent responses.
Keep-alive timing, silent recovery, restart behavior, and microphone behavior
remain to be tested on the Station.
