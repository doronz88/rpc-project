import struct
from enum import Enum
from pathlib import PurePath
from typing import TYPE_CHECKING, Generic
from typing_extensions import Self

from rpcclient.clients.darwin._types import DarwinSymbolT_co
from rpcclient.clients.darwin.consts import AVAudioSessionCategoryOptions, AVAudioSessionRouteSharingPolicy
from rpcclient.core._types import ClientBound
from rpcclient.core.allocated import Allocated
from rpcclient.exceptions import BadReturnValueError, RpcFailedToPlayError, RpcFailedToRecordError
from rpcclient.utils import cached_async_method


if TYPE_CHECKING:
    from rpcclient.clients.darwin.client import DarwinClient


class AVAudioSessionCategory(Enum):
    """https://developer.apple.com/documentation/avfaudio/AVAudioSessionCategory?language=objc"""

    PlayAndRecord = "AVAudioSessionCategoryPlayAndRecord"
    Ambient = "AVAudioSessionCategoryAmbient"
    MultiRoute = "AVAudioSessionCategoryMultiRoute"
    Playback = "AVAudioSessionCategoryPlayback"
    Record = "AVAudioSessionCategoryRecord"
    SoloAmbient = "AVAudioSessionCategorySoloAmbient"
    AudioProcessing = "AVAudioSessionCategoryAudioProcessing"


class AVAudioSessionMode(Enum):
    """https://developer.apple.com/documentation/avfaudio/avaudiosessionmode?language=objc"""

    Default = "AVAudioSessionModeDefault"
    GameChat = "AVAudioSessionModeGameChat"
    Measurement = "AVAudioSessionModeMeasurement"
    MoviePlayback = "AVAudioSessionModeMoviePlayback"
    SpokenAudio = "AVAudioSessionModeSpokenAudio"
    VideoChat = "AVAudioSessionModeVideoChat"
    VideoRecording = "AVAudioSessionModeVideoRecording"
    VoiceChat = "AVAudioSessionModeVoiceChat"
    VoicePrompt = "AVAudioSessionModeVoicePrompt"


class InterruptionPriority(Enum):
    Default = 0
    PhoneCall = 10
    EmergencyAlert = 20


class Recorder(Allocated["DarwinClient[DarwinSymbolT_co]"], Generic[DarwinSymbolT_co]):
    """
    Wrapper for AVAudioRecorder
    https://developer.apple.com/documentation/avfaudio/avaudiorecorder?language=objc
    """

    def __init__(
        self, client: "DarwinClient[DarwinSymbolT_co]", session: "AudioSession", recorder: DarwinSymbolT_co
    ) -> None:
        super().__init__()
        self._client = client
        self._session = session
        self._recorder = recorder

    async def _deallocate(self) -> None:
        await self._recorder.objc_call("release")

    async def record(self) -> None:
        """Start recording, after activating the audio session with the PlayAndRecord category.

        ```python
        recorder = p.media.get_recorder("/tmp/recording.caf")
        recorder.record()
        recorder.stop()
        ```
        """
        await self._session.set_category(AVAudioSessionCategory.PlayAndRecord)
        await self._session.set_active(True)
        await self._recorder.objc_call("record")
        if not await type(self).recording(self):
            raise RpcFailedToRecordError()

    async def pause(self) -> None:
        """Pause the recording and deactivate the audio session. Call record() to resume.

        ```python
        recorder = p.media.get_recorder("/tmp/recording.caf")
        recorder.record()
        recorder.pause()
        ```
        """
        await self._recorder.objc_call("pause")
        await self._session.set_active(False)

    async def stop(self) -> None:
        """Stop recording, close the file and deactivate the audio session.

        ```python
        recorder = p.media.get_recorder("/tmp/recording.caf")
        recorder.record()
        recorder.stop()
        ```
        """
        await self._recorder.objc_call("stop")
        await self._session.set_active(False)

    async def delete_recording(self) -> None:
        """Delete the recorded file. The recorder must be stopped.

        ```python
        recorder = p.media.get_recorder("/tmp/recording.caf")
        recorder.record()
        recorder.stop()
        recorder.delete_recording()
        ```
        """
        if not await self._recorder.objc_call("deleteRecording"):
            raise BadReturnValueError("deleteRecording failed")

    async def recording(self) -> bool:
        """Return whether the recorder is recording right now.

        ```python
        recorder = p.media.get_recorder("/tmp/recording.caf")
        recorder.recording()
        ```
        """
        return bool(await self._recorder.objc_call("isRecording"))


class Player(Allocated["DarwinClient[DarwinSymbolT_co]"], Generic[DarwinSymbolT_co]):
    """
    Wrapper for AVAudioPlayer
    https://developer.apple.com/documentation/avfaudio/avaudioplayer?language=objc
    """

    def __init__(
        self,
        client: "DarwinClient[DarwinSymbolT_co]",
        session: "AudioSession[DarwinSymbolT_co]",
        player: DarwinSymbolT_co,
    ) -> None:
        self._client = client
        self._session: AudioSession[DarwinSymbolT_co] = session
        self._player: DarwinSymbolT_co = player

    async def _deallocate(self) -> None:
        await self._player.objc_call("release")

    async def play(self) -> None:
        """Start playing, after activating the audio session with the PlayAndRecord category.

        ```python
        player = p.media.get_player("/System/Library/Sounds/Ping.aiff")
        player.play()
        ```
        """
        await self._session.set_category(AVAudioSessionCategory.PlayAndRecord)
        await self._session.set_active(True)
        await self._player.objc_call("play")
        if not await type(self).playing(self):
            raise RpcFailedToPlayError()

    async def pause(self) -> None:
        """Pause the playback. Call play() to resume.

        ```python
        player = p.media.get_player("/System/Library/Sounds/Ping.aiff")
        player.play()
        player.pause()
        ```
        """
        await self._player.objc_call("pause")

    async def stop(self) -> None:
        """Stop the playback and deactivate the audio session.

        ```python
        player = p.media.get_player("/System/Library/Sounds/Ping.aiff")
        player.play()
        player.stop()
        ```
        """
        await self._player.objc_call("stop")
        await self._session.set_active(False)

    async def set_volume(self, value: float) -> None:
        """Set the playback volume, from 0.0 (silent) to 1.0 (full volume).

        ```python
        player = p.media.get_player("/System/Library/Sounds/Ping.aiff")
        player.set_volume(0.5)
        player.play()
        ```
        """
        await self._player.objc_call("setVolume:", struct.pack("<f", value))

    async def playing(self) -> bool:
        """Return whether the player is playing right now.

        ```python
        player = p.media.get_player("/System/Library/Sounds/Ping.aiff")
        player.playing()
        ```
        """
        return bool(await self._player.objc_call("isPlaying"))

    async def get_loops(self) -> int:
        """Return how many times the sound is repeated after it was played once (`numberOfLoops`).

        ```python
        player = p.media.get_player("/System/Library/Sounds/Ping.aiff")
        player.get_loops()
        ```
        """
        return await self._player.objc_call("numberOfLoops")

    async def set_loops(self, value: int) -> None:
        """Set how many times the sound is repeated after it was played once (`numberOfLoops`).

        ```python
        player = p.media.get_player("/System/Library/Sounds/Ping.aiff")
        player.set_loops(2)  # play it 3 times
        player.play()
        ```
        """
        await self._player.objc_call("setNumberOfLoops:", value)


class AudioSession(ClientBound["DarwinClient[DarwinSymbolT_co]"], Generic[DarwinSymbolT_co]):
    """
    wrapper for AVAudioSession
    https://developer.apple.com/documentation/avfaudio/avaudiosession?language=objc
    """

    def __init__(self, client: "DarwinClient[DarwinSymbolT_co]", session: DarwinSymbolT_co) -> None:
        self._client = client
        self._session: DarwinSymbolT_co = session

    @classmethod
    async def create(cls, client: "DarwinClient[DarwinSymbolT_co]") -> Self:
        """Wrap the shared AVAudioSession of the server process. `p.media.session()` returns a cached one.

        ```python
        from rpcclient.clients.darwin.subsystems.media import AudioSession
        session = AudioSession.create(p)
        session.is_active()
        ```
        """
        session = await (await client.symbols.objc_getClass("AVAudioSession")).objc_call("sharedInstance")
        return cls(client, session)

    async def set_active(self, is_active: bool) -> None:
        """Activate or deactivate the audio session.

        ```python
        session = p.media.session()
        session.set_active(True)
        ```
        """
        await self._session.objc_call("setActive:error:", is_active, 0)

    async def set_mode(self, mode: AVAudioSessionMode) -> None:
        """Set the audio session's mode.

        ```python
        session = p.media.session()
        session.set_mode(AVAudioSessionMode.VoiceChat)
        ```
        """
        await self._session.objc_call(
            "setMode:error:",
            await self._client.symbols[mode.value].getindex(0),
            0,
        )

    async def set_category(
        self,
        category: AVAudioSessionCategory,
        mode: AVAudioSessionMode = AVAudioSessionMode.Default,
        route_sharing_policy: AVAudioSessionRouteSharingPolicy = AVAudioSessionRouteSharingPolicy.Default,
        options: AVAudioSessionCategoryOptions = AVAudioSessionCategoryOptions.DefaultToSpeaker,
    ) -> None:
        """Set the audio session's category, together with its mode, route sharing policy and options.

        ```python
        session = p.media.session()
        session.set_category(AVAudioSessionCategory.Playback, AVAudioSessionMode.SpokenAudio)
        ```
        """
        await self._session.objc_call(
            "setCategory:mode:routeSharingPolicy:options:error:",
            await self._client.symbols[category.value].getindex(0),
            await self._client.symbols[mode.value].getindex(0),
            route_sharing_policy,
            options,
            0,
        )

    async def set_interruption_priority(self, priority: InterruptionPriority) -> None:
        """Set the priority of the audio session over the audio of other processes.

        ```python
        session = p.media.session()
        session.set_interruption_priority(InterruptionPriority.PhoneCall)
        ```
        """
        await self._session.objc_call("setInterruptionPriority:error:", priority, 0)

    async def override_output_audio_port(self, port: int) -> None:
        """Override the output port with an AVAudioSessionPortOverride value (`overrideOutputAudioPort:error:`).

        ```python
        session = p.media.session()
        session.override_output_audio_port(0x73706B72)  # AVAudioSessionPortOverrideSpeaker ('spkr')
        ```
        """
        await self._session.objc_call("overrideOutputAudioPort:error:", port, 0)

    async def other_audio_playing(self) -> bool:
        """Return whether another process is playing audio right now.

        ```python
        session = p.media.session()
        session.other_audio_playing()
        ```
        """
        return bool(await self._session.objc_call("isOtherAudioPlaying"))

    async def record_permission(self) -> str:
        """Return the record permission of the server process as its four-character code, e.g. 'grnt' (granted) or
        'undt' (undetermined).

        ```python
        session = p.media.session()
        session.record_permission()
        ```
        """
        return struct.pack("<I", await self._session.objc_call("recordPermission"))[::-1].decode()

    async def available_categories(self) -> list[str]:
        """Return the names of the audio session categories the device supports.

        ```python
        session = p.media.session()
        session.available_categories()  # ['AVAudioSessionCategoryAmbient', ...]
        ```
        """
        return await (await self._session.objc_call("availableCategories")).py(list)

    async def available_modes(self) -> list[str]:
        """Return the names of the audio session modes the device supports.

        ```python
        session = p.media.session()
        session.available_modes()  # ['AVAudioSessionModeDefault', ...]
        ```
        """
        return await (await self._session.objc_call("availableModes")).py(list)

    async def is_active(self) -> bool:
        """Return whether the audio session is active.

        ```python
        session = p.media.session()
        session.is_active()
        ```
        """
        return bool(await self._session.objc_call("isActive"))


class DarwinMedia(ClientBound["DarwinClient[DarwinSymbolT_co]"], Generic[DarwinSymbolT_co]):
    """Media utils"""

    def __init__(self, client: "DarwinClient[DarwinSymbolT_co]") -> None:
        """
        :param rpcclient.darwin.client.DarwinClient client:
        """
        self._client = client
        client.load_framework_lazy("AVFoundation")

    @cached_async_method
    async def session(self) -> AudioSession[DarwinSymbolT_co]:
        """Return the shared audio session of the server process (created once, then cached).

        ```python
        session = p.media.session()
        session.available_categories()  # ['AVAudioSessionCategoryAmbient', ...]
        ```
        """
        return await AudioSession.create(self._client)

    async def get_recorder(self, filename: str | PurePath) -> Recorder[DarwinSymbolT_co]:
        """Create a recorder that writes a mono 8kHz recording into `filename`, a path on the target.

        ```python
        recorder = p.media.get_recorder("/tmp/recording.caf")
        recorder.record()
        recorder.stop()
        ```
        """
        url = await (await self._client.symbols.objc_getClass("NSURL")).objc_call(
            "fileURLWithPath:", await self._client.cf(str(filename))
        )
        settings = await self._client.cf({
            "AVEncoderQualityKey": 100,
            "AVEncoderBitRateKey": 16,
            "AVNumberOfChannelsKey": 1,
            "AVSampleRateKey": 8000.0,
        })
        AVAudioRecorder = await self._client.symbols.objc_getClass("AVAudioRecorder")
        recorder = await (await AVAudioRecorder.objc_call("alloc")).objc_call(
            "initWithURL:settings:error:", url, settings, 0
        )

        return Recorder(self._client, await type(self).session(self), recorder)

    async def get_player(self, filename: str | PurePath) -> Player[DarwinSymbolT_co]:
        """Create a player for the audio file `filename`, a path on the target.

        ```python
        player = p.media.get_player("/System/Library/Sounds/Ping.aiff")
        player.play()
        ```
        """
        NSURL = await self._client.symbols.objc_getClass("NSURL")
        url = await NSURL.objc_call("fileURLWithPath:", await self._client.cf(str(filename)))

        AVAudioPlayer = await self._client.symbols.objc_getClass("AVAudioPlayer")
        player = await (await AVAudioPlayer.objc_call("alloc")).objc_call("initWithContentsOfURL:error:", url, 0)

        return Player(self._client, await type(self).session(self), player)
